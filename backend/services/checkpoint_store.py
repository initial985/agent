"""持久化执行检查点：保存 agent state 快照，支持进程重启续跑、回放与审计。

- 可插拔后端：`CHECKPOINT_BACKEND=file|redis|auto`（auto：有 Redis 用 Redis，否则本地文件）；
- 本地文件后端落盘 backend/data/checkpoints.json（原子写 + 线程锁）；
- TTL 过期 + 容量上限；Redis 后端用带 TTL 的 key（多实例可用）。
"""

from __future__ import annotations

import json
import threading
import time
from pathlib import Path
from typing import Any

from backend import config

_DATA_PATH = Path(__file__).resolve().parent.parent / "data" / "checkpoints.json"
_LOCK = threading.RLock()

_FIELDS = (
    "session_id", "user_id", "nickname", "message", "intent", "step", "max_steps",
    "messages", "pending", "approved_calls", "final",
)

_redis_client = None
_redis_tried = False


def _redis():
    """按配置尝试获取 Redis 客户端；不可用返回 None（回退文件后端）。"""
    global _redis_client, _redis_tried
    if (config.CHECKPOINT_BACKEND or "file").lower() not in ("redis", "auto"):
        return None
    if _redis_tried:
        return _redis_client
    _redis_tried = True
    if not config.CHECKPOINT_REDIS_URL:
        return None
    try:
        import redis  # type: ignore

        _redis_client = redis.Redis.from_url(config.CHECKPOINT_REDIS_URL, decode_responses=True)
        _redis_client.ping()
    except Exception:  # noqa: BLE001 - 无 redis 客户端/连接失败则回退文件
        _redis_client = None
    return _redis_client


def _load() -> dict[str, Any]:
    if not _DATA_PATH.exists():
        return {"checkpoints": {}}
    try:
        data = json.loads(_DATA_PATH.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001 - 损坏则重置
        return {"checkpoints": {}}
    if not isinstance(data, dict):
        return {"checkpoints": {}}
    data.setdefault("checkpoints", {})
    return data


def _save(data: dict[str, Any]) -> None:
    _DATA_PATH.parent.mkdir(parents=True, exist_ok=True)
    tmp = _DATA_PATH.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, default=str), encoding="utf-8")
    tmp.replace(_DATA_PATH)


def _purge(data: dict[str, Any]) -> None:
    ttl = config.CHECKPOINT_TTL
    if ttl <= 0:
        return
    cutoff = time.time() - ttl
    items = data.get("checkpoints", {})
    for key in [k for k, v in items.items() if v.get("updated_at", 0) < cutoff]:
        items.pop(key, None)


def _trim(data: dict[str, Any]) -> None:
    max_items = config.CHECKPOINT_MAX
    items = data.get("checkpoints", {})
    while len(items) > max_items:
        oldest = min(items.items(), key=lambda kv: kv[1].get("updated_at", 0))[0]
        items.pop(oldest, None)


def save(state: dict[str, Any]) -> None:
    session_id = (state or {}).get("session_id")
    if not session_id:
        return
    record = {field: state.get(field) for field in _FIELDS}
    record["updated_at"] = time.time()
    client = _redis()
    if client is not None:
        try:
            client.setex(
                config.CHECKPOINT_REDIS_PREFIX + session_id,
                config.CHECKPOINT_TTL,
                json.dumps(record, ensure_ascii=False, default=str),
            )
            return
        except Exception:  # noqa: BLE001 - Redis 失败回退文件
            pass
    with _LOCK:
        data = _load()
        _purge(data)
        data["checkpoints"][session_id] = record
        _trim(data)
        _save(data)


def load(session_id: str) -> dict[str, Any] | None:
    if not session_id:
        return None
    client = _redis()
    if client is not None:
        try:
            raw = client.get(config.CHECKPOINT_REDIS_PREFIX + session_id)
            return json.loads(raw) if raw else None
        except Exception:  # noqa: BLE001
            pass
    with _LOCK:
        data = _load()
        _purge(data)
        record = data["checkpoints"].get(session_id)
        return json.loads(json.dumps(record, ensure_ascii=False)) if record else None


def delete(session_id: str) -> None:
    client = _redis()
    if client is not None:
        try:
            client.delete(config.CHECKPOINT_REDIS_PREFIX + session_id)
            return
        except Exception:  # noqa: BLE001
            pass
    with _LOCK:
        data = _load()
        data["checkpoints"].pop(session_id, None)
        _save(data)


def list_sessions() -> list[dict[str, Any]]:
    client = _redis()
    if client is not None:
        try:
            prefix = config.CHECKPOINT_REDIS_PREFIX
            out = []
            for key in client.scan_iter(prefix + "*"):
                raw = client.get(key)
                if not raw:
                    continue
                rec = json.loads(raw)
                out.append(
                    {"session_id": key[len(prefix):], "step": rec.get("step"),
                     "final": bool(rec.get("final")), "updated_at": rec.get("updated_at")}
                )
            return out
        except Exception:  # noqa: BLE001
            pass
    with _LOCK:
        data = _load()
        _purge(data)
        return [
            {"session_id": k, "step": v.get("step"), "final": bool(v.get("final")), "updated_at": v.get("updated_at")}
            for k, v in data.get("checkpoints", {}).items()
        ]


def stats() -> dict[str, Any]:
    if _redis() is not None:
        return {"backend": "redis", "ttl": config.CHECKPOINT_TTL, "max": config.CHECKPOINT_MAX}
    with _LOCK:
        data = _load()
        _purge(data)
        return {
            "backend": "file",
            "checkpoints": len(data.get("checkpoints", {})),
            "ttl": config.CHECKPOINT_TTL,
            "max": config.CHECKPOINT_MAX,
        }


def clear() -> None:
    client = _redis()
    if client is not None:
        try:
            for key in client.scan_iter(config.CHECKPOINT_REDIS_PREFIX + "*"):
                client.delete(key)
            return
        except Exception:  # noqa: BLE001
            pass
    with _LOCK:
        _save({"checkpoints": {}})