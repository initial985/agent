"""兼容门面：对外暴露 classify/dispatch，内部委托生产级 backend.services.intent。

保留旧函数签名 dict 进出，避免破坏既有调用方（main.py 等）。
"""

from __future__ import annotations

from backend.services.intent import classify as _classify
from backend.services.intent import dispatch as _dispatch
from backend.services.intent.metrics import metrics
from backend.services.intent.registry import registry


def classify(text: str, context: str = "", history: str = "") -> dict:
    return _classify(text, context=context, history=history).model_dump()


def dispatch(text: str, context: str = "", history: str = "") -> dict:
    return _dispatch(text, context=context, history=history)


def metrics_snapshot() -> dict:
    return metrics.snapshot()


def list_intents() -> list[dict]:
    return [spec.public() for spec in registry.all()]