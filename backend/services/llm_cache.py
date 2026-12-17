"""轻量结果缓存：LRU + TTL，用于 temperature=0 的重复 LLM 结果与检索结果。

典型用法：意图分类、查询改写、RAG/知乎检索结果。同话题二次请求可近似零成本。
"""

from __future__ import annotations

import hashlib
import json
import threading
import time
from typing import Any

_MAX_ITEMS = 512
_CACHE: dict[str, tuple[float, Any]] = {}
_LOCK = threading.RLock()
_STATS = {"hit": 0, "miss": 0, "set": 0}


def make_key(*parts: Any) -> str:
    raw = json.dumps(parts, ensure_ascii=False, sort_keys=True, default=str)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def get(key: str) -> Any | None:
    now = time.time()
    with _LOCK:
        item = _CACHE.get(key)
        if item is None:
            _STATS["miss"] += 1
            return None
        expire_at, value = item
        if expire_at and expire_at < now:
            _CACHE.pop(key, None)
            _STATS["miss"] += 1
            return None
        _STATS["hit"] += 1
        return value


def set(key: str, value: Any, ttl: int = 600) -> None:  # noqa: A001 - 语义贴近 dict.set
    expire_at = time.time() + ttl if ttl and ttl > 0 else 0.0
    with _LOCK:
        if len(_CACHE) >= _MAX_ITEMS:
            # 简单淘汰：删除最早写入的一批
            for old_key in list(_CACHE.keys())[: _MAX_ITEMS // 4]:
                _CACHE.pop(old_key, None)
        _CACHE[key] = (expire_at, value)
        _STATS["set"] += 1


def stats() -> dict[str, Any]:
    with _LOCK:
        total = _STATS["hit"] + _STATS["miss"]
        return {
            **_STATS,
            "size": len(_CACHE),
            "hit_rate": round(_STATS["hit"] / total, 3) if total else 0.0,
        }


def clear() -> None:
    with _LOCK:
        _CACHE.clear()