"""分发器：意图门控 → 槽位校验 → 能力执行 → 指标。"""

from __future__ import annotations

import time

from backend.services.intent.abilities import run_ability
from backend.services.intent.classifier import classify
from backend.services.intent.metrics import metrics
from backend.services.intent.registry import registry
from backend.services.intent.schema import IntentResult


def _as_clarify(result: IntentResult, reason: str) -> IntentResult:
    return IntentResult(
        intent="clarify",
        confidence=result.confidence,
        slots=result.slots,
        reason=f"{result.reason}；{reason}".strip("；"),
        source=result.source,
        latency_ms=result.latency_ms,
        trace=result.trace,
    )


def dispatch(text: str, context: str = "", history: str = "") -> dict:
    started = time.perf_counter()
    result = classify(text, context=context, history=history)
    spec = registry.get(result.intent)

    if result.intent != "clarify" and spec is not None and result.confidence < spec.confidence_floor:
        result = _as_clarify(result, "置信度不足，转为澄清")
        spec = registry.get("clarify")

    if spec is not None and spec.required_slots and result.intent != "clarify":
        missing = [key for key in spec.required_slots if not result.slots.get(key)]
        if missing:
            result = _as_clarify(result, f"缺少必要信息 {missing}")
            spec = registry.get("clarify")

    ability = spec.ability if spec else "clarify"
    ability_result = run_ability(ability, result.slots)
    elapsed = int((time.perf_counter() - started) * 1000)

    metrics.record(
        intent=result.intent,
        confidence=result.confidence,
        source=result.source,
        degraded=(result.source != "llm"),
        ok=ability_result.ok,
        latency_ms=elapsed,
    )

    payload = result.model_dump()
    payload.update(
        {
            "reply": ability_result.reply,
            "data": ability_result.data,
            "action": ability,
            "ok": ability_result.ok,
            "error": ability_result.error,
            "requires_approval": ability_result.requires_approval,
            "next": ability_result.next or None,
            "elapsed_ms": elapsed,
        }
    )
    return payload