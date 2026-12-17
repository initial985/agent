"""统一执行器：入参容错修复 → 校验 → 审批门控 → 超时执行 → 重试 → 熔断 → 错误分类 → 审计。

三类失败的解决办法：
- 参数出错（invalid_args）：JSON 参数稳健解析；按 schema 做类型强制（"3"→3、"true"→True、"a,b"→["a","b"]）；
  剔除未知字段；修复后仍缺必填才判为参数错误，并给出可直接照做的建议。
- 超时（timeout）：仅对「幂等工具」自动重试（指数退避 + 抖动），写操作不自动重试以防重复副作用。
- 工具失败（exception/upstream）：上游抖动可重试；连续失败触发熔断，冷却期内快速失败，避免雪崩拖垮服务。

超时：将 handler 提交到线程池，按 ToolSpec.timeout_s 取结果；沙箱型 handler 内部还有更短的硬超时
（会先于线程池超时返回并强杀进程/容器），线程池超时仅作最后兜底。
"""

from __future__ import annotations

import random
import time
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import TimeoutError as FutureTimeout
from typing import Any

from backend.tools.registry import registry

AUDIT_LOG: list[dict[str, Any]] = []
_POOL = ThreadPoolExecutor(max_workers=8, thread_name_prefix="tool")

# 熔断：某工具连续失败 BREAKER_THRESHOLD 次后进入 BREAKER_COOLDOWN_S 秒冷却
BREAKER_THRESHOLD = 5
BREAKER_COOLDOWN_S = 30.0
_BREAKER: dict[str, dict[str, float]] = {}

_STATS = {"calls": 0, "ok": 0, "failed": 0, "retried": 0, "repaired_args": 0, "circuit_open": 0}

_SUGGESTIONS = {
    "invalid_args": "请检查必填字段与参数类型后重试（数字传数字、布尔传布尔、数组传数组）。",
    "timeout": "执行超时，已自动重试仍失败；请简化输入、缩小范围或稍后再试。",
    "upstream": "上游服务抖动，可稍后重试。",
    "exception": "工具实现异常，重试无法解决，请换用其他工具或反馈问题。",
    "need_approval": "该操作为敏感操作，需用户确认后带 approved=true 再次调用。",
    "not_found": "工具未注册，请确认工具名。",
    "circuit_open": "该工具连续失败，已短暂熔断；请稍后再试或换用其他工具。",
}


def _classify(exc: BaseException) -> tuple[str, bool]:
    name = type(exc).__name__.lower()
    text = str(exc).lower()
    if isinstance(exc, ValueError):
        return "invalid_args", False
    if "timeout" in name or "timed out" in text:
        return "timeout", True
    if "connection" in name or "connection" in text or "refused" in text or "unreachable" in text:
        return "upstream", True
    return "exception", False


def _coerce_scalar(value: Any, ptype: str | None) -> tuple[Any, bool]:
    if ptype in ("integer", "number"):
        if isinstance(value, bool):
            return value, False
        if isinstance(value, (int, float)):
            target = int(value) if ptype == "integer" else float(value)
            return target, target != value
        if isinstance(value, str):
            s = value.strip().replace(",", "")
            try:
                target = int(float(s)) if ptype == "integer" else float(s)
                return target, True
            except ValueError:
                return value, False
        return value, False
    if ptype == "boolean":
        if isinstance(value, bool):
            return value, False
        if isinstance(value, str):
            low = value.strip().lower()
            if low in ("true", "1", "yes", "on"):
                return True, True
            if low in ("false", "0", "no", "off"):
                return False, True
        return value, False
    if ptype == "string":
        if isinstance(value, str):
            return value, False
        if isinstance(value, (int, float, bool)):
            return str(value), True
        return value, False
    return value, False


def coerce_args(spec, args: dict[str, Any] | None) -> tuple[dict[str, Any], bool]:
    """按 schema 修复参数：类型强制、逗号串转数组、剔除未知字段。返回 (args, repaired)。"""
    args = dict(args or {})
    props = (spec.parameters or {}).get("properties") or {}
    repaired = False
    if props:
        for key in list(args.keys()):
            if key not in props:
                args.pop(key, None)
                repaired = True
    for key, schema in props.items():
        if key not in args:
            continue
        ptype = (schema or {}).get("type")
        val = args[key]
        if ptype == "array" and isinstance(val, str):
            args[key] = [item.strip() for item in val.split(",") if item.strip()]
            repaired = True
        else:
            new_val, changed = _coerce_scalar(val, ptype)
            if changed:
                args[key] = new_val
                repaired = True
    return args, repaired


def _validate(spec, args: dict[str, Any]) -> tuple[str, list[str]]:
    required = (spec.parameters or {}).get("required") or []
    missing = [key for key in required if key not in args or args.get(key) in (None, "")]
    if missing:
        return f"缺少必填参数：{', '.join(missing)}", missing
    return "", []


def _breaker_open(name: str) -> bool:
    state = _BREAKER.get(name)
    if not state:
        return False
    open_until = state.get("open_until", 0.0)
    if open_until > time.time():
        return True
    if open_until:  # 已过冷却期，重置计数（未熔断时 open_until=0，需保留失败计数）
        _BREAKER.pop(name, None)
    return False


def _breaker_fail(name: str) -> None:
    state = _BREAKER.setdefault(name, {"fails": 0.0, "open_until": 0.0})
    state["fails"] = state.get("fails", 0) + 1
    if state["fails"] >= BREAKER_THRESHOLD:
        state["open_until"] = time.time() + BREAKER_COOLDOWN_S
        state["fails"] = 0


def _breaker_reset(name: str) -> None:
    _BREAKER.pop(name, None)


def _attempt(spec, args: dict[str, Any]) -> dict[str, Any]:
    """单次执行（含超时兜底），返回统一 payload。"""
    started = time.perf_counter()
    future = _POOL.submit(spec.handler, args)
    try:
        result = future.result(timeout=spec.timeout_s)
        elapsed = int((time.perf_counter() - started) * 1000)
        payload: dict[str, Any] = {
            "ok": True, "tool": spec.name, "elapsed_ms": elapsed, "result": result,
        }
        if isinstance(result, dict) and result.get("engine"):
            payload["engine"] = result["engine"]
        return payload
    except FutureTimeout:
        future.cancel()
        elapsed = int((time.perf_counter() - started) * 1000)
        return {
            "ok": False, "tool": spec.name, "error": f"工具执行超时（>{spec.timeout_s}s）",
            "type": "timeout", "retryable": True, "timeout": True, "result": {},
            "elapsed_ms": elapsed, "suggestion": _SUGGESTIONS["timeout"],
        }
    except Exception as exc:  # noqa: BLE001 - 工具异常隔离，不拖垮服务
        etype, retryable = _classify(exc)
        elapsed = int((time.perf_counter() - started) * 1000)
        return {
            "ok": False, "tool": spec.name, "error": str(exc)[:300],
            "type": etype, "retryable": retryable, "timeout": False, "result": {},
            "elapsed_ms": elapsed, "suggestion": _SUGGESTIONS.get(etype, ""),
        }


def _audit(payload: dict[str, Any], spec, attempts: int) -> None:
    AUDIT_LOG.append(
        {
            "tool": spec.name, "ok": payload.get("ok"), "risk": spec.risk,
            "elapsed_ms": payload.get("elapsed_ms", 0), "type": payload.get("type", ""),
            "timeout": payload.get("timeout", False), "engine": payload.get("engine"),
            "attempts": attempts,
        }
    )
    if len(AUDIT_LOG) > 200:
        del AUDIT_LOG[:-200]


def execute(name: str, args: dict[str, Any] | None = None, approved: bool = False) -> dict[str, Any]:
    spec = registry.get(name)
    if not spec:
        _STATS["calls"] += 1
        _STATS["failed"] += 1
        return {
            "ok": False, "tool": name, "error": f"未注册的工具：{name}", "type": "not_found",
            "retryable": False, "suggestion": _SUGGESTIONS["not_found"],
        }
    _STATS["calls"] += 1

    args, repaired = coerce_args(spec, args)
    if repaired:
        _STATS["repaired_args"] += 1

    invalid, missing = _validate(spec, args)
    if invalid:
        _STATS["failed"] += 1
        return {
            "ok": False, "tool": name, "error": invalid, "type": "invalid_args",
            "retryable": False, "missing": missing, "args": args,
            "suggestion": _SUGGESTIONS["invalid_args"],
        }

    if spec.requires_approval and not approved:
        return {
            "ok": False, "tool": name, "need_approval": True, "risk": spec.risk, "args": args,
            "type": "need_approval", "retryable": False,
            "message": "该工具为敏感操作，请用户确认后带 approved=true 再次调用。",
            "suggestion": _SUGGESTIONS["need_approval"],
        }

    if _breaker_open(name):
        _STATS["circuit_open"] += 1
        return {
            "ok": False, "tool": name, "error": _SUGGESTIONS["circuit_open"], "type": "circuit_open",
            "retryable": True, "suggestion": _SUGGESTIONS["circuit_open"],
        }

    max_attempts = 1 + (spec.max_retries if spec.idempotent else 0)
    payload: dict[str, Any] = {}
    attempts = 0
    for attempt in range(max_attempts):
        attempts += 1
        if attempt > 0:
            _STATS["retried"] += 1
            delay = spec.retry_backoff_s * (2 ** (attempt - 1)) + random.uniform(0, 0.05)
            time.sleep(delay)
        payload = _attempt(spec, args)
        if payload["ok"]:
            _breaker_reset(name)
            _STATS["ok"] += 1
            payload["attempts"] = attempts
            _audit(payload, spec, attempts)
            return payload
        # 不可重试，或非幂等（有副作用）→ 立即停止，交回上层决策
        if not payload.get("retryable") or not spec.idempotent:
            break

    _breaker_fail(name)
    _STATS["failed"] += 1
    payload["attempts"] = attempts
    payload["repaired_args"] = repaired
    if attempts > 1:
        payload["error"] = f"{payload.get('error', '')}（已尝试 {attempts} 次）"
    _audit(payload, spec, attempts)
    return payload


def stats() -> dict[str, Any]:
    now = time.time()
    open_list = [name for name, state in _BREAKER.items() if state.get("open_until", 0) > now]
    return {"totals": dict(_STATS), "breaker_open": open_list}