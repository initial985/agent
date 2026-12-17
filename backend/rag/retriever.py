"""混合检索：Query Rewriting → 多路召回（dense + BM25）→ RRF 融合 → 去重 →（可选）Rerank
 → 来源多样化（每文档限流）→ 结果缓存。

新增能力：
- 来源多样化：同一文档在 top_k 中最多保留 max_per_doc 个 chunk，避免"一个文档刷屏"；
- 元数据过滤：按 category/source/tags 先筛候选；
- 结果缓存：以 query+参数+索引版本号为键，命中后零成本返回（复用 llm_cache）。
"""

from __future__ import annotations

from collections import defaultdict
from typing import Any

from backend.rag.config import get_settings
from backend.rag.embeddings import get_embedder
from backend.rag.query_rewrite import rewrite
from backend.rag.rerank import get_reranker
from backend.rag.store import get_store
from backend.services import llm_cache

_RRF_K = 60
_STATS = {"searches": 0, "cache_hits": 0, "empty": 0}


def _rrf_add(scores: dict[str, float], ranked: list[tuple[str, float]]) -> None:
    for rank, (cid, _score) in enumerate(ranked):
        scores[cid] += 1.0 / (_RRF_K + rank + 1)


def _matches_filters(chunk: dict[str, Any], filters: dict[str, Any] | None) -> bool:
    if not filters:
        return True
    if "category" in filters and chunk.get("category") != filters["category"]:
        return False
    if "source" in filters and chunk.get("source") != filters["source"]:
        return False
    if "tags" in filters:
        want = set(filters["tags"] or [])
        have = set(chunk.get("tags") or [])
        if not (want & have):
            return False
    return True


def _select_diverse(
    ordered: list[tuple[dict[str, Any], float]],
    k: int,
    max_per_doc: int,
) -> list[tuple[dict[str, Any], float]]:
    """按分数从高到低选取，同一 doc_id 最多 max_per_doc 个；不足再从溢出项按分数补齐。"""
    if not max_per_doc or max_per_doc <= 0:
        return ordered[:k]
    selected: list[tuple[dict[str, Any], float]] = []
    deferred: list[tuple[dict[str, Any], float]] = []
    counts: dict[str, int] = defaultdict(int)
    for chunk, score in ordered:
        doc_id = str(chunk.get("doc_id") or chunk.get("id"))
        if counts[doc_id] < max_per_doc:
            selected.append((chunk, score))
            counts[doc_id] += 1
            if len(selected) >= k:
                break
        else:
            deferred.append((chunk, score))
    if len(selected) < k:
        for item in deferred:
            selected.append(item)
            if len(selected) >= k:
                break
    return selected


def hybrid_search(
    query: str,
    top_k: int | None = None,
    *,
    max_per_doc: int | None = None,
    filters: dict[str, Any] | None = None,
    use_cache: bool = True,
) -> dict:
    settings = get_settings()
    final_k = max(1, top_k or settings.final_top_k)
    max_per_doc = settings.max_per_doc if max_per_doc is None else max_per_doc
    store = get_store()

    reranker = get_reranker()
    cache_key = None
    if use_cache and settings.retrieval_cache_ttl > 0:
        cache_key = llm_cache.make_key(
            "rag_search", query, final_k, max_per_doc, filters,
            getattr(store, "rev", 0), id(store), bool(reranker),
        )
        cached = llm_cache.get(cache_key)
        if isinstance(cached, dict):
            _STATS["cache_hits"] += 1
            return cached
    _STATS["searches"] += 1

    queries = rewrite(query, settings.rewrite_num)
    embedder = get_embedder()
    per_query = max(1, settings.retrieve_per_query)

    fused: dict[str, float] = defaultdict(float)
    for q in queries:
        _rrf_add(fused, store.dense_search(embedder.embed_query(q), per_query))
        _rrf_add(fused, store.bm25_search(q, per_query))

    if not fused:
        _STATS["empty"] += 1
        result = {"queries": queries, "hits": [], "citations": []}
        if cache_key:
            llm_cache.set(cache_key, result, settings.retrieval_cache_ttl)
        return result

    candidate_ids = sorted(fused.keys(), key=lambda cid: fused[cid], reverse=True)
    candidates = [store.get_chunk(cid) for cid in candidate_ids]
    candidates = [c for c in candidates if c and _matches_filters(c, filters)]


    if reranker and candidates:
        try:
            ranked = reranker.rerank(query, [c["text"] for c in candidates], final_k)
            ordered = [(candidates[i], score) for i, score in ranked if 0 <= i < len(candidates)]
            ordered.sort(key=lambda item: item[1], reverse=True)
        except Exception:  # noqa: BLE001 - 重排失败则退回融合分
            ordered = [(c, fused.get(c["id"], 0.0)) for c in candidates]
    else:
        ordered = [(c, fused.get(c["id"], 0.0)) for c in candidates]

    top = _select_diverse(ordered, final_k, max_per_doc)
    hits = [{**chunk, "score": float(score)} for chunk, score in top]
    citations = [
        {
            "n": index + 1,
            "doc_id": hit.get("doc_id"),
            "title": hit.get("title"),
            "source": hit.get("source"),
            "snippet": hit.get("text", "")[:180],
        }
        for index, hit in enumerate(hits)
    ]
    result = {"queries": queries, "hits": hits, "citations": citations}
    if cache_key:
        llm_cache.set(cache_key, result, settings.retrieval_cache_ttl)
    return result


def stats() -> dict[str, Any]:
    total = _STATS["searches"]
    hit_rate = _STATS["cache_hits"] / (total + _STATS["cache_hits"]) if (total + _STATS["cache_hits"]) else 0.0
    return {**_STATS, "cache_hit_rate": round(hit_rate, 3)}