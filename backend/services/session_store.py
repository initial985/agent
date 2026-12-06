from __future__ import annotations

import threading
import time
import uuid
from typing import Any

_LOCK = threading.RLock()
_SESSIONS: dict[str, dict[str, Any]] = {}
_MAX_SESSIONS = 100
_MAX_MESSAGES = 60


def create(user_id: str, nickname: str, topic: str, stance: str = "neutral") -> dict[str, Any]:
    session_id = uuid.uuid4().hex
    now = time.time()
    session = {
        "id": session_id,
        "user_id": user_id,
        "nickname": nickname,
        "topic": topic,
        "stance": stance,
        "state": {},
        "evidence": [],
        "report": None,
        "messages": [],
        "created_at": now,
        "updated_at": now,
    }
    with _LOCK:
        _SESSIONS[session_id] = session
        while len(_SESSIONS) > _MAX_SESSIONS:
            _SESSIONS.pop(next(iter(_SESSIONS)))
    return session


def get(session_id: str) -> dict[str, Any] | None:
    if not session_id:
        return None
    with _LOCK:
        session = _SESSIONS.get(session_id)
        return session


def update(session_id: str, **fields: Any) -> dict[str, Any] | None:
    with _LOCK:
        session = _SESSIONS.get(session_id)
        if not session:
            return None
        session.update(fields)
        session["updated_at"] = time.time()
        return session


def append_message(session_id: str, role: str, content: str, meta: dict[str, Any] | None = None) -> None:
    with _LOCK:
        session = _SESSIONS.get(session_id)
        if not session:
            return
        messages = list(session.get("messages") or [])
        messages.append(
            {
                "role": role,
                "content": (content or "")[:4000],
                "ts": time.time(),
                "meta": meta or {},
            }
        )
        session["messages"] = messages[-_MAX_MESSAGES:]
        session["updated_at"] = time.time()


def recent_messages(session_id: str, limit: int = 8) -> list[dict[str, Any]]:
    session = get(session_id)
    if not session:
        return []
    return list(session.get("messages") or [])[-limit:]


def conversation_context(session_id: str, limit: int = 8) -> str:
    messages = recent_messages(session_id, limit)
    if not messages:
        return ""
    lines = []
    for message in messages:
        role = "用户" if message.get("role") == "user" else "看山"
        lines.append(f"{role}：{message.get('content', '')[:600]}")
    return "\n".join(lines)


def public_view(session: dict[str, Any] | None) -> dict[str, Any]:
    if not session:
        return {"exists": False}
    report = session.get("report") or {}
    return {
        "exists": True,
        "session_id": session.get("id"),
        "user_id": session.get("user_id"),
        "nickname": session.get("nickname"),
        "topic": session.get("topic"),
        "stance": session.get("stance"),
        "messages": session.get("messages") or [],
        "report_topic": report.get("topic"),
        "report_ready": bool(report),
        "evidence_count": len(session.get("evidence") or []),
        "created_at": session.get("created_at"),
        "updated_at": session.get("updated_at"),
    }