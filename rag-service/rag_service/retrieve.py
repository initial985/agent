"""混合检索主链路：

Query Rewriting →（可选）HyDE → 多路召回（dense + BM25）→ RRF 融合 → 元数据过滤
→（可选）Rerank → 来源多样化 →（可选）MMR 去冗余 → 结果缓存。

设计目标：召回更全（改写+HyDE+多路），排序更准（RRF+rerank），结果更精（多样性+MMR）。
"""

from __future__ import annotations

from collections import defaultdict
from typing import Any

from . import cache, llm
from .config import get_settings
from .embeddings import get_embedder
from .rerank import get_reranker
from .store import get_store

_STATS = {"searches": 0, "cache_hits": 0, "empty": 0, "hyde": 0}


def _rrf_add(scores: dict[str, float], ranked: list[tuple[str, float]], rrf_k: int) -> None:
    for rank, (cid, _score) in enumerate(ranked):
        scores[cid] += 1.0 / (rrf_k + rank + 1)


def _rewrite(query: str, num: int) -> list[str]:
    q = (query or "").strip()
    if not q:
        return []
    if not llm.enabled():
        return [q]
    s = get_settings()
    key = cache.make_key("rewrite", q, num)
    cached = cache.get(key)
    if isinstance(cached, list):
        return list(cached)
    try:
        data = llm.chat_json(
            [
                {
                    "role": "system",
                    "content": (
                        f"你是检索查询改写器。把用户问题改写成 {num} 个更适合知识库检索的短查询："
                        "同义改写、拆分子问题、去口语、补关键实体。"
                        '只输出 JSON：{"queries": ["...", "..."]}，不要解释。'
                    ),
                },
                {"role": "user", "content": q},
            ],
            temperature=0,
            max_tokens=256,
        )
        queries = [str(x).strip() for x in data.get("queries", []) if str(x).strip()]
    except Exception:  # noqa: BLE001 - 改写失败退化为原 query
        queries = []
    seen: set[str] = set()
    result: list[str] = []
    for item in [q, *queries]:
        if item and item not in seen:
            seen.add(item)
            result.append(item)
    result = result[: num + 1]
    if queries:
        cache.set(key, list(result), s.cache_ttl)
    return result


def _hyde_passage(query: str) -> str:
    """HyDE：用 LLM 生成「假设答案段落」，其向量可显著拉近查询与文档的语义距离。"""
    s = get_settings()
    if not (s.hyde_enabled and llm.enabled()):
        return ""
    key = cache.make_key("hyde", query)
    cached = cache.get(key)
    if isinstance(cached, str):
        return cached
    try:
        text = llm.chat(
            [
                {
                    "role": "system",
                    "content": "你是检索增强器。请写一段约 120 字、可能包含问题答案要点的假设性文档段落，"
                    "用于向量检索，不要解释、不要标题。",
                },
                {"role": "user", "content": query},
            ],
            temperature=0.3,
            max_tokens=220,
        )
    except Exception:  # noqa: BLE001
        text = ""
    if text:
        cache.set(key, text, s.cache_ttl)
    return text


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
    ordered: list[tuple[dict[str, Any], float]], k: int, max_per_doc: int
) -> list[tuple[dict[str, Any], float]]:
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


def _cos(a: list[float], b: list[float]) -> float:
    if not a or not b:
        return 0.0
    return sum(x * y for x, y in zip(a, b))


def _mmr(
    query_vec: list[float],
    items: list[tuple[dict[str, Any], float, list[float]]],
    k: int,
    lam: float,
) -> list[tuple[dict[str, Any], float, list[float]]]:
    """Maximal Marginal Relevance：兼顾与查询的相关性和结果间的新颖度，降低冗余。"""
    selected: list[tuple[dict[str, Any], float, list[float]]] = []
    remaining = list(items)
    while remaining and len(selected) < k:
        best_index, best_value = -1, -1e18
        for i, (_chunk, _score, vec) in enumerate(remaining):
            relevance = _cos(query_vec, vec)
            redundancy = max((_cos(vec, s[2]) for s in selected), default=0.0)
            value = lam * relevance - (1 - lam) * redundancy
            if value > best_value:
                best_value = value
                best_index = i
        selected.append(remaining.pop(best_index))
    return selected


def _hit(chunk: dict[str, Any], score: float) -> dict[str, Any]:
    text = chunk.get("parent_text") or chunk.get("text", "")
    return {
        "id": chunk.get("id"),
        "doc_id": chunk.get("doc_id"),
        "title": chunk.get("title"),
        "category": chunk.get("category"),
        "tags": chunk.get("tags", []),
        "source": chunk.get("source"),
        "text": text,
        "score": float(score),
    }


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
    if use_cache and settings.cache_ttl > 0:
        cache_key = cache.make_key(
            "search", query, final_k, max_per_doc, filters, store.rev,
            settings.mmr_enabled, settings.hyde_enabled,
        )
        cached = cache.get(cache_key)
        if isinstance(cached, dict):
            _STATS["cache_hits"] += 1
            return cached
    _STATS["searches"] += 1

    queries = _rewrite(query, settings.rewrite_num)
    embedder = get_embedder()
    per_query = max(1, settings.retrieve_per_query)

    fused: dict[str, float] = defaultdict(float)
    for q in queries:
        _rrf_add(fused, store.dense_search(embedder.embed_query(q), per_query), settings.rrf_k)
        _rrf_add(fused, store.bm25_search(q, per_query), settings.rrf_k)

    hyde = _hyde_passage(query)
    if hyde:
        _STATS["hyde"] += 1
        _rrf_add(fused, store.dense_search(embedder.embed_query(hyde), per_query), settings.rrf_k)

    if not fused:
        _STATS["empty"] += 1
        result = {"queries": queries, "hyde": bool(hyde), "hits": [], "citations": []}
        if cache_key:
            cache.set(cache_key, result, settings.cache_ttl)
        return result

    candidate_ids = sorted(fused.keys(), key=lambda cid: fused[cid], reverse=True)
    candidates = [store.get_chunk(cid) for cid in candidate_ids]
    candidates = [c for c in candidates if c and _matches_filters(c, filters)]

    if reranker and candidates:
        try:
            ranked = reranker.rerank(query, [c["text"] for c in candidates], final_k)
            ordered = [(candidates[i], score) for i, score in ranked if 0 <= i < len(candidates)]
            ordered.sort(key=lambda item: item[1], reverse=True)
        except Exception:  # noqa: BLE001 - 重排失败退回融合分
            ordered = [(c, fused.get(c["id"], 0.0)) for c in candidates]
    else:
        ordered = [(c, fused.get(c["id"], 0.0)) for c in candidates]

    pool_size = final_k * 3 if settings.mmr_enabled else final_k
    pool = _select_diverse(ordered, pool_size, max_per_doc)

    if settings.mmr_enabled and len(pool) > final_k:
        query_vec = embedder.embed_query(query)
        vecs = embedder.embed_texts([c["text"] for c, _ in pool])
        items = [(pool[i][0], pool[i][1], vecs[i]) for i in range(len(pool))]
        chosen = _mmr(query_vec, items, final_k, settings.mmr_lambda)
        top = [(chunk, score) for chunk, score, _vec in chosen]
    else:
        top = pool[:final_k]

    hits = [_hit(chunk, score) for chunk, score in top]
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
    result = {"queries": queries, "hyde": bool(hyde), "hits": hits, "citations": citations}
    if cache_key:
        cache.set(cache_key, result, settings.cache_ttl)
    return result


def stats() -> dict[str, Any]:
    return {**_STATS, "cache": cache.stats()}