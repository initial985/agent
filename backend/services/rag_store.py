from __future__ import annotations

import json
import math
import re
import threading
from pathlib import Path
from typing import Any

_DATA_PATH = Path(__file__).resolve().parent.parent / "data" / "rag_knowledge.json"
_LOCK = threading.RLock()
_CACHE: dict[str, Any] | None = None


def _tokenize(text: str) -> list[str]:
    text = (text or "").lower()
    tokens: list[str] = []
    tokens.extend(re.findall(r"[a-z0-9_]{2,}", text))
    chinese = re.findall(r"[\u4e00-\u9fff]", text)
    tokens.extend(chinese)
    for i in range(len(chinese) - 1):
        tokens.append(chinese[i] + chinese[i + 1])
    for i in range(len(chinese) - 2):
        tokens.append(chinese[i] + chinese[i + 1] + chinese[i + 2])
    return tokens


def _load_docs() -> list[dict[str, Any]]:
    with _DATA_PATH.open("r", encoding="utf-8") as f:
        data = json.load(f)
    return data if isinstance(data, list) else []


def _build_index() -> dict[str, Any]:
    docs = _load_docs()
    indexed: list[dict[str, Any]] = []
    doc_freq: dict[str, int] = {}
    for doc in docs:
        text = " ".join(
            [
                str(doc.get("title", "")),
                str(doc.get("title", "")),
                str(doc.get("category", "")),
                " ".join(doc.get("tags") or []),
                str(doc.get("content", "")),
            ]
        )
        tokens = _tokenize(text)
        tf: dict[str, int] = {}
        for token in tokens:
            tf[token] = tf.get(token, 0) + 1
        indexed.append({"doc": doc, "tf": tf, "length": max(1, len(tokens))})
        for token in set(tf):
            doc_freq[token] = doc_freq.get(token, 0) + 1
    avg_len = sum(item["length"] for item in indexed) / max(1, len(indexed))
    return {"docs": indexed, "df": doc_freq, "avg_len": avg_len, "total": len(indexed)}


def _index() -> dict[str, Any]:
    global _CACHE
    with _LOCK:
        if _CACHE is None:
            _CACHE = _build_index()
        return _CACHE


def reload() -> dict[str, Any]:
    global _CACHE
    with _LOCK:
        _CACHE = _build_index()
        return stats()


def stats() -> dict[str, Any]:
    idx = _index()
    categories: dict[str, int] = {}
    for item in idx["docs"]:
        category = item["doc"].get("category", "未分类")
        categories[category] = categories.get(category, 0) + 1
    return {
        "documents": idx["total"],
        "categories": categories,
        "engine": "bm25",
        "chunk_strategy": "document",
    }


def list_docs() -> list[dict[str, Any]]:
    idx = _index()
    return [
        {
            "id": item["doc"].get("id"),
            "title": item["doc"].get("title"),
            "category": item["doc"].get("category"),
            "tags": item["doc"].get("tags") or [],
        }
        for item in idx["docs"]
    ]


def get_doc(doc_id: str) -> dict[str, Any] | None:
    idx = _index()
    for item in idx["docs"]:
        doc = item["doc"]
        if doc.get("id") == doc_id:
            return doc
    return None


def search(query: str, top_k: int = 3) -> list[dict[str, Any]]:
    q = (query or "").strip()
    if not q:
        return []
    idx = _index()
    q_tokens = _tokenize(q)
    if not q_tokens:
        return []
    total = max(1, idx["total"])
    avg_len = max(1.0, idx["avg_len"])
    k1 = 1.5
    b = 0.75
    scored: list[dict[str, Any]] = []
    for item in idx["docs"]:
        score = 0.0
        tf = item["tf"]
        length = item["length"]
        matched: list[str] = []
        for token in set(q_tokens):
            freq = tf.get(token, 0)
            if not freq:
                continue
            df = idx["df"].get(token, 0)
            idf = math.log(1 + (total - df + 0.5) / (df + 0.5))
            denom = freq + k1 * (1 - b + b * length / avg_len)
            score += idf * (freq * (k1 + 1)) / denom
            matched.append(token)
        if score > 0:
            doc = item["doc"]
            scored.append(
                {
                    "id": doc.get("id"),
                    "title": doc.get("title"),
                    "category": doc.get("category"),
                    "tags": doc.get("tags") or [],
                    "content": doc.get("content", ""),
                    "score": round(score, 4),
                    "matched_terms": matched[:8],
                }
            )
    scored.sort(key=lambda x: x["score"], reverse=True)
    return scored[: max(1, min(top_k, 10))]


def context(query: str, top_k: int = 3) -> tuple[str, list[dict[str, Any]]]:
    hits = search(query, top_k=top_k)
    if not hits:
        return "", []
    lines = ["以下是内部调解知识库检索结果，仅作为分析框架，不可当作知乎事实证据："]
    for hit in hits:
        lines.append(f"[{hit['id']}] {hit['title']}（{hit['category']}）：{hit['content']}")
    citations = [
        {
            "id": hit["id"],
            "title": hit["title"],
            "category": hit["category"],
            "score": hit["score"],
        }
        for hit in hits
    ]
    return "\n".join(lines), citations