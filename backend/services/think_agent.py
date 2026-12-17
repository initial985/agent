"""思考模式 agent 大脑：受控的电脑操作工具。

安全边界（与用户确认的「受限 + 逐条批准」）：
- 读取：仅允许在项目工作目录内，fs_list / fs_read 自动执行，但屏蔽 .env、.git、.venv、.security
  等敏感路径与密钥类文件；
- 写入：fs_write 仅允许写入 output/ 沙箱目录，越界即拒绝，并屏蔽敏感路径；
- 执行：fs_write / shell_run / run_tests 视为敏感操作，必须带 approved=True 才会执行；
  shell 仅允许白名单命令，且拒绝包含 shell 元字符的串，防止命令注入；
- 沙箱：shell_run / run_tests 统一走 backend.tools.sandbox（容器级优先、进程级降级），
  剥离子进程密钥环境变量、限制资源、超时强杀进程树/容器。
"""

from __future__ import annotations

import asyncio
import json
import subprocess
from pathlib import Path
from typing import Any, Callable

from backend import config
from backend.services import llm, token_budget

WORKROOT = config.ROOT.resolve()


def _tools():
    """惰性获取工具注册表，避免与 backend.tools 循环导入。"""
    from backend import tools as module

    return module

_BLOCKED_PARTS = {".env", ".git", ".venv", ".security", "__pycache__"}
_BLOCKED_NAME_HINTS = ("secret", "credential", "id_rsa", "password", "token", ".pem", ".key")
_SHELL_WHITELIST = {
    "python", "python3", "pytest", "pip", "node", "npm", "npx",
    "git", "ls", "dir", "cat", "type", "echo", "pwd", "where", "tree", "rg", "findstr",
}
_ALLOWED_CHARS = set(
    "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789 _-./\\:"
)

# 工具 schema 统一来自 backend.tools 注册表（惰性获取，见 _tools().openai_tools()）

_TITLES = {
    "fs_list": "列出目录",
    "fs_read": "读取文件",
    "fs_write": "写入文件",
    "shell_run": "运行命令",
}


def title(name: str) -> str:
    spec = _tools().registry.get(name)
    return spec.title if spec else _TITLES.get(name, name)


def is_sensitive(name: str) -> bool:
    spec = _tools().registry.get(name)
    return bool(spec and spec.requires_approval)


def _reject_sensitive_path(path: Path) -> None:
    parts = {p.lower() for p in path.parts}
    if parts & _BLOCKED_PARTS:
        raise ValueError("该路径属于受限目录，禁止访问")
    low = path.name.lower()
    if any(hint in low for hint in _BLOCKED_NAME_HINTS):
        raise ValueError("该文件疑似含密钥/凭据，禁止访问")


def _resolve(rel: str) -> Path:
    rel = (rel or ".").strip()
    path = (WORKROOT / rel).resolve()
    try:
        path.relative_to(WORKROOT)
    except ValueError as exc:
        raise ValueError("路径越界：仅允许项目工作目录内") from exc
    return path


def _output_root() -> Path:
    """沙箱唯一可写目录：项目工作目录下的 SANDBOX_WRITABLE_SUBDIR（默认 output/）。"""
    root = (WORKROOT / config.SANDBOX_WRITABLE_SUBDIR).resolve()
    root.mkdir(parents=True, exist_ok=True)
    return root


def _resolve_write(rel: str) -> Path:
    """把相对路径解析到 output/ 沙箱目录内，越界或命中敏感路径即拒绝。"""
    root = _output_root()
    rel = (rel or "").strip()
    if not rel:
        raise ValueError("path 不能为空")
    path = (root / rel).resolve()
    try:
        path.relative_to(root)
    except ValueError as exc:
        raise ValueError(f"路径越界：仅允许在 {config.SANDBOX_WRITABLE_SUBDIR}/ 目录内写入") from exc
    _reject_sensitive_path(path)
    return path


def _fs_list(args: dict[str, Any]) -> dict[str, Any]:
    path = _resolve(args.get("path", "."))
    _reject_sensitive_path(path)
    if not path.exists():
        raise ValueError("目录不存在")
    if not path.is_dir():
        raise ValueError("目标不是目录")
    entries = []
    for child in sorted(path.iterdir(), key=lambda item: (item.is_file(), item.name.lower())):
        if child.name in _BLOCKED_PARTS:
            continue
        entries.append(
            {
                "name": child.name,
                "type": "dir" if child.is_dir() else "file",
                "size": child.stat().st_size if child.is_file() else 0,
            }
        )
        if len(entries) >= 200:
            break
    rel = str(path.relative_to(WORKROOT)) or "."
    return {"path": rel, "entries": entries, "count": len(entries)}


def _fs_read(args: dict[str, Any]) -> dict[str, Any]:
    path = _resolve(args.get("path", ""))
    _reject_sensitive_path(path)
    if not path.is_file():
        raise ValueError("文件不存在")
    if path.stat().st_size > 200_000:
        raise ValueError("文件过大（>200KB），请指定更精确的路径")
    text = path.read_text(encoding="utf-8", errors="replace")
    return {
        "path": str(path.relative_to(WORKROOT)),
        "content": text[:8000],
        "truncated": len(text) > 8000,
    }


def _fs_write(args: dict[str, Any]) -> dict[str, Any]:
    path = _resolve_write(args.get("path", ""))
    content = str(args.get("content", ""))
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")
    return {
        "path": str(path.relative_to(WORKROOT)).replace("\\", "/"),
        "bytes": len(content.encode("utf-8")),
        "sandboxed_to": config.SANDBOX_WRITABLE_SUBDIR,
    }


def _shell_run(args: dict[str, Any]) -> dict[str, Any]:
    command = str(args.get("command", "")).strip()
    if not command:
        raise ValueError("command 不能为空")
    if any(ch not in _ALLOWED_CHARS for ch in command):
        raise ValueError("命令包含被禁止的字符")
    first = command.split()[0].lower()
    if first not in _SHELL_WHITELIST:
        raise ValueError(f"命令 {first} 不在白名单内")
    from backend.tools import sandbox

    result = sandbox.run_sandboxed(
        command, writable_subdir=config.SANDBOX_WRITABLE_SUBDIR, timeout=25
    )
    return {
        "command": command,
        "engine": result.engine,
        "returncode": result.returncode,
        "stdout": result.stdout[-4000:] if result.stdout else "",
        "stderr": result.stderr[-2000:] if result.stderr else "",
        "timed_out": result.timed_out,
        "ok": result.ok,
    }


_HANDLERS: dict[str, Callable[[dict[str, Any]], dict[str, Any]]] = {
    "fs_list": _fs_list,
    "fs_read": _fs_read,
    "fs_write": _fs_write,
    "shell_run": _shell_run,
}


def _summary(name: str, data: dict[str, Any]) -> str:
    if name == "fs_list":
        return f"列出 {data.get('count', 0)} 项"
    if name == "fs_read":
        return f"读取 {data.get('path', '')}（{len(data.get('content', ''))} 字）"
    if name == "fs_write":
        return f"写入 {data.get('path', '')}（{data.get('bytes', 0)} 字节）"
    if name == "shell_run":
        return f"命令退出码 {data.get('returncode')}"
    return f"{title(name)}完成"


def run_tool(name: str, arguments: dict[str, Any] | None = None) -> dict[str, Any]:
    """通过统一执行器执行工具（审批已在 agent loop 层把关），返回 {ok, summary, data}。

    失败时附带 type / retryable / suggestion / attempts，供 agent 决策“改参数重试 / 稍后重试 / 换工具”。
    """
    args = arguments if isinstance(arguments, dict) else {}
    out = _tools().execute(name, args, approved=True)
    if not out.get("ok"):
        suggestion = out.get("suggestion", "")
        attempts = int(out.get("attempts", 1) or 1)
        summary = f"{title(name)}失败：{out.get('error', '')}"
        if attempts > 1:
            summary += f"（已尝试 {attempts} 次）"
        if suggestion:
            summary += f"。建议：{suggestion}"
        return {
            "ok": False,
            "summary": summary,
            "data": out.get("result", {}),
            "error": out.get("error", ""),
            "type": out.get("type", "exception"),
            "retryable": out.get("retryable", False),
            "timeout": out.get("timeout", False),
            "suggestion": suggestion,
            "attempts": attempts,
        }
    data = out.get("result", {})
    return {"ok": True, "summary": _summary(name, data), "data": data, "attempts": out.get("attempts", 1)}

# ===== 意图识别 =====
_INTENT_SYSTEM = (
    "你是看山的意图识别器。判断用户这句话的意图，只输出 JSON："
    '{"intent":"chat|tool|multi","risk":"low|mid|high","need_tools":true/false,"goal":"一句话概括"}。'
    "chat=纯闲聊/咨询；tool=需要操作电脑（文件、命令、构建、测试）；multi=多步任务。"
    "涉及写入、删除、运行命令视为 risk=high。"
)
_TOOL_HINTS = (
    "文件", "目录", "读取", "打开", "写入", "创建", "删除", "运行", "执行",
    "命令", "终", "git", "pytest", "测试", "构建", "安装", "配置", "日志", "代码", "脚本",
)


def _rule_intent(text: str) -> dict[str, Any]:
    low = (text or "").lower()
    hits = [hint for hint in _TOOL_HINTS if hint in low]
    high = any(k in low for k in ("删除", "写入", "覆盖", "rm ", "del ", "运行", "执行", "命令", "shell"))
    if len(hits) >= 2 or high:
        return {"intent": "tool", "risk": "high" if high else "mid", "need_tools": True, "goal": text[:80], "source": "rule"}
    if hits:
        return {"intent": "multi", "risk": "mid", "need_tools": True, "goal": text[:80], "source": "rule"}
    return {"intent": "chat", "risk": "low", "need_tools": False, "goal": text[:80], "source": "rule"}


def classify_intent(message: str, memory_context: str = "") -> dict[str, Any]:
    """识别用户意图：优先用 LLM，失败时回退规则。"""
    text = (message or "").strip()
    if llm.enabled() and text:
        try:
            data = llm.chat_json(
                [
                    {"role": "system", "content": _INTENT_SYSTEM},
                    {"role": "user", "content": f"记忆背景：{memory_context[:500]}\n用户输入：{text}"},
                ],
                temperature=0,
            )
            intent = str(data.get("intent") or "").strip()
            if intent in ("chat", "tool", "multi"):
                return {
                    "intent": intent,
                    "risk": str(data.get("risk") or "mid"),
                    "need_tools": bool(data.get("need_tools", intent != "chat")),
                    "goal": str(data.get("goal") or text[:80]),
                    "source": "llm",
                }
        except Exception:  # noqa: BLE001 - 意图识别失败回退规则
            pass
    return _rule_intent(text)


# ===== 钩子（用户权限审核点 / 审计）=====
HookFn = Callable[[dict[str, Any]], dict[str, Any] | None]
_HOOKS: dict[str, list[HookFn]] = {
    "before_llm": [],
    "after_llm": [],
    "before_tool": [],
    "after_tool": [],
    "on_error": [],
}
AUDIT_LOG: list[dict[str, Any]] = []


def register_hook(phase: str, fn: HookFn) -> None:
    _HOOKS.setdefault(phase, []).append(fn)


def run_hooks(phase: str, payload: dict[str, Any]) -> list[dict[str, Any]]:
    logs: list[dict[str, Any]] = []
    for fn in _HOOKS.get(phase, []):
        name = getattr(fn, "__name__", "hook")
        try:
            logs.append({"phase": phase, "hook": name, "result": fn(payload)})
        except Exception as exc:  # noqa: BLE001 - 钩子异常不能中断主流程
            logs.append({"phase": phase, "hook": name, "error": str(exc)})
    return logs


_POLICY_PRIORITY = {"deny": 4, "require_approval": 3, "rewrite": 2, "allow": 1}


def run_policy(phase: str, payload: dict[str, Any]) -> dict[str, Any]:
    """执行某阶段钩子并聚合为策略决定：deny > require_approval > rewrite > allow。

    hook 返回 dict 且含 `action` 才参与策略；返回 `{"action":"deny","reason":...}`、
    `{"action":"require_approval"}`、`{"action":"rewrite","arguments":{...}}` 即可拦截/改写。
    返回 {"decision": {...}, "logs": [...]}，logs 可照常作为 hook 事件输出。
    """
    logs: list[dict[str, Any]] = []
    decision: dict[str, Any] = {"action": "allow", "reason": "", "arguments": None}
    best = 0
    for fn in _HOOKS.get(phase, []):
        name = getattr(fn, "__name__", "hook")
        try:
            result = fn(payload)
        except Exception as exc:  # noqa: BLE001 - 钩子异常不中断主流程
            logs.append({"phase": phase, "hook": name, "error": str(exc)})
            continue
        logs.append({"phase": phase, "hook": name, "result": result})
        if isinstance(result, dict) and result.get("action"):
            action = str(result["action"]).lower()
            rank = _POLICY_PRIORITY.get(action, 0)
            if rank > best:
                best = rank
                decision = {
                    "action": action,
                    "reason": result.get("reason", ""),
                    "arguments": result.get("arguments"),
                }
    return {"decision": decision, "logs": logs}


def _audit_hook(payload: dict[str, Any]) -> dict[str, Any]:
    AUDIT_LOG.append({"name": payload.get("name"), "sensitive": payload.get("sensitive")})
    if len(AUDIT_LOG) > 200:
        del AUDIT_LOG[:-200]
    return {"audited": True}


register_hook("before_tool", _audit_hook)


# ===== 大模型不可用时的友好文案 =====
_BUSY_HINTS = (
    "402", "insufficient", "balance", "quota", "rate", "limit",
    "timeout", "timed out", "429", "503", "overload", "busy", "火爆", "排队",
)


def friendly_llm_error(exc: Any) -> str:
    low = str(exc or "").lower()
    if any(hint in low for hint in _BUSY_HINTS):
        return "当前调用 DeepSeek 大模型，访问火爆需要排队，请稍后再试。"
    return "大模型服务暂时不可用，请稍后再试。"


# ===== agent loop =====
THINK_SYSTEM = (
    "你是「看山」的思考模式 agent，可以进行长对话并记住多轮上下文。"
    "当任务涉及计算、时间、文本/JSON/正则处理、编码、文件读写或运行命令/测试时，可调用受控工具"
    "（如 calculator、unit_convert、current_time、text_stats、json_tool、regex_test、hash_text、"
    "fs_list/fs_read/fs_write、shell_run、run_tests 等）。"
    "计算/查询/只读类工具自动执行；写入文件、运行命令或测试属敏感操作，会触发用户权限审核，未获批准前不得假设已执行。"
    "你具备联网能力：需要最新/站外信息时调用 web_search 检索，再用 web_fetch 抓取原文核对，"
    "回答中给出引用链接，不要臆造来源。"
    "所有文件与命令仅能作用于项目工作目录。请先规划再调用，回答用简体中文，简洁、分点、可执行。"
)


def build_state(
    session_id: str,
    user_id: str,
    nickname: str,
    message: str,
    history: list[dict],
    memory_context: str,
    intent: dict[str, Any],
    max_steps: int = 6,
) -> dict[str, Any]:
    system = THINK_SYSTEM + (("\n\n" + memory_context) if memory_context else "")
    messages: list[dict] = [{"role": "system", "content": system}]
    for item in token_budget.window_history(history):
        if (
            isinstance(item, dict)
            and item.get("role") in ("user", "assistant")
            and isinstance(item.get("content"), str)
        ):
            messages.append({"role": item["role"], "content": item["content"]})
    messages.append({"role": "user", "content": message})
    return {
        "session_id": session_id,
        "user_id": user_id,
        "nickname": nickname,
        "message": message,
        "intent": intent,
        "messages": messages,
        "step": 0,
        "max_steps": max_steps,
        "pending": None,
        "approved_calls": {},
        "final": "",
    }


def _parse_args(raw: str) -> dict[str, Any]:
    try:
        from backend.services import json_utils

        data = json_utils.parse_json_loose(raw or "{}")
        return data if isinstance(data, dict) else {}
    except Exception:  # noqa: BLE001 - 参数非法按空处理（后续由执行器统一报 invalid_args）
        return {}


def _structured_final(state: dict[str, Any], fallback_text: str) -> str:
    """对最终答复施加严格结构化输出约束：模型只输出 JSON，解析取可读 answer；失败降级。"""
    try:
        from backend.services import structured

        msgs: list[dict] = [{"role": "user", "content": state.get("message", "")}]
        observations = [m for m in state.get("messages", []) if m.get("role") == "tool"]
        if observations:
            joined = "\n".join(str(m.get("content", ""))[:1000] for m in observations)
            msgs.append({"role": "user", "content": "工具执行结果（可引用）：\n" + joined})
        data = structured.answer_structured(msgs, temperature=0.4)
        answer = str(data.get("answer") or "").strip()
        if answer:
            state["structured"] = data
            return answer
    except Exception:  # noqa: BLE001 - 结构化失败降级为普通文本
        pass
    return fallback_text


def _context_fit(messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """按预算压缩一份发送副本（局部压缩），失败不影响主流程。"""
    try:
        from backend.services import context_manager

        return context_manager.fit_for_llm(messages)
    except Exception:  # noqa: BLE001 - 压缩异常退回原文
        return messages


async def think_loop(state: dict[str, Any]):
    """多步 agent loop（委托统一 AgentRuntime）：规划 → 工具 → 观察 → 再规划，敏感工具暂停审批。"""
    from backend.services.agent_runtime import get_runtime

    async for event in get_runtime().run(state):
        yield event