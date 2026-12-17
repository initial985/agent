"""内置工具实现（真实执行，非桩）：P0 安全通用 + 文件读写 + 受控执行。"""

from __future__ import annotations

import ast
import base64 as _b64
import hashlib
import json
import operator
import random
import re

import uuid
from datetime import datetime, timezone
from typing import Any

from backend.services import think_agent
from backend.tools.schema import ToolSpec


_OPS = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
    ast.Mod: operator.mod,
    ast.Pow: operator.pow,
    ast.FloorDiv: operator.floordiv,
    ast.USub: operator.neg,
    ast.UAdd: operator.pos,
}


def _require(args: dict[str, Any], key: str) -> Any:
    value = args.get(key)
    if value in (None, "", []):
        raise ValueError(f"缺少参数 {key}")
    return value


# ---------- P0 安全通用 ----------
def _eval_node(node: ast.AST) -> float:
    if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)):
        return node.value
    if isinstance(node, ast.BinOp) and type(node.op) in _OPS:
        return _OPS[type(node.op)](_eval_node(node.left), _eval_node(node.right))
    if isinstance(node, ast.UnaryOp) and type(node.op) in _OPS:
        return _OPS[type(node.op)](_eval_node(node.operand))
    raise ValueError("不支持的表达式成分")


def _calculator(args: dict[str, Any]) -> dict[str, Any]:
    expr = str(_require(args, "expression")).strip()[:200]
    expr = expr.replace("×", "*").replace("÷", "/").replace("％", "%")
    expr = re.sub(r"(\d+(?:\.\d+)?)%", r"(\1/100)", expr)
    tree = ast.parse(expr, mode="eval")
    value = _eval_node(tree.body)
    if isinstance(value, float):
        value = round(value, 10)
    return {"expression": expr, "result": value}


def _current_time(args: dict[str, Any]) -> dict[str, Any]:
    tz_name = str(args.get("timezone") or "Asia/Shanghai")
    fmt = str(args.get("format") or "%Y-%m-%d %H:%M:%S")
    try:
        from zoneinfo import ZoneInfo

        now = datetime.now(ZoneInfo(tz_name))
    except Exception:  # noqa: BLE001 - 时区不可用回退 UTC
        now = datetime.now(timezone.utc)
    return {
        "timezone": tz_name,
        "iso": now.isoformat(),
        "formatted": now.strftime(fmt),
        "timestamp": int(now.timestamp()),
        "weekday": now.strftime("%A"),
    }


def _text_stats(args: dict[str, Any]) -> dict[str, Any]:
    text = str(args.get("text", ""))
    cjk = len(re.findall(r"[\u4e00-\u9fff]", text))
    words = len(re.findall(r"[A-Za-z0-9_]+", text))
    return {
        "chars": len(text),
        "chars_no_space": len(re.sub(r"\s", "", text)),
        "cjk_chars": cjk,
        "latin_words": words,
        "lines": len(text.splitlines()) if text else 0,
    }


def _json_tool(args: dict[str, Any]) -> dict[str, Any]:
    action = str(args.get("action", "format"))
    raw = _require(args, "data")
    obj = json.loads(raw) if isinstance(raw, str) else raw
    if action == "validate":
        return {"valid": True, "type": type(obj).__name__}
    if action == "format":
        return {"result": json.dumps(obj, ensure_ascii=False, indent=2)}
    if action == "minify":
        return {"result": json.dumps(obj, ensure_ascii=False, separators=(",", ":"))}
    if action == "get":
        path = str(_require(args, "path")).split(".")
        cur = obj
        for key in path:
            if isinstance(cur, list):
                cur = cur[int(key)]
            else:
                cur = cur[key]
        return {"result": cur}
    raise ValueError("action 仅支持 validate/format/minify/get")


def _regex_test(args: dict[str, Any]) -> dict[str, Any]:
    pattern = str(_require(args, "pattern"))
    text = str(args.get("text", ""))
    flags = re.IGNORECASE if str(args.get("ignore_case", "")).lower() in ("1", "true", "yes") else 0
    compiled = re.compile(pattern, flags)
    matches = [
        {"match": m.group(0), "start": m.start(), "end": m.end(), "groups": list(m.groups())}
        for m in compiled.finditer(text)
    ]
    return {"count": len(matches), "matches": matches[:50]}


def _hash_text(args: dict[str, Any]) -> dict[str, Any]:
    text = str(args.get("text", ""))
    algo = str(args.get("algo", "sha256")).lower()
    if algo not in ("md5", "sha1", "sha256"):
        raise ValueError("algo 仅支持 md5/sha1/sha256")
    digest = hashlib.new(algo, text.encode("utf-8")).hexdigest()
    return {"algo": algo, "digest": digest}


def _uuid_gen(args: dict[str, Any]) -> dict[str, Any]:
    count = max(1, min(int(args.get("count", 1) or 1), 100))
    return {"items": [str(uuid.uuid4()) for _ in range(count)]}


_LEN = {"mm": 0.001, "cm": 0.01, "m": 1.0, "km": 1000.0}
_WGT = {"g": 0.001, "kg": 1.0, "t": 1000.0, "lb": 0.45359237}
_STO = {"B": 1, "KB": 1024, "MB": 1024**2, "GB": 1024**3, "TB": 1024**4}


def _unit_convert(args: dict[str, Any]) -> dict[str, Any]:
    value = float(_require(args, "value"))
    src = str(_require(args, "from_unit"))
    dst = str(_require(args, "to_unit"))
    cats = {"length": _LEN, "weight": _WGT, "storage": _STO}
    if src in ("c", "f", "k") and dst in ("c", "f", "k"):
        celsius = {"c": value, "f": (value - 32) * 5 / 9, "k": value - 273.15}[src]
        result = {"c": celsius, "f": celsius * 9 / 5 + 32, "k": celsius + 273.15}[dst]
        return {"value": value, "from_unit": src, "to_unit": dst, "result": round(result, 6)}
    for table in cats.values():
        if src in table and dst in table:
            result = value * table[src] / table[dst]
            return {"value": value, "from_unit": src, "to_unit": dst, "result": round(result, 8)}
    raise ValueError("不支持的单位或跨类别换算")


def _base64_tool(args: dict[str, Any]) -> dict[str, Any]:
    action = str(args.get("action", "encode"))
    text = str(_require(args, "text"))
    if action == "encode":
        return {"result": _b64.b64encode(text.encode("utf-8")).decode("ascii")}
    if action == "decode":
        return {"result": _b64.b64decode(text.encode("ascii")).decode("utf-8", "ignore")}
    raise ValueError("action 仅支持 encode/decode")


def _random_pick(args: dict[str, Any]) -> dict[str, Any]:
    items = args.get("items")
    if not isinstance(items, list) or not items:
        raise ValueError("items 需为非空数组")
    count = max(1, min(int(args.get("count", 1) or 1), len(items)))
    if str(args.get("shuffle", "")).lower() in ("1", "true", "yes"):
        pool = list(items)
        random.shuffle(pool)
        return {"result": pool}
    return {"result": random.sample(items, count)}


# ---------- 文件 / 执行（复用 think_agent 安全边界 + 沙箱执行）----------
def _run_tests(args: dict[str, Any]) -> dict[str, Any]:
    target = str(args.get("target", "tests")).strip() or "tests"
    # 仅允许项目内相对路径；段内至少一个非点字符，借正则天然禁止 .. 穿越与绝对路径
    if not re.fullmatch(r"[A-Za-z0-9_\-]+(?:[./\\][A-Za-z0-9_\-]+)*", target):
        raise ValueError("target 仅允许项目内相对路径，且不得越界（不允许 .. 或绝对路径）")
    from backend import config
    from backend.tools import sandbox

    result = sandbox.run_sandboxed(
        "{python} -m pytest " + target + " -q",
        writable_subdir=config.SANDBOX_WRITABLE_SUBDIR,
        timeout=290,
    )
    output = (result.stdout or "") + (result.stderr or "")
    return {
        "returncode": result.returncode,
        "engine": result.engine,
        "timed_out": result.timed_out,
        "ok": result.ok,
        "tail": output[-2000:],
    }


def _obj(properties: dict[str, Any], required: list[str] | None = None) -> dict[str, Any]:
    return {"type": "object", "properties": properties, "required": required or []}


def build_specs() -> list[ToolSpec]:
    return [
        ToolSpec("calculator", "计算器", "安全计算数学表达式（支持 + - * / () 与百分比）。",
                 _obj({"expression": {"type": "string", "description": "如 12*8/(1+3)+5%"}}, ["expression"]),
                 _calculator, risk="low", tags=["math"]),
        ToolSpec("current_time", "当前时间", "获取指定时区的当前日期时间。",
                 _obj({"timezone": {"type": "string"}, "format": {"type": "string"}}), _current_time,
                 risk="low", tags=["time"]),
        ToolSpec("text_stats", "文本统计", "统计字符数、中文数、英文词数、行数。",
                 _obj({"text": {"type": "string"}}, ["text"]), _text_stats, risk="low", tags=["text"]),
        ToolSpec("json_tool", "JSON 工具", "校验/美化/压缩 JSON 或按点路径取值。",
                 _obj({"action": {"type": "string", "enum": ["validate", "format", "minify", "get"]},
                       "data": {"type": "string"}, "path": {"type": "string"}},
                      ["action", "data"]), _json_tool, risk="low", tags=["json"]),
        ToolSpec("regex_test", "正则测试", "用正则匹配文本并返回命中与分组。",
                 _obj({"pattern": {"type": "string"}, "text": {"type": "string"},
                       "ignore_case": {"type": "string"}}, ["pattern", "text"]),
                 _regex_test, risk="low", tags=["regex"]),
        ToolSpec("hash_text", "文本摘要", "计算 md5/sha1/sha256 摘要。",
                 _obj({"text": {"type": "string"}, "algo": {"type": "string"}}, ["text"]),
                 _hash_text, risk="low", tags=["hash"]),
        ToolSpec("uuid_gen", "UUID 生成", "生成 UUID（默认 v4）。",
                 _obj({"count": {"type": "integer"}}), _uuid_gen, risk="low", tags=["id"]),
        ToolSpec("unit_convert", "单位换算", "长度/重量/存储/温度换算。",
                 _obj({"value": {"type": "number"}, "from_unit": {"type": "string"},
                       "to_unit": {"type": "string"}}, ["value", "from_unit", "to_unit"]),
                 _unit_convert, risk="low", tags=["unit"]),
        ToolSpec("base64_tool", "Base64", "base64 编码/解码。",
                 _obj({"action": {"type": "string", "enum": ["encode", "decode"]},
                       "text": {"type": "string"}}, ["action", "text"]),
                 _base64_tool, risk="low", tags=["codec"]),
        ToolSpec("random_pick", "随机抽取", "从候选列表随机抽取或洗牌。",
                 _obj({"items": {"type": "array"}, "count": {"type": "integer"},
                       "shuffle": {"type": "string"}}, ["items"]),
                 _random_pick, risk="low", tags=["random"]),
        ToolSpec("fs_list", "列出目录", "列出项目工作目录下的文件与子目录（只读）。",
                 _obj({"path": {"type": "string"}}), think_agent._fs_list, risk="mid", tags=["fs"]),
        ToolSpec("fs_read", "读取文件", "读取项目工作目录内的文本文件（只读，屏蔽敏感文件）。",
                 _obj({"path": {"type": "string"}}, ["path"]), think_agent._fs_read, risk="mid", tags=["fs"]),
        ToolSpec("fs_write", "写入文件", "在 output/ 沙箱目录写入/覆盖文本文件（仅可写 output/，超出即拒绝；敏感，需审批）。",
                 _obj({"path": {"type": "string", "description": "相对 output/ 的路径，如 report.txt"},
                       "content": {"type": "string"}},
                      ["path", "content"]), think_agent._fs_write,
                 risk="high", requires_approval=True, idempotent=False, tags=["fs"]),
        ToolSpec("shell_run", "运行命令", "运行白名单命令（敏感，需审批）。",
                 _obj({"command": {"type": "string"}}, ["command"]), think_agent._shell_run,
                 risk="high", requires_approval=True, idempotent=False, tags=["shell"]),
        ToolSpec("run_tests", "运行测试", "运行 pytest 并返回摘要（敏感，需审批）。",
                 _obj({"target": {"type": "string"}}), _run_tests,
                 risk="high", requires_approval=True, idempotent=False, timeout_s=300, tags=["shell", "test"]),
    ]