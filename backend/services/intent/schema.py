"""意图识别子系统：数据契约（Pydantic v2）。"""

from __future__ import annotations

from enum import Enum

from pydantic import BaseModel, Field

ALLOWED_SLOT_KEYS = {"query", "top_k", "time_range", "doc_name", "stance", "risk", "steps", "entities"}


class Intent(str, Enum):
    RAG_QA = "rag_qa"
    ZHIHU_SEARCH = "zhihu_search"
    MEDIATE = "mediate"
    GOSSIP = "gossip"
    TOOL = "tool"
    CHAT = "chat"
    CLARIFY = "clarify"


class IntentResult(BaseModel):
    intent: str = Intent.CLARIFY.value
    confidence: float = Field(default=0.0, ge=0.0, le=1.0)
    slots: dict = Field(default_factory=dict)
    reason: str = ""
    source: str = "fallback"  # rule | llm | fallback
    model: str = ""
    latency_ms: int = 0
    trace: list[dict] = Field(default_factory=list)


class AbilityResult(BaseModel):
    ok: bool = True
    reply: str = ""
    data: dict = Field(default_factory=dict)
    error: str = ""
    requires_approval: bool = False
    next: str = ""
    elapsed_ms: int = 0