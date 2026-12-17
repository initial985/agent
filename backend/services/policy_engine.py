"""配置化拦截策略引擎：从 JSON/YAML 规则文件加载，注册为 before_tool / before_llm 策略钩子。

规则示例（列表，逐条 match，全部条件满足才命中）：
    {"id": "deny-dangerous-shell", "phase": "before_tool",
     "match": {"tool": "shell_run", "args_contains_any": ["rm -rf", "mkfs"]},
     "action": "deny", "reason": "命中危险命令黑名单"}

action 取值：deny / require_approval / rewrite（rewrite 需给 arguments）。
引擎在所有命中中按 deny > require_approval > rewrite 取最高优先级返回给 run_policy。
"""

from __future__ import annotations

import fnmatch
import json
import re
from pathlib import Path
from typing import Any

from backend import config

_PRIORITY = {"deny": 4, "require_approval": 3, "rewrite": 2, "allow": 1}
_RULES: list[dict[str, Any]] = []
_installed = False


def _resolve(path: str | None) -> Path:
    target = Path(path or config.POLICY_RULES_PATH)
    return target if target.is_absolute() else Path(config.ROOT) / target


def load_rules(path: str | None = None) -> list[dict[str, Any]]:
    target = _resolve(path)
    if not target.exists():
        return []
    try:
        text = target.read_text(encoding="utf-8")
    except Exception:  # noqa: BLE001
        return []
    data: Any = None
    if target.suffix.lower() in (".yaml", ".yml"):
        try:
            import yaml  # type: ignore

            data = yaml.safe_load(text)
        except Exception:  # noqa: BLE001 - 无 PyYAML 或解析失败
            return []
    else:
        try:
            data = json.loads(text)
        except Exception:  # noqa: BLE001
            return []
    rules = data.get("rules") if isinstance(data, dict) else data
    if not isinstance(rules, list):
        return []
    return [rule for rule in rules if isinstance(rule, dict)]


def _args_text(arguments: Any) -> str:
    try:
        return json.dumps(arguments or {}, ensure_ascii=False)
    except Exception:  # noqa: BLE001
        return str(arguments)


def _match(rule: dict[str, Any], payload: dict[str, Any]) -> bool:
    match = rule.get("match") or {}
    tool = str(payload.get("name") or "")
    if "tool" in match:
        pattern = str(match["tool"])
        if not (tool == pattern or fnmatch.fnmatch(tool, pattern)):
            return False
    args = payload.get("arguments") or {}
    text = _args_text(args)
    contains_any = match.get("args_contains_any")
    if contains_any and not any(keyword and keyword in text for keyword in contains_any):
        return False
    regex = match.get("args_regex")
    if regex:
        try:
            if not re.search(regex, text):
                return False
        except re.error:
            return False
    return True


def evaluate(payload: dict[str, Any]) -> dict[str, Any] | None:
    best: dict[str, Any] | None = None
    best_rank = 0
    for rule in _RULES:
        if not _match(rule, payload):
            continue
        action = str(rule.get("action", "deny")).lower()
        rank = _PRIORITY.get(action, 0)
        if rank > best_rank:
            best_rank = rank
            best = {"action": action, "reason": rule.get("reason", ""), "arguments": rule.get("arguments")}
    return best


def make_hook(phase: str):
    def _policy_hook(payload: dict[str, Any]) -> dict[str, Any] | None:
        return evaluate(payload)

    _policy_hook.__name__ = f"policy_{phase}"
    return _policy_hook


def uninstall() -> None:
    from backend.services import think_agent

    for phase in ("before_tool", "before_llm"):
        hooks = think_agent._HOOKS.get(phase, [])
        hooks[:] = [hook for hook in hooks if not getattr(hook, "__name__", "").startswith("policy_")]


def install(path: str | None = None) -> int:
    """加载规则并注册策略钩子（幂等：重复调用先卸载再装）。返回规则条数。"""
    global _RULES, _installed
    _RULES = load_rules(path)
    if not config.POLICY_ENABLED:
        return len(_RULES)
    from backend.services import think_agent

    uninstall()
    for phase in ("before_tool", "before_llm"):
        think_agent.register_hook(phase, make_hook(phase))
    _installed = True
    return len(_RULES)


def reload(path: str | None = None) -> int:
    return install(path)


def stats() -> dict[str, Any]:
    return {"enabled": config.POLICY_ENABLED, "rules": len(_RULES), "installed": _installed}