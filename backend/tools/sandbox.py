"""统一沙箱执行器：容器级（Docker）优先，自动降级进程级隔离。

设计目标（工业级）：
- 隔离：容器级默认断网、只读根文件系统、丢弃全部 capability、非 root、限制 PID 数，
  并把工作目录只读挂载、仅把 output/ 以读写挂载，杜绝误改后端代码/配置。
- 密钥剥离：不论哪种引擎，进程/容器环境变量都会剔除 *KEY*/*SECRET*/*TOKEN* 等敏感项，
  只保留运行所需的最小白名单，避免 DEEPSEEK_API_KEY / ZHIHU_* 等被命令读取外泄。
- 资源限制：内存、CPU、PID 数（防 fork 炸弹）、单文件大小、打开文件数、输出大小。
- 超时强杀：POSIX 杀整棵进程组（os.killpg），Windows 用 taskkill /T，容器则 docker kill，
  绝不留下孤儿进程。
- 审计：每次执行记录引擎、耗时、退出码、是否超时/截断。

引擎选择（环境变量 SANDBOX_ENGINE）：
- auto（默认）：有可用 Docker daemon 用容器级，否则降级进程级；
- docker：强制容器级，不可用则抛 SandboxError（不静默降级）；
- process：强制进程级（跨平台，本地开发/无 Docker 环境）。
"""

from __future__ import annotations

import os
import re
import shutil
import signal
import subprocess
import sys
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from backend import config

# 疑似密钥的变量名特征：命中即剥离，即便不在白名单
SENSITIVE_ENV_HINTS = (
    "key", "secret", "token", "password", "passwd", "credential",
    "session", "cookie", "auth", "signature", "access_key",
)

# 最小环境白名单：仅保留运行/系统定位所需、且不含密钥的变量
ENV_ALLOWLIST = frozenset(
    {
        "PATH", "PATHEXT", "SYSTEMROOT", "SYSTEMDRIVE", "WINDIR", "COMSPEC",
        "TEMP", "TMP", "HOME", "USERPROFILE", "LANG", "LC_ALL", "LC_CTYPE",
        "TZ", "TERM", "PYTHONHASHSEED", "PYTHONIOENCODING", "PYTHONUNBUFFERED",
        "PYTHONDONTWRITEBYTECODE", "NUMBER_OF_PROCESSORS",
    }
)

SANDBOX_AUDIT: list[dict[str, Any]] = []
_docker_cache: dict[str, bool] = {}


class SandboxError(RuntimeError):
    """沙箱引擎不可用或配置非法时抛出。"""


@dataclass
class SandboxResult:
    ok: bool
    engine: str
    returncode: int | None
    stdout: str
    stderr: str
    timed_out: bool
    truncated: bool
    duration_ms: int
    error: str = ""
    meta: dict[str, Any] = field(default_factory=dict)


def _workroot() -> Path:
    return Path(config.ROOT).resolve()


def _output_dir() -> Path:
    path = _workroot() / config.SANDBOX_WRITABLE_SUBDIR
    path.mkdir(parents=True, exist_ok=True)
    return path


def sanitize_env(base: dict[str, str] | None = None) -> dict[str, str]:
    """过滤环境变量：仅保留白名单，且强制剔除任何疑似密钥项。"""
    src = os.environ if base is None else base
    env: dict[str, str] = {}
    for key, value in src.items():
        if key in ENV_ALLOWLIST:
            env[key] = value
            continue
        low = key.lower()
        if any(hint in low for hint in SENSITIVE_ENV_HINTS):
            continue
    env.setdefault("PYTHONHASHSEED", "0")
    env.setdefault("PYTHONIOENCODING", "utf-8")
    return env


def _parse_size(text: str, default: int) -> int:
    """把 256m / 1g / 512k 这类容量转为字节数。"""
    m = re.fullmatch(r"\s*(\d+)\s*([kmg]?)b?\s*", str(text).lower())
    if not m:
        return default
    value = int(m.group(1))
    unit = m.group(2)
    factor = {"": 1, "k": 1024, "m": 1024**2, "g": 1024**3}[unit]
    return value * factor


def docker_bin() -> str | None:
    return shutil.which("docker")


def docker_available(refresh: bool = False) -> bool:
    """探测 Docker daemon 是否可用（有 CLI 且 daemon 有响应）。结果缓存。"""
    if not refresh and "ok" in _docker_cache:
        return _docker_cache["ok"]
    ok = False
    exe = docker_bin()
    if exe:
        try:
            proc = subprocess.run(
                [exe, "version", "--format", "{{.Server.Version}}"],
                capture_output=True, text=True, timeout=8,
            )
            ok = proc.returncode == 0 and bool((proc.stdout or "").strip())
        except Exception:  # noqa: BLE001 - 探测失败按不可用处理
            ok = False
    _docker_cache["ok"] = ok
    return ok


def resolve_engine() -> str:
    """解析实际使用的引擎：docker | process。"""
    mode = (config.SANDBOX_ENGINE or "auto").lower()
    if mode == "process":
        return "process"
    if mode == "docker":
        return "docker"
    # auto：优先容器级
    return "docker" if docker_available() else "process"


def _cap(text: str, limit: int) -> tuple[str, bool]:
    if not text:
        return "", False
    if len(text) > limit:
        return text[:limit] + f"\n...[已截断，原始 {len(text)} 字符]", True
    return text, False


def _host_path(path: Path) -> str:
    """容器挂载用的宿主路径。Windows 盘符路径转正斜杠，避免冒号歧义。"""
    raw = str(path)
    if os.name == "nt":
        return raw.replace("\\", "/")
    return raw


def _build_docker_argv(
    *,
    exe: str,
    name: str,
    image: str,
    command: str,
    network: str,
    workroot: Path,
    writable_subdir: str,
    env: dict[str, str],
    memory: str,
    cpus: float,
    pids_limit: int,
    run_as: str,
) -> list[str]:
    argv = [
        exe, "run", "--rm", "--name", name,
        "--network", network,
        "--memory", memory, "--memory-swap", memory,
        "--cpus", str(cpus),
        "--pids-limit", str(pids_limit),
        "--read-only",
        "--tmpfs", "/tmp:rw,size=64m,exec",
        "--cap-drop", "ALL",
        "--security-opt", "no-new-privileges:true",
    ]
    if run_as:
        argv += ["--user", run_as]
    argv += ["-v", f"{_host_path(workroot)}:/workspace:ro"]
    if writable_subdir:
        writable = workroot / writable_subdir
        writable.mkdir(parents=True, exist_ok=True)
        argv += ["-v", f"{_host_path(writable)}:/workspace/{writable_subdir}:rw"]
    argv += ["-w", "/workspace"]
    for key, value in env.items():
        argv += ["-e", f"{key}={value}"]
    argv += [image, "sh", "-lc", command]
    return argv


def _docker_kill(name: str) -> None:
    exe = docker_bin()
    if not exe:
        return
    try:
        subprocess.run([exe, "kill", name], capture_output=True, timeout=10)
    except Exception:  # noqa: BLE001 - 容器可能已退出
        pass
    try:
        subprocess.run([exe, "rm", "-f", name], capture_output=True, timeout=10)
    except Exception:  # noqa: BLE001
        pass


def _run_docker(command: str, *, timeout: int, writable_subdir: str) -> SandboxResult:
    exe = docker_bin()
    if not exe:
        raise SandboxError("Docker CLI 不可用，无法启用容器级沙箱")
    name = f"kas-sbx-{uuid.uuid4().hex[:12]}"
    argv = _build_docker_argv(
        exe=exe, name=name, image=config.SANDBOX_IMAGE, command=command,
        network=config.SANDBOX_NETWORK, workroot=_workroot(),
        writable_subdir=writable_subdir, env=sanitize_env(),
        memory=config.SANDBOX_MEMORY, cpus=config.SANDBOX_CPUS,
        pids_limit=config.SANDBOX_PIDS_LIMIT, run_as=config.SANDBOX_RUN_AS,
    )
    started = time.perf_counter()
    timed_out = False
    try:
        proc = subprocess.Popen(argv, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    except Exception as exc:  # noqa: BLE001
        return SandboxResult(
            ok=False, engine="docker", returncode=None, stdout="", stderr="",
            timed_out=False, truncated=False, duration_ms=0, error=str(exc),
            meta={"image": config.SANDBOX_IMAGE, "network": config.SANDBOX_NETWORK},
        )
    try:
        out_b, err_b = proc.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        timed_out = True
        _docker_kill(name)
        try:
            out_b, err_b = proc.communicate(timeout=5)
        except Exception:  # noqa: BLE001
            out_b, err_b = b"", b""
    except Exception as exc:  # noqa: BLE001
        _docker_kill(name)
        return SandboxResult(
            ok=False, engine="docker", returncode=None, stdout="", stderr="",
            timed_out=False, truncated=False,
            duration_ms=int((time.perf_counter() - started) * 1000), error=str(exc),
            meta={"image": config.SANDBOX_IMAGE},
        )
    finally:
        _docker_kill(name)  # --rm 已删，这里兜底清理可能的悬挂容器
    duration = int((time.perf_counter() - started) * 1000)
    stdout, t1 = _cap((out_b or b"").decode("utf-8", "replace"), config.SANDBOX_OUTPUT_LIMIT)
    stderr, t2 = _cap((err_b or b"").decode("utf-8", "replace"), config.SANDBOX_OUTPUT_LIMIT)
    rc = proc.returncode
    ok = (rc == 0) and not timed_out
    error = ""
    if timed_out:
        error = f"沙箱容器执行超时（>{timeout}s），已强制销毁"
    elif not ok:
        error = f"容器退出码 {rc}"
    return SandboxResult(
        ok=ok, engine="docker", returncode=rc, stdout=stdout, stderr=stderr,
        timed_out=timed_out, truncated=(t1 or t2), duration_ms=duration, error=error,
        meta={"image": config.SANDBOX_IMAGE, "network": config.SANDBOX_NETWORK, "name": name},
    )


def _preexec_limits(cpu_s: int, mem_bytes: int, fsize: int, nproc: int, nofile: int):
    """返回用于 Popen 的 preexec_fn（仅 POSIX）：设置 rlimit 并建立独立进程组。"""

    def _apply() -> None:
        try:
            import resource  # 仅 POSIX 可用
        except Exception:  # noqa: BLE001
            return

        def _set(kind: int, value: int) -> None:
            try:
                resource.setrlimit(kind, (value, value))
            except Exception:  # noqa: BLE001 - 单项设置失败不影响其它
                pass

        _set(resource.RLIMIT_CPU, cpu_s)
        _set(resource.RLIMIT_AS, mem_bytes)
        _set(resource.RLIMIT_FSIZE, fsize)
        _set(resource.RLIMIT_NPROC, nproc)
        _set(resource.RLIMIT_NOFILE, nofile)
        try:
            os.setsid()
        except Exception:  # noqa: BLE001
            pass

    return _apply


def _kill_tree(proc: subprocess.Popen) -> None:
    if os.name == "posix":
        try:
            os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
            return
        except Exception:  # noqa: BLE001 - 进程组可能已不存在
            pass
        try:
            proc.kill()
        except Exception:  # noqa: BLE001
            pass
    else:
        try:
            subprocess.run(
                ["taskkill", "/T", "/F", "/PID", str(proc.pid)],
                capture_output=True, timeout=10,
            )
        except Exception:  # noqa: BLE001
            try:
                proc.kill()
            except Exception:  # noqa: BLE001
                pass


def _run_process(command: str, *, timeout: int) -> SandboxResult:
    started = time.perf_counter()
    env = sanitize_env()
    kwargs: dict[str, Any] = dict(
        args=command, cwd=str(_output_dir()), shell=True,
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env,
    )
    if os.name == "posix":
        kwargs["preexec_fn"] = _preexec_limits(
            cpu_s=max(1, timeout),
            mem_bytes=_parse_size(config.SANDBOX_MEMORY, 256 * 1024**2),
            fsize=64 * 1024**2,
            nproc=config.SANDBOX_PIDS_LIMIT,
            nofile=256,
        )
    else:
        kwargs["creationflags"] = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
    try:
        proc = subprocess.Popen(**kwargs)
    except Exception as exc:  # noqa: BLE001
        return SandboxResult(
            ok=False, engine="process", returncode=None, stdout="", stderr="",
            timed_out=False, truncated=False, duration_ms=0, error=str(exc),
            meta={"degraded": True},
        )
    timed_out = False
    try:
        out_b, err_b = proc.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        timed_out = True
        _kill_tree(proc)
        try:
            out_b, err_b = proc.communicate(timeout=5)
        except Exception:  # noqa: BLE001
            out_b, err_b = b"", b""
    duration = int((time.perf_counter() - started) * 1000)
    stdout, t1 = _cap((out_b or b"").decode("utf-8", "replace"), config.SANDBOX_OUTPUT_LIMIT)
    stderr, t2 = _cap((err_b or b"").decode("utf-8", "replace"), config.SANDBOX_OUTPUT_LIMIT)
    rc = proc.returncode
    ok = (rc == 0) and not timed_out
    error = ""
    if timed_out:
        error = f"进程执行超时（>{timeout}s），已强制杀死进程组"
    elif not ok:
        error = f"进程退出码 {rc}"
    return SandboxResult(
        ok=ok, engine="process", returncode=rc, stdout=stdout, stderr=stderr,
        timed_out=timed_out, truncated=(t1 or t2), duration_ms=duration, error=error,
        meta={"degraded": True, "note": "未启用容器隔离，仅进程级限制"},
    )


def _render_command(command: str, engine: str) -> str:
    """支持命令中 {python} 占位：容器内用 python，进程引擎用当前解释器。"""
    if "{python}" in command:
        py = "python" if engine == "docker" else sys.executable
        command = command.replace("{python}", py)
    return command


def _audit(result: SandboxResult, command: str) -> None:
    SANDBOX_AUDIT.append(
        {
            "ts": time.time(),
            "engine": result.engine,
            "command": command[:200],
            "ok": result.ok,
            "returncode": result.returncode,
            "timed_out": result.timed_out,
            "truncated": result.truncated,
            "duration_ms": result.duration_ms,
        }
    )
    if len(SANDBOX_AUDIT) > 200:
        del SANDBOX_AUDIT[:-200]


def run_sandboxed(
    command: str,
    *,
    writable_subdir: str | None = None,
    timeout: int | None = None,
) -> SandboxResult:
    """在沙箱内执行命令：容器级优先，自动降级进程级；结果统一封装并审计。"""
    command = (command or "").strip()
    if not command:
        raise ValueError("command 不能为空")
    writable = config.SANDBOX_WRITABLE_SUBDIR if writable_subdir is None else writable_subdir
    timeout = int(timeout or config.SANDBOX_TIMEOUT)
    engine = resolve_engine()
    if engine == "docker" and not docker_available():
        if (config.SANDBOX_ENGINE or "auto").lower() == "docker":
            raise SandboxError("已强制 SANDBOX_ENGINE=docker，但 Docker daemon 不可用")
        engine = "process"
    rendered = _render_command(command, engine)
    if engine == "docker":
        result = _run_docker(rendered, timeout=timeout, writable_subdir=writable)
    else:
        result = _run_process(rendered, timeout=timeout)
    _audit(result, command)
    return result


def status() -> dict[str, Any]:
    """沙箱状态，供健康检查/前端展示。"""
    return {
        "engine_mode": config.SANDBOX_ENGINE,
        "resolved": resolve_engine(),
        "docker_available": docker_available(),
        "image": config.SANDBOX_IMAGE,
        "network": config.SANDBOX_NETWORK,
        "memory": config.SANDBOX_MEMORY,
        "cpus": config.SANDBOX_CPUS,
        "pids_limit": config.SANDBOX_PIDS_LIMIT,
        "output_limit": config.SANDBOX_OUTPUT_LIMIT,
        "writable_subdir": config.SANDBOX_WRITABLE_SUBDIR,
    }