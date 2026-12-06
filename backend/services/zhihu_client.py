"""知乎数据接入层。

检索策略：
- 真实模式：优先全网搜索 global_search（含站外观点），失败回退站内 zhihu_search；
- 真实互动字段：VoteUpCount / CommentCount / 精选评论；
- 只保留高赞：按赞同数降序，供前端展示高赞证据与评论；
- 查询改写：长标题拆成多个短查询，多路召回后按相关性+点赞排序；
- 热榜兜底：热搜话题检索为空时用热榜摘要当证据，避免误报“没讨论”；
- 未配置/异常：降级 mock。
"""

from __future__ import annotations

import json
import logging
import re
import time
from pathlib import Path
from typing import Any

import requests

from backend import config

logger = logging.getLogger("kanshan")

_last_error = ""

_DATA_PATH = Path(__file__).resolve().parent.parent / "data" / "mock_data.json"


def get_last_error() -> str:
    return _last_error

_cache: dict[str, Any] | None = None

CON_KEYWORDS = ["反对", "不该", "弊端", "风险", "代价", "不值得", "警惕", "质疑", "收割", "智商税", "焦虑"]
PRO_KEYWORDS = ["支持", "应该", "值得", "好处", "价值", "意义", "必要", "推荐", "坚持", "自由"]

STOP_WORDS = [
    "如何评价", "怎么评价", "如何看待", "怎么看", "怎么", "是什么", "为什么",
    "该不该", "要不要", "是不是", "有没有", "请问", "我想", "吗", "？", "?",
    "。", "，", "！", "!",
]


def _load_data() -> dict[str, Any]:
    global _cache
    if _cache is None:
        with _DATA_PATH.open("r", encoding="utf-8") as f:
            _cache = json.load(f)
    return _cache


def _norm(text: str) -> str:
    return re.sub(r"\s+", "", text or "").lower()


def _strip_tags(text: str) -> str:
    return re.sub(r"<[^>]+>", "", text or "").strip()


def _infer_stance(text: str) -> str:
    t = text or ""
    con = sum(t.count(w) for w in CON_KEYWORDS)
    pro = sum(t.count(w) for w in PRO_KEYWORDS)
    if con > pro:
        return "con"
    if pro > con:
        return "pro"
    return "neutral"


# --------------------------------------------------------------------------
# 查询改写 / 多路召回
# --------------------------------------------------------------------------
def rule_queries(question: str, max_q: int = 3) -> list[str]:
    raw = (question or "").strip()
    core = raw
    for w in STOP_WORDS:
        core = core.replace(w, " ")
    core = re.sub(r"\s+", " ", core).strip()

    parts: list[str] = []
    if core and core != raw:
        parts.append(core)
    if core:
        parts.append(core + " 讨论")
    parts.append(raw)

    seen: set[str] = set()
    out: list[str] = []
    for p in parts:
        p = p.strip()
        if p and p not in seen:
            seen.add(p)
            out.append(p)
    return out[:max_q]


def _rank(items: list[dict[str, Any]], queries: list[str]) -> list[dict[str, Any]]:
    tokens: set[str] = set()
    for q in queries:
        for t in re.split(r"[^\w\u4e00-\u9fa5]+", q.lower()):
            if len(t) >= 2:
                tokens.add(t)

    def key(e: dict[str, Any]) -> tuple[int, int]:
        text = (e.get("title", "") + " " + e.get("excerpt", "")).lower()
        relevance = sum(1 for t in tokens if t in text)
        return (relevance, int(e.get("votes", 0) or 0))

    return sorted(items, key=key, reverse=True)


def search_multi(queries: list[str], top_k: int = 8) -> list[dict[str, Any]]:
    seen: set[str] = set()
    items: list[dict[str, Any]] = []
    for q in queries:
        for e in search(q, top_k=top_k):
            rid = e.get("id")
            if rid not in seen:
                seen.add(rid)
                items.append(e)
    return _rank(items, queries)[:top_k]


def hot_fallback(topic: str, summary: str) -> list[dict[str, Any]]:
    summary = (summary or "").strip()
    if not summary:
        return []
    return [
        {
            "id": f"hot-{abs(hash(topic))}",
            "title": topic,
            "author": "知乎热榜",
            "votes": 0,
            "comments": 0,
            "top_comments": [],
            "stance": "neutral",
            "excerpt": summary[:600],
            "url": "",
            "source": "hot",
        }
    ]


# --------------------------------------------------------------------------
# mock 数据（降级用）
# --------------------------------------------------------------------------
def _match(topic: str) -> dict[str, Any] | None:
    query = _norm(topic)
    if not query:
        return None
    topics = _load_data().get("topics", [])
    for item in topics:
        if _norm(item["topic"]) in query or query in _norm(item["topic"]):
            return item
    for item in topics:
        for kw in item.get("keywords", []):
            if _norm(kw) and _norm(kw) in query:
                return item
    return None


def match(topic: str) -> str | None:
    item = _match(topic)
    return item["topic"] if item else None


def _mock_search(topic: str, top_k: int = 8) -> list[dict[str, Any]]:
    item = _match(topic)
    if not item:
        return []
    results = item.get("results", [])[:top_k]
    for r in results:
        r.setdefault("url", f"https://www.zhihu.com/question/{r['id']}")
        r.setdefault("comments", 0)
        r.setdefault("top_comments", [])
        r.setdefault("source", "mock")
    return results


# --------------------------------------------------------------------------
# 知乎开放平台真实接口
# --------------------------------------------------------------------------
def _headers() -> dict[str, str]:
    return {
        "Authorization": f"Bearer {config.ZHIHU_ACCESS_SECRET}",
        "X-Request-Timestamp": str(int(time.time())),
        "Content-Type": "application/json",
    }


def _map_item(item: dict[str, Any]) -> dict[str, Any]:
    title = item.get("Title") or ""
    text = _strip_tags(item.get("ContentText") or item.get("Headline") or "")
    excerpt = text or title
    comments = [
        _strip_tags(c.get("Content") or "")
        for c in (item.get("CommentInfoList") or [])
        if (c.get("Content") or "").strip()
    ]
    return {
        "id": str(item.get("ContentID") or ""),
        "title": title,
        "author": item.get("AuthorName") or "知乎用户",
        "votes": int(item.get("VoteUpCount") or 0),
        "comments": int(item.get("CommentCount") or 0),
        "top_comments": comments[:2],
        "stance": _infer_stance(title + " " + excerpt),
        "excerpt": excerpt[:600],
        "url": item.get("Url") or "",
        "source": "search",
    }


def _query(url: str, topic: str, count: int) -> list[dict[str, Any]]:
    resp = requests.get(
        url,
        params={"Query": topic, "Count": max(1, count)},
        headers=_headers(),
        timeout=15,
    )
    resp.raise_for_status()
    data = resp.json()
    if data.get("Code") != 0:
        raise RuntimeError(f"{url} 错误 {data.get('Code')}: {data.get('Message')}")
    items = (data.get("Data") or {}).get("Items") or []
    mapped = [_map_item(it) for it in items]
    return sorted(mapped, key=lambda x: x.get("votes", 0), reverse=True)


def _zhihu_search(topic: str, count: int = 10) -> list[dict[str, Any]]:
    return _query(
        f"{config.ZHIHU_BASE_URL}/api/v1/content/zhihu_search",
        topic,
        min(count, 10),
    )


def _real_search(topic: str, count: int = 10) -> list[dict[str, Any]]:
    # 按需求只用知乎站内搜索
    return _zhihu_search(topic, min(count, 10))


def search(topic: str, top_k: int = 8) -> list[dict[str, Any]]:
    """单查询检索。真实接口优先（站内），异常/未配置降级 mock。"""
    global _last_error
    if config.zhihu_enabled():
        try:
            items = _real_search(topic, count=10)
            _last_error = ""
            # 只保留高赞：按赞同数降序取前 top_k
            return sorted(items, key=lambda x: x.get("votes", 0), reverse=True)[:top_k]
        except Exception as exc:  # noqa: BLE001
            _last_error = f"{type(exc).__name__}: {exc}"
            logger.warning("知乎真实搜索失败，降级 mock：%s", exc)
    return _mock_search(topic, top_k)


def hot_list(limit: int = 10) -> list[dict[str, Any]]:
    if not config.zhihu_enabled():
        return []
    try:
        resp = requests.get(
            f"{config.ZHIHU_BASE_URL}/api/v1/content/hot_list",
            params={"Limit": max(1, min(limit, 30))},
            headers=_headers(),
            timeout=15,
        )
        resp.raise_for_status()
        data = resp.json()
        if data.get("Code") != 0:
            raise RuntimeError(f"hot_list 错误 {data.get('Code')}: {data.get('Message')}")
        items = (data.get("Data") or {}).get("Items") or []
        return [
            {"title": it.get("Title", ""), "url": it.get("Url", ""), "summary": it.get("Summary", "")}
            for it in items
        ]
    except Exception as exc:  # noqa: BLE001
        logger.warning("知乎热榜获取失败：%s", exc)
        return []