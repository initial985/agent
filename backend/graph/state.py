"""LangGraph 全局 State 定义。

Router 先识别意图（debate / qa / chat / gossip / clarify），再决定走哪条路。
每个节点返回增量字典，由 LangGraph 合并。
"""

from __future__ import annotations

from typing import Any, TypedDict


class MediateState(TypedDict, total=False):
    # ---- 输入 ----
    topic: str
    raw_topic: str
    nickname: str
    user_stance: str
    clarify_context: str
    hot_summary: str
    user_id: str
    memory_context: str
    rag_context: str
    rag_citations: list[dict[str, Any]]
    skill_traces: list[dict[str, Any]]

    # ---- Router 产出 ----
    intent: str  # debate / qa / chat / gossip / clarify
    need_clarify: bool
    clarify_question: str
    safety_flag: bool
    safety_note: str

    # ---- 非争议分支产出 ----
    answer: str

    # ---- Planner 产出 ----
    plan: list[str]
    research_round: int
    max_rounds: int
    next_action: str

    # ---- Researcher / Assess 产出 ----
    evidence: list[dict[str, Any]]
    no_data: bool
    queries: list[str]
    research_notes: list[str]

    # ---- Analyst 产出 ----
    pro_points: list[str]
    con_points: list[str]
    fallacies: list[dict[str, Any]]
    emotion: dict[str, Any]
    reflection: str
    spectrum: dict[str, int]
    bias_check: dict[str, Any] | None

    # ---- Critic 产出 ----
    critic: dict[str, Any]
    needs_rework: bool
    feedback: str
    rework_count: int

    # ---- 思考过程 ----
    thought: str

    # ---- Writer 产出 ----
    narration: str
    reply_script: str
    report: dict[str, Any]