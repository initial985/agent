"""TTL 持久会话缓冲：短期记忆（滚动摘要 + 最近轮原文），跨重启可用。

与 debate 用的内存版 session_store 独立；本模块专用于「对话短期记忆」的持久化：
- 落盘 backend/data/sessions_buffer.json（原子写 + 线程锁）；
- 过期（TTL）自动清理；容量上限按最近使用淘汰；
- 追加消息超过阈值时，把最旧轮压缩成「滚动摘要」（复用 context_manager 规则摘要），
  保留最近 K 轮原文 —— 即「摘要 + 最近轮」的短期记忆结构。
"""

from __future__ import annotations

import json
import threading
import time
from pathlib import Path
from typing import Any

from backend import config
from backend.services import context_manager

_DATA_PATH = Path(__file__).resolve().parent.parent / "data" / "sessions_buffer.json"
_LOCK = threading.RLock()


def _load() -> dict[str, Any]:
    if not _DATA_PATH.exists():
        return {"buffers": {}}
    try:
        data = json.loads(_DATA_PATH.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001 - 损坏则重置
        return {"buffers": {}}
    if not isinstance(data, dict):
        return {"buffers": {}}
    data.setdefault("buffers", {})
    return data


def _save(data: dict[str, Any]) -> None:
    _DATA_PATH.parent.mkdir(parents=True, exist_ok=True)
    tmp = _DATA_PATH.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    tmp.replace(_DATA_PATH)


def _purge(data: dict[str, Any]) -> None:
    ttl = config.SESSION_BUFFER_TTL
    if ttl <= 0:
        return
    cutoff = time.time() - ttl
    buffers = data.get("buffers", {})
    for key in [k for k, v in buffers.items() if v.get("updated_at", 0) < cutoff]:
        buffers.pop(key, None)


def _trim(data: dict[str, Any]) -> None:
    max_items = config.SESSION_BUFFER_MAX
    buffers = data.get("buffers", {})
    while len(buffers) > max_items:
        oldest = min(buffers.items(), key=lambda kv: kv[1].get("updated_at", 0))[0]
        buffers.pop(oldest, None)


def _compress(record: dict[str, Any]) -> None:
    messages = record.get("messages") or []
    max_msgs = max(2, config.SESSION_BUFFER_MAX_TURNS * 2)
    if len(messages) <= max_msgs:
        return
    keep = max(2, config.SESSION_BUFFER_KEEP_TURNS * 2)
    old = messages[:-keep]
    turns = context_manager._split_turns([m for m in old if isinstance(m, dict)])
    digest = context_manager._digest_from_turns(turns) if turns else {}
    text = context_manager._render_digest(digest) if digest else ""
    if text:
        record["summary"] = (record.get("summary", "") + "\n" + text).strip()[-3000:]
    record["messages"] = messages[-keep:]


def append(key: str, user_message: str, assistant_message: str, meta: dict[str, Any] | None = None) -> None:
    if not key:
        return
    now = time.time()
    with _LOCK:
        data = _load()
        _purge(data)
        record = data["buffers"].get(key) or {"id": key, "messages": [], "summary": "", "created_at": now}
        if user_message:
            record["messages"].append({"role": "user", "content": str(user_message)[:2000]})
        if assistant_message:
            record["messages"].append({"role": "assistant", "content": str(assistant_message)[:4000]})
        _compress(record)
        record["updated_at"] = now
        if meta and meta.get("user_id"):
            record["user_id"] = meta["user_id"]
        data["buffers"][key] = record
        _trim(data)
        _save(data)


def get(key: str) -> dict[str, Any] | None:
    if not key:
        return None
    with _LOCK:
        data = _load()
        _purge(data)
        record = data["buffers"].get(key)
        return json.loads(json.dumps(record, ensure_ascii=False)) if record else None


def history_for(key: str, max_turns: int | None = None) -> list[dict[str, Any]]:
    record = get(key)
    if not record:
        return []
    turns = max_turns if max_turns is not None else config.SESSION_BUFFER_KEEP_TURNS
    limit = max(1, turns) * 2
    return [
        {"role": message["role"], "content": message["content"]}
        for message in (record.get("messages") or [])[-limit:]
        if isinstance(message, dict) and message.get("role") in ("user", "assistant")
    ]


def summary_for(key: str) -> str:
    record = get(key)
    return (record or {}).get("summary", "")


def delete(key: str) -> None:
    with _LOCK:
        data = _load()
        data["buffers"].pop(key, None)
        _save(data)


def stats() -> dict[str, Any]:
    with _LOCK:
        data = _load()
        _purge(data)
        return {
            "buffers": len(data.get("buffers", {})),
            "ttl": config.SESSION_BUFFER_TTL,
            "max": config.SESSION_BUFFER_MAX,
        }


def clear() -> None:
    with _LOCK:
        _save({"buffers": {}})