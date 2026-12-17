"""进程内 TTL 缓存：检索结果 / 查询改写 / HyDE 复用，减少重复计算与 embedding 成本。"""

from __future__ import annotations

import hashlib
import json
import threading
import time
from typing import Any

_STORE: dict[str, tuple[float, Any]] = {}
_LOCK = threading.Lock()
_STATS = {"hits": 0, "misses": 0, "sets": 0}


def make_key(*parts: Any) -> str:
    raw = json.dumps(parts, ensure_ascii=False, sort_keys=True, default=str)
    return hashlib.md5(raw.encode("utf-8")).hexdigest()


def get(key: str) -> Any:
    with _LOCK:
        item = _STORE.get(key)
        if not item:
            _STATS["misses"] += 1
            return None
        expire_at, value = item
        if expire_at and expire_at < time.time():
            _STORE.pop(key, None)
            _STATS["misses"] += 1
            return None
        _STATS["hits"] += 1
        return value


def set(key: str, value: Any, ttl: int = 300) -> None:
    with _LOCK:
        _STORE[key] = (time.time() + ttl if ttl else 0.0, value)
        _STATS["sets"] += 1


def clear() -> None:
    with _LOCK:
        _STORE.clear()


def stats() -> dict[str, Any]:
    total = _STATS["hits"] + _STATS["misses"]
    return {
        **_STATS,
        "hit_rate": round(_STATS["hits"] / total, 3) if total else 0.0,
        "size": len(_STORE),
    }