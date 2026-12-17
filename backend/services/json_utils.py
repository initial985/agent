"""模型 JSON 输出稳健解析：剥离代码块、提取平衡括号、修复常见脏格式。

模型（尤其不支持严格 json_schema 的网关）常返回：
- ```json ... ``` 代码块；
- JSON 前后夹带解释文字；
- 尾随逗号、中文引号、Python 风格单引号 / True / False / None。

本模块把这些都尽量“救回来”，只有彻底无法解析才抛 JsonParseError，从而把“重试”从常态降为兜底。
"""

from __future__ import annotations

import ast
import json
import re
from typing import Any

from backend import config


class JsonParseError(ValueError):
    """无法从模型输出中解析出 JSON 对象。"""


_STATS = {"direct": 0, "repaired": 0, "failed": 0}


def _try(code: str) -> tuple[bool, Any]:
    try:
        return True, json.loads(code)
    except Exception:  # noqa: BLE001 - 交给后续策略
        return False, None


def _strip_fences(text: str) -> list[str]:
    return [m.group(1).strip() for m in re.finditer(r"```(?:json|JSON)?\s*(.*?)```", text, re.S)]


def _balanced(text: str) -> list[str]:
    """从每个 { 或 [ 起，按括号平衡截取片段，跳过字符串内的括号。"""
    results: list[str] = []
    for start, ch in enumerate(text):
        if ch not in "{[":
            continue
        open_ch = ch
        close_ch = "}" if ch == "{" else "]"
        depth = 0
        in_str = False
        esc = False
        for i in range(start, len(text)):
            c = text[i]
            if in_str:
                if esc:
                    esc = False
                elif c == "\\":
                    esc = True
                elif c == '"':
                    in_str = False
                continue
            if c == '"':
                in_str = True
            elif c == open_ch:
                depth += 1
            elif c == close_ch:
                depth -= 1
                if depth == 0:
                    results.append(text[start : i + 1])
                    break
    return results


def _repair(code: str) -> str:
    s = code.strip().lstrip("\ufeff")
    s = s.replace("“", '"').replace("”", '"').replace("‘", "'").replace("’", "'")
    s = re.sub(r",\s*([}\]])", r"\1", s)  # 去尾随逗号
    return s


def _python_literal(code: str) -> tuple[bool, Any]:
    try:
        value = ast.literal_eval(code)
        if isinstance(value, (dict, list)):
            return True, value
    except Exception:  # noqa: BLE001
        pass
    return False, None


def parse_json_loose(text: Any) -> Any:
    """尽最大努力把模型输出解析成 dict/list；失败抛 JsonParseError（ValueError 子类）。"""
    if isinstance(text, (dict, list)):
        return text
    s = (text or "").strip()
    if not s:
        raise JsonParseError("模型输出为空")

    candidates: list[str] = [s]
    if config.LLM_JSON_REPAIR:
        candidates += _strip_fences(s)
        candidates += _balanced(s)

    for cand in candidates:
        ok, val = _try(cand)
        if ok:
            _STATS["direct"] += 1
            return val
        if not config.LLM_JSON_REPAIR:
            continue
        fixed = _repair(cand)
        if fixed != cand:
            ok, val = _try(fixed)
            if ok:
                _STATS["repaired"] += 1
                return val
        ok, val = _python_literal(fixed)
        if ok:
            _STATS["repaired"] += 1
            return val

    _STATS["failed"] += 1
    raise JsonParseError("模型输出无法解析为 JSON")


def stats() -> dict[str, int]:
    return dict(_STATS)