from __future__ import annotations

import json
import re
import threading
import time
import uuid
from pathlib import Path
from typing import Any

_DATA_PATH = Path(__file__).resolve().parent.parent / "data" / "user_memory.json"
_LOCK = threading.RLock()
_MAX_TURNS = 40
_MAX_TOPICS = 20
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


def get(user_id: str) -> dict[str, Any]:
    with _LOCK:
        data = _load()
        item = data["users"].get(user_id) or _empty(user_id)
        item.setdefault("turns", [])
        item.setdefault("topics", [])
        item.setdefault("total_turns", len(item["turns"]))
        item.setdefault("summary", "")
        item.setdefault("last_topic", "")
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
        item["turns"] = turns[-_MAX_TURNS:]
        item["total_turns"] = int(item.get("total_turns") or 0) + 1
        if turn["topic"]:
            topics = [t for t in (item.get("topics") or []) if t != turn["topic"]]
            topics.append(turn["topic"])
            item["topics"] = topics[-_MAX_TOPICS:]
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


def context_for_prompt(user_id: str, limit: int = 6) -> str:
    item = get(user_id)
    turns = item.get("turns") or []
    if not turns:
        return ""
    parts = ["以下是该用户的历史对话记忆，仅用于保持上下文、称呼和语气，不能当作知乎事实证据："]
    if item.get("topics"):
        parts.append("关注过的话题：" + "、".join(item["topics"][-5:]))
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