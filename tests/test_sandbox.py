"""沙箱子系统单测：环境剥离、容器参数、进程级执行、超时强杀、输出截断、写入边界。"""
from pathlib import Path

import pytest

from backend import config
from backend.services import think_agent
from backend.tools import sandbox
from backend.tools import builtins


# ---------- 环境变量剥离 ----------
def test_sanitize_env_strips_secrets_keeps_allowlist():
    base = {
        "PATH": "/usr/bin:/bin",
        "HOME": "/home/u",
        "DEEPSEEK_API_KEY": "sk-leak",
        "ZHIHU_ACCESS_SECRET": "zh-secret",
        "ZHIHU_OAUTH_CLIENT_SECRET": "oauth-secret",
        "MY_TOKEN": "tok",
        "SOME_PASSWORD": "pwd",
        "RANDOM_THING": "x",
    }
    env = sandbox.sanitize_env(base)
    assert env["PATH"] == "/usr/bin:/bin"
    assert env["HOME"] == "/home/u"
    for leaked in ("DEEPSEEK_API_KEY", "ZHIHU_ACCESS_SECRET", "ZHIHU_OAUTH_CLIENT_SECRET", "MY_TOKEN", "SOME_PASSWORD"):
        assert leaked not in env
    # 非白名单、非敏感项也不会被注入（最小暴露）
    assert "RANDOM_THING" not in env


def test_sanitize_env_from_real_environ(monkeypatch):
    monkeypatch.setenv("DEEPSEEK_API_KEY", "should-not-leak")
    env = sandbox.sanitize_env()
    assert "DEEPSEEK_API_KEY" not in env


# ---------- 容器参数（纯函数，无需真实 daemon）----------
def test_build_docker_argv_hardening(tmp_path: Path):
    argv = sandbox._build_docker_argv(
        exe="docker", name="sbx1", image="python:3.11-slim", command="echo hi",
        network="none", workroot=tmp_path, writable_subdir="output",
        env={"PATH": "/usr/bin"}, memory="256m", cpus=1.0, pids_limit=128,
        run_as="65534:65534",
    )
    joined = " ".join(argv)
    assert "--network none" in joined
    assert "--read-only" in argv
    assert "--cap-drop ALL" in joined
    assert "--security-opt no-new-privileges:true" in joined
    assert "--pids-limit 128" in joined
    assert "--user 65534:65534" in joined
    assert any(":/workspace:ro" in part for part in argv)
    assert any(":/workspace/output:rw" in part for part in argv)
    # 镜像之后应是 sh -lc <command>
    tail = argv[-4:]
    assert tail[0] == "python:3.11-slim"
    assert tail[1:] == ["sh", "-lc", "echo hi"]
    assert "DEEPSEEK" not in joined and "SECRET" not in joined


def test_resolve_engine_forced_process(monkeypatch):
    monkeypatch.setattr(config, "SANDBOX_ENGINE", "process")
    assert sandbox.resolve_engine() == "process"


# ---------- 进程级执行（自动降级路径，跨平台可跑）----------
def test_process_engine_runs_echo():
    result = sandbox.run_sandboxed("echo sandbox-hello", timeout=20)
    assert result.engine == "process"
    assert result.ok is True
    assert "sandbox-hello" in result.stdout


def test_process_engine_timeout_kills():
    cmd = '{python} -c "import time; time.sleep(8)"'
    result = sandbox.run_sandboxed(cmd, timeout=1)
    assert result.timed_out is True
    assert result.ok is False
    assert result.duration_ms < 8000  # 证明被强杀，而非等满 8s


def test_process_engine_output_truncated():
    cmd = '{python} -c "print(\'x\' * 200000)"'
    result = sandbox.run_sandboxed(cmd, timeout=30)
    assert result.truncated is True
    assert "已截断" in result.stdout


def test_run_sandboxed_rejects_empty_command():
    with pytest.raises(ValueError):
        sandbox.run_sandboxed("   ")


# ---------- 写入边界：仅 output/ ----------
def test_fs_write_inside_output_ok():
    out = think_agent._fs_write({"path": "note_test.txt", "content": "hi"})
    assert out["sandboxed_to"] == config.SANDBOX_WRITABLE_SUBDIR
    written = think_agent._output_root() / "note_test.txt"
    try:
        assert written.read_text(encoding="utf-8") == "hi"
    finally:
        written.unlink(missing_ok=True)


@pytest.mark.parametrize("bad", ["../backend/main.py", "..\\evil.py", "../../etc/passwd", ""])
def test_fs_write_rejects_escape(bad):
    with pytest.raises(ValueError):
        think_agent._fs_write({"path": bad, "content": "x"})


# ---------- run_tests 参数校验（不真正执行）----------
@pytest.mark.parametrize("bad", ["tests; rm -rf /", "../../x", "a && b"])
def test_run_tests_rejects_injection(bad):
    with pytest.raises(ValueError):
        builtins._run_tests({"target": bad})