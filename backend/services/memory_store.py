from __future__ import annotations

import json
import math
import re
import threading
import time
import uuid
from pathlib import Path
from typing import Any

from backend.services import context_manager

_DATA_PATH = Path(__file__).resolve().parent.parent / "data" / "user_memory.json"
_LOCK = threading.RLock()
_MAX_TURNS = 40
_MAX_TOPICS = 20
_MAX_FACTS = 60
_REFERENCE_WORDS = ("上次", "之前", "刚才", "继续聊", "接着聊", "那个话题", "上一个")


def _load() -> dict[str, Any]:
    if not _DATA_PATH.exists():
        return {"users": {}}
    try:
        with _DATA_PATH.open("r", encoding="utf-8") as f:
            data = json.load(f)
    except Exception:
        return {"users": {}}
    if not isinstance(data, dict):
        return {"users": {}}
    data.setdefault("users", {})
    return data


def _save(data: dict[str, Any]) -> None:
    _DATA_PATH.parent.mkdir(parents=True, exist_ok=True)
    tmp = _DATA_PATH.with_suffix(".tmp")
    with tmp.open("w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    tmp.replace(_DATA_PATH)


def _empty(user_id: str) -> dict[str, Any]:
    return {
        "user_id": user_id,
        "nickname": "",
        "turns": [],
        "topics": [],
        "total_turns": 0,
        "summary": "还没有历史对话",
        "last_topic": "",
        "facts": [],
        "updated_at": "",
    }


def _refresh(item: dict[str, Any]) -> None:
    topics = list(item.get("topics") or [])
    total = int(item.get("total_turns") or len(item.get("turns") or []))
    if topics:
        item["summary"] = f"已进行 {total} 轮对话；最近关注：{'、'.join(topics[-3:])}"
    else:
        item["summary"] = f"已进行 {total} 轮对话" if total else "还没有历史对话"
    item["last_topic"] = topics[-1] if topics else ""
    item["updated_at"] = time.strftime("%Y-%m-%d %H:%M:%S")


_KIND_WEIGHT = {"stance": 4, "decision": 3, "preference": 3, "fact": 2, "topic": 1}


def _cosine(a: list[float], b: list[float]) -> float:
    if not a or not b or len(a) != len(b):
        return 0.0
    return sum(x * y for x, y in zip(a, b))  # 向量均已 L2 归一化


def _extract_facts(user_message, assistant_message, topic, stance) -> list[dict[str, Any]]:
    """从一轮对话中抽取结构化记忆：立场 / 事实 / 偏好 / 结论 / 话题。"""
    now = time.time()
    facts: list[dict[str, Any]] = []
    user = (user_message or "").strip()
    assistant = (assistant_message or "").strip()
    st = (stance or "").strip() or context_manager._detect_stance(user)
    if st:
        facts.append({"text": f"用户立场：{st}", "kind": "stance", "source": "user", "confidence": 0.8, "ts": now})
    for sent in context_manager._salient_sentences(user):
        kind = "preference" if any(w in sent for w in ("我喜欢", "我要", "我希望", "想要", "偏好")) else "fact"
        facts.append({"text": sent, "kind": kind, "source": "user", "confidence": 0.6, "ts": now})
    for sent in re.split(r"[。！？!?\n]", assistant):
        s = sent.strip()
        if s and any(w in s for w in ("结论", "决定", "建议", "综上", "因此")):
            facts.append({"text": s[:120], "kind": "decision", "source": "assistant", "confidence": 0.6, "ts": now})
    if topic:
        facts.append({"text": f"关注话题：{topic}", "kind": "topic", "source": "system", "confidence": 0.5, "ts": now})
    return facts


def _trim_facts(facts: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """容量上限 + 优先级：立场/结论/偏好优先于普通事实，旧的普通事实优先淘汰。"""
    if len(facts) <= _MAX_FACTS:
        return facts
    ranked = sorted(
        facts,
        key=lambda f: (_KIND_WEIGHT.get(f.get("kind", "fact"), 1), f.get("confidence", 0.0), f.get("ts", 0.0)),
        reverse=True,
    )
    return ranked[:_MAX_FACTS]


def _merge_facts(existing, incoming) -> list[dict[str, Any]]:
    """按文本去重合并：重复项刷新时间戳/置信度，最后做容量裁剪。"""
    merged = list(existing or [])
    index = {f.get("text"): f for f in merged}
    for fact in incoming or []:
        text = fact.get("text")
        if not text:
            continue
        if text in index:
            index[text]["ts"] = max(index[text].get("ts", 0), fact.get("ts", 0))
            index[text]["confidence"] = max(index[text].get("confidence", 0), fact.get("confidence", 0))
        else:
            merged.append(fact)
            index[text] = fact
    return _trim_facts(merged)


def recall(user_id: str, query: str, top_k: int = 4) -> list[dict[str, Any]]:
    """按与 query 的语义相关性召回长期记忆事实（向量不可用时退化为词法匹配）。"""
    q = (query or "").strip()
    if not q:
        return []
    facts = get(user_id).get("facts") or []
    if not facts:
        return []
    scored: list[tuple[float, dict[str, Any]]] = []
    try:
        from backend.rag.embeddings import get_embedder

        embedder = get_embedder()
        qv = embedder.embed_query(q)
        vecs = embedder.embed_texts([f.get("text", "") for f in facts])
        scored = [(_cosine(qv, vec), fact) for vec, fact in zip(vecs, facts)]
    except Exception:  # noqa: BLE001 - 向量不可用则词法兜底
        from backend.rag.embeddings import _tokenize

        qt = set(_tokenize(q))
        for fact in facts:
            ft = set(_tokenize(fact.get("text", "")))
            scored.append((len(qt & ft) / (len(qt) or 1), fact))
    scored.sort(key=lambda item: item[0], reverse=True)
    return [fact for score, fact in scored[:top_k] if score > 0.05]


def get(user_id: str) -> dict[str, Any]:
    with _LOCK:
        data = _load()
        item = data["users"].get(user_id) or _empty(user_id)
        item.setdefault("turns", [])
        item.setdefault("topics", [])
        item.setdefault("total_turns", len(item["turns"]))
        item.setdefault("summary", "")
        item.setdefault("last_topic", "")
        item.setdefault("facts", [])
        item.setdefault("updated_at", "")
        return json.loads(json.dumps(item, ensure_ascii=False))


def record_turn(
    user_id: str,
    nickname: str,
    user_message: str,
    assistant_message: str = "",
    topic: str = "",
    stance: str = "",
) -> dict[str, Any]:
    if not user_id:
        return get("")
    with _LOCK:
        data = _load()
        item = data["users"].get(user_id) or _empty(user_id)
        item["nickname"] = nickname or item.get("nickname", "")
        turn = {
            "id": uuid.uuid4().hex,
            "ts": time.time(),
            "user": (user_message or "").strip()[:500],
            "assistant": (assistant_message or "").strip()[:800],
            "topic": (topic or "").strip()[:120],
            "stance": stance or "",
            "report": {},
        }
        turns = list(item.get("turns") or [])
        turns.append(turn)
        item["turns"] = context_manager.maintain_global_turns(turns, max_turns=_MAX_TURNS)
        item["total_turns"] = int(item.get("total_turns") or 0) + 1
        if turn["topic"]:
            topics = [t for t in (item.get("topics") or []) if t != turn["topic"]]
            topics.append(turn["topic"])
            item["topics"] = topics[-_MAX_TOPICS:]
        new_facts = _extract_facts(user_message, assistant_message, topic, stance)
        if new_facts:
            item["facts"] = _merge_facts(item.get("facts") or [], new_facts)
        _refresh(item)
        data["users"][user_id] = item
        _save(data)
        return json.loads(json.dumps(item, ensure_ascii=False))


def attach_report(user_id: str, topic: str, report: dict[str, Any]) -> None:
    if not user_id or not report:
        return
    with _LOCK:
        data = _load()
        item = data["users"].get(user_id)
        if not item:
            return
        turns = list(item.get("turns") or [])
        for turn in reversed(turns):
            if (turn.get("topic") or "") == (topic or "") or not turn.get("topic"):
                emotion = report.get("emotion") or {}
                turn["assistant"] = (
                    f"看山已生成《{report.get('topic') or topic}》观察报告，"
                    f"情绪温度 {emotion.get('score', 0)}%。"
                )
                turn["report"] = {
                    "topic": report.get("topic") or topic,
                    "emotion_score": emotion.get("score", 0),
                    "emotion_label": emotion.get("label", ""),
                    "spectrum": report.get("spectrum") or {},
                }
                break
        item["turns"] = turns
        _refresh(item)
        data["users"][user_id] = item
        _save(data)


def context_for_prompt(user_id: str, limit: int = 6, query: str = "") -> str:
    item = get(user_id)
    turns = item.get("turns") or []
    recalled = recall(user_id, query, top_k=4) if (query and item.get("facts")) else []
    if not turns and not recalled:
        return ""
    parts = ["以下是该用户的历史对话记忆，仅用于保持上下文、称呼和语气，不能当作知乎事实证据："]
    if item.get("topics"):
        parts.append("关注过的话题：" + "、".join(item["topics"][-5:]))
    if recalled:
        parts.append("与当前问题相关的长期记忆：")
        for fact in recalled:
            parts.append(f"- {fact.get('text', '')}")
    for turn in turns[-limit:]:
        user = (turn.get("user") or "").strip()
        assistant = (turn.get("assistant") or "").strip()
        if user:
            parts.append(f"用户：{user}")
        if assistant:
            parts.append(f"看山：{assistant[:160]}")
    return "\n".join(parts)


def resolve_reference(user_id: str, message: str) -> str:
    text = (message or "").strip()
    if not text:
        return text
    item = get(user_id)
    last_topic = (item.get("last_topic") or "").strip()
    if not last_topic:
        return text
    clean = re.sub(r"\s+", "", text)
    if any(word in clean for word in _REFERENCE_WORDS):
        return last_topic
    return text


def public_view(user_id: str, turn_limit: int = 20) -> dict[str, Any]:
    item = get(user_id)
    turns = list(item.get("turns") or [])[-turn_limit:]
    return {
        "user_id": user_id,
        "nickname": item.get("nickname", ""),
        "count": int(item.get("total_turns") or 0),
        "summary": item.get("summary", ""),
        "topics": item.get("topics") or [],
        "last_topic": item.get("last_topic", ""),
        "facts": item.get("facts") or [],
        "updated_at": item.get("updated_at", ""),
        "turns": turns,
    }


def clear(user_id: str) -> None:
    if not user_id:
        return
    with _LOCK:
        data = _load()
        data["users"].pop(user_id, None)
        _save(data)