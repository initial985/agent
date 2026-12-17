"""Token 经济性中枢：估算、上下文裁剪、按任务输出预算、用量计量。

设计目标（低成本但不牺牲可用性）：
- 证据精选：按赞赏数与正反均衡挑选 top_k，每条摘要截断，避免 analyze/review 各读全量原文；
- 输出预算：为每类任务设定 max_tokens，杜绝"输出不设限"的隐性浪费；
- 用量估算：不依赖各家 usage 字段，按字符粗估 token，供 /api/metrics/tokens 观测与回归对比。
"""

from __future__ import annotations

from typing import Any

from backend import config

# 各任务的输出 token 上限（均衡档：够用即可，不追求长篇）
TASK_MAX_TOKENS: dict[str, int] = {
    "intent": 64,
    "rewrite": 96,
    "route": 64,
    "answer": 400,
    "chat": 120,
    "gossip": 500,
    "analyze": 600,
    "review": 120,
    "compose": 500,
    "explore": 360,
    "structured": 700,
}

_USAGE: dict[str, Any] = {"calls": 0, "prompt_tokens": 0, "completion_tokens": 0, "by_task": {}}


def max_tokens_for(task: str, default: int = 400) -> int:
    return TASK_MAX_TOKENS.get(task, default)


def estimate_tokens(text: str) -> int:
    """粗估 token：中日韩字符≈1 token/字，其余按 4 字符≈1 token。"""
    if not text:
        return 0
    cjk = sum(1 for ch in text if "\u4e00" <= ch <= "\u9fff")
    other = len(text) - cjk
    return cjk + (other + 3) // 4


def estimate_messages_tokens(messages: list[dict[str, Any]]) -> int:
    total = 0
    for item in messages or []:
        content = item.get("content") if isinstance(item, dict) else None
        if isinstance(content, str):
            total += estimate_tokens(content)
        elif content is not None:
            total += estimate_tokens(str(content))
    return total


def cap_text(text: Any, limit_chars: int) -> str:
    """按字符截断文本，保留开头（标题/首段信息密度最高）。"""
    s = str(text or "").strip()
    if limit_chars <= 0 or len(s) <= limit_chars:
        return s
    return s[:limit_chars] + "…"


def _votes(item: dict[str, Any]) -> int:
    try:
        return int(item.get("votes", 0) or 0)
    except (TypeError, ValueError):
        return 0


def pick_evidence(
    evidence: list[dict[str, Any]] | None,
    top_k: int | None = None,
    excerpt_chars: int | None = None,
) -> list[dict[str, Any]]:
    """按正反均衡 + 高赞优先挑选证据，并对每条的 excerpt 截断。

    正/反/中立三桶各自按赞赏数降序，再轮转取用，保证送进模型的是"有代表性且不偏科"的少量证据。
    """
    top_k = config.TOKEN_EVIDENCE_TOP_K if top_k is None else top_k
    excerpt_chars = config.TOKEN_EXCERPT_CHARS if excerpt_chars is None else excerpt_chars
    items = [e for e in (evidence or []) if isinstance(e, dict)]
    if top_k <= 0 or len(items) <= top_k:
        pool = items
    else:
        buckets: dict[str, list[dict[str, Any]]] = {"pro": [], "con": [], "neutral": []}
        for e in items:
            stance = e.get("stance")
            buckets[stance if stance in buckets else "neutral"].append(e)
        for bucket in buckets.values():
            bucket.sort(key=_votes, reverse=True)
        pool: list[dict[str, Any]] = []
        while len(pool) < top_k and any(buckets.values()):
            for key in ("pro", "con", "neutral"):
                if buckets[key] and len(pool) < top_k:
                    pool.append(buckets[key].pop(0))
    return [
        {
            "title": cap_text(e.get("title", ""), 60),
            "stance": e.get("stance"),
            "excerpt": cap_text(e.get("excerpt", ""), excerpt_chars),
        }
        for e in pool
    ]


def window_history(history: list[dict[str, Any]] | None, turns: int | None = None) -> list[dict[str, Any]]:
    """只保留最近若干条 user/assistant 消息（每轮≈2 条），更早的交给记忆摘要。"""
    turns = config.TOKEN_HISTORY_TURNS if turns is None else turns
    keep = max(2, turns * 2)
    clean = [
        h
        for h in (history or [])
        if isinstance(h, dict) and h.get("role") in ("user", "assistant") and isinstance(h.get("content"), str)
    ]
    return clean[-keep:]


def record_usage(task: str, prompt_chars: int = 0, completion_chars: int = 0) -> None:
    prompt_tokens = estimate_tokens("x" * prompt_chars) if prompt_chars else 0
    completion_tokens = estimate_tokens("x" * completion_chars) if completion_chars else 0
    _USAGE["calls"] += 1
    _USAGE["prompt_tokens"] += prompt_tokens
    _USAGE["completion_tokens"] += completion_tokens
    bucket = _USAGE["by_task"].setdefault(task, {"calls": 0, "prompt_tokens": 0, "completion_tokens": 0})
    bucket["calls"] += 1
    bucket["prompt_tokens"] += prompt_tokens
    bucket["completion_tokens"] += completion_tokens


def snapshot() -> dict[str, Any]:
    return {
        "enabled": config.TOKEN_BUDGET_ENABLED,
        "totals": dict(_USAGE),
        "by_task": {k: dict(v) for k, v in _USAGE["by_task"].items()},
    }