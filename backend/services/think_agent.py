"""思考模式 agent 大脑：受控的电脑操作工具。

安全边界（与用户确认的「受限 + 逐条批准」）：
- 仅允许在项目工作目录内操作；
- fs_list / fs_read 自动执行，但屏蔽 .env、.git、.venv、.security 等敏感路径与密钥类文件；
- fs_write / shell_run 视为敏感操作，必须带 approved=True 才会执行；
- shell 仅允许白名单命令，且拒绝包含 shell 元字符的串，防止命令注入。
"""

from __future__ import annotations

import asyncio
import json
import subprocess
from pathlib import Path
from typing import Any, Callable

from backend import config
from backend.services import llm

WORKROOT = config.ROOT.resolve()

_BLOCKED_PARTS = {".env", ".git", ".venv", ".security", "__pycache__"}
_BLOCKED_NAME_HINTS = ("secret", "credential", "id_rsa", "password", "token", ".pem", ".key")
_SHELL_WHITELIST = {
    "python", "python3", "pytest", "pip", "node", "npm", "npx",
    "git", "ls", "dir", "cat", "type", "echo", "pwd", "where", "tree", "rg", "findstr",
}
_ALLOWED_CHARS = set(
    "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789 _-./\\:"
)

TOOLS: list[dict[str, Any]] = [
    {
        "type": "function",
        "function": {
            "name": "fs_list",
            "description": "列出项目工作目录内某个目录下的文件与子目录（自动执行）。",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string", "description": "相对项目根目录的目录路径，默认 ."}
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "fs_read",
            "description": "读取项目工作目录内一个文本文件的内容（自动执行，屏蔽敏感文件）。",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string", "description": "相对项目根目录的文件路径"}
                },
                "required": ["path"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "fs_write",
            "description": "在项目工作目录内写入或覆盖一个文本文件（敏感操作，需用户批准）。",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string"},
                    "content": {"type": "string"},
                },
                "required": ["path", "content"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "shell_run",
            "description": "在项目工作目录内运行一条白名单命令，用于构建/测试/查看环境（敏感操作，需用户批准）。",
            "parameters": {
                "type": "object",
                "properties": {
                    "command": {
                        "type": "string",
                        "description": "例如：git status / pytest -q / python -m py_compile backend/main.py",
                    }
                },
                "required": ["command"],
            },
        },
    },
]

_TITLES = {
    "fs_list": "列出目录",
    "fs_read": "读取文件",
    "fs_write": "写入文件",
    "shell_run": "运行命令",
}


def title(name: str) -> str:
    return _TITLES.get(name, name)


def is_sensitive(name: str) -> bool:
    return name in ("fs_write", "shell_run")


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
    path = _resolve(args.get("path", ""))
    _reject_sensitive_path(path)
    content = str(args.get("content", ""))
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")
    return {"path": str(path.relative_to(WORKROOT)), "bytes": len(content.encode("utf-8"))}


def _shell_run(args: dict[str, Any]) -> dict[str, Any]:
    command = str(args.get("command", "")).strip()
    if not command:
        raise ValueError("command 不能为空")
    if any(ch not in _ALLOWED_CHARS for ch in command):
        raise ValueError("命令包含被禁止的字符")
    first = command.split()[0].lower()
    if first not in _SHELL_WHITELIST:
        raise ValueError(f"命令 {first} 不在白名单内")
    proc = subprocess.run(
        command,
        shell=True,
        cwd=str(WORKROOT),
        capture_output=True,
        text=True,
        timeout=25,
    )
    return {
        "command": command,
        "returncode": proc.returncode,
        "stdout": (proc.stdout or "")[-4000:],
        "stderr": (proc.stderr or "")[-2000:],
        "ok": proc.returncode == 0,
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
    """执行一个工具，返回 {ok, summary, data}。"""
    args = arguments if isinstance(arguments, dict) else {}
    handler = _HANDLERS.get(name)
    if not handler:
        return {"ok": False, "summary": f"未知工具：{name}", "data": {}}
    try:
        data = handler(args)
    except Exception as exc:  # noqa: BLE001 - 需要把失败信息回传给模型
        return {"ok": False, "summary": f"{title(name)}失败：{exc}", "data": {}}
    return {"ok": True, "summary": _summary(name, data), "data": data}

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
    "你是「看山」的思考模式 agent，可以和用户进行长对话并记住多轮上下文。"
    "当任务需要了解项目文件或运行环境时，你可以调用受控工具：fs_list、fs_read、fs_write、shell_run。"
    "fs_list / fs_read 会自动执行；fs_write / shell_run 属于敏感操作，会触发用户权限审核，未获批准前不得假设已执行。"
    "所有工具仅能作用于项目工作目录。请先规划再调用，回答用简体中文，简洁、分点、可执行。"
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
    for item in history[-20:]:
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
        data = json.loads(raw or "{}")
        return data if isinstance(data, dict) else {}
    except Exception:  # noqa: BLE001 - 参数非法按空处理
        return {}


async def think_loop(state: dict[str, Any]):
    """多步 agent loop：规划 → 调工具 → 观察 → 再规划；敏感工具在此暂停等待批准。"""
    while state["step"] < state["max_steps"]:
        for log in run_hooks("before_llm", {"step": state["step"], "session_id": state["session_id"]}):
            yield ("hook", log)
        try:
            resp = await asyncio.to_thread(
                llm.chat, state["messages"], temperature=0.5, tools=TOOLS, tool_choice="auto"
            )
        except Exception as exc:  # noqa: BLE001 - 统一转成友好提示
            state["final"] = friendly_llm_error(exc)
            for log in run_hooks("on_error", {"error": str(exc), "friendly": state["final"]}):
                yield ("hook", log)
            return
        msg = resp.choices[0].message
        calls = list(msg.tool_calls or [])
        entry: dict[str, Any] = {"role": "assistant", "content": msg.content or ""}
        if calls:
            entry["tool_calls"] = [
                {
                    "id": tc.id,
                    "type": "function",
                    "function": {"name": tc.function.name, "arguments": tc.function.arguments or "{}"},
                }
                for tc in calls
            ]
        state["messages"].append(entry)
        for log in run_hooks("after_llm", {"tool_calls": len(calls), "preview": (msg.content or "")[:120]}):
            yield ("hook", log)
        if not calls:
            state["final"] = (msg.content or "").strip()
            return
        paused = False
        for index, tc in enumerate(calls):
            name = tc.function.name
            args = _parse_args(tc.function.arguments or "{}")
            for log in run_hooks("before_tool", {"name": name, "arguments": args, "sensitive": is_sensitive(name)}):
                yield ("hook", log)
            if is_sensitive(name) and not state["approved_calls"].get(tc.id):
                state["pending"] = {
                    "tool_call_id": tc.id,
                    "name": name,
                    "arguments": args,
                    "title": title(name),
                }
                for rest in calls[index + 1:]:
                    state["messages"].append(
                        {
                            "role": "tool",
                            "tool_call_id": rest.id,
                            "content": json.dumps(
                                {"status": "not_executed", "note": "本次未执行，待重新规划"},
                                ensure_ascii=False,
                            ),
                        }
                    )
                yield (
                    "approval",
                    {
                        "session_id": state["session_id"],
                        "tool_call_id": tc.id,
                        "name": name,
                        "title": title(name),
                        "arguments": args,
                    },
                )
                paused = True
                break
            result = run_tool(name, args)
            for log in run_hooks("after_tool", {"name": name, "ok": result["ok"], "summary": result["summary"]}):
                yield ("hook", log)
            yield (
                "tool",
                {
                    "tool_call_id": tc.id,
                    "name": name,
                    "title": title(name),
                    "arguments": args,
                    "ok": result["ok"],
                    "summary": result["summary"],
                    "data": result.get("data", {}),
                },
            )
            state["messages"].append(
                {"role": "tool", "tool_call_id": tc.id, "content": json.dumps(result, ensure_ascii=False)[:6000]}
            )
        if paused:
            return
        state["step"] += 1
    if not state.get("final"):
        try:
            resp = await asyncio.to_thread(llm.chat, state["messages"], temperature=0.4)
            state["final"] = (resp.choices[0].message.content or "").strip()
        except Exception as exc:  # noqa: BLE001 - 兜底
            state["final"] = friendly_llm_error(exc)