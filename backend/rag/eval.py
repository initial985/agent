"""RAG 检索离线评测：Recall@k / HitRate / MRR / nDCG@k / 来源多样性 / 延迟。

按「文档级相关性」评估（同一文档多个 chunk 只计一次），便于在不同切分/召回策略间做 A/B 对比。
"""

from __future__ import annotations

import math
import time
from typing import Any, Callable

SearchFn = Callable[[str, int], list[dict[str, Any]]]


def _doc_ids(hits: list[dict[str, Any]]) -> list[str]:
    seen: list[str] = []
    for hit in hits:
        doc_id = hit.get("doc_id")
        if doc_id and doc_id not in seen:
            seen.append(doc_id)
    return seen


def _dcg(rels: list[int]) -> float:
    return sum(rel / math.log2(i + 2) for i, rel in enumerate(rels))


def evaluate(search_fn: SearchFn, golden: list[dict[str, Any]], top_k: int = 5) -> dict[str, Any]:
    rows: list[dict[str, Any]] = []
    recall_sum = 0.0
    hit_sum = 0
    rr_sum = 0.0
    ndcg_sum = 0.0
    diversity_sum = 0.0
    latency_sum = 0.0

    for item in golden:
        query = item["query"]
        relevant = set(item.get("relevant_doc_ids") or [])
        started = time.perf_counter()
        hits = search_fn(query, top_k)
        latency_sum += (time.perf_counter() - started) * 1000
        docs = _doc_ids(hits)
        top_docs = docs[:top_k]

        recall = len(relevant & set(top_docs)) / len(relevant) if relevant else 0.0
        recall_sum += recall

        first_rank = 0
        for rank, doc_id in enumerate(top_docs, start=1):
            if doc_id in relevant:
                first_rank = rank
                break
        if first_rank:
            hit_sum += 1
            rr_sum += 1.0 / first_rank

        rels = [1 if doc_id in relevant else 0 for doc_id in top_docs]
        ideal = [1] * min(len(relevant), top_k)
        dcg_ideal = _dcg(ideal)
        ndcg_sum += (_dcg(rels) / dcg_ideal) if dcg_ideal > 0 else 0.0

        diversity_sum += len(set(top_docs)) / top_k if top_k else 0.0
        rows.append(
            {
                "query": query,
                "recall": round(recall, 4),
                "first_relevant_rank": first_rank,
                "top_docs": top_docs,
                "relevant": sorted(relevant),
            }
        )

    n = len(golden) or 1
    return {
        "queries": len(golden),
        "top_k": top_k,
        "recall_at_k": round(recall_sum / n, 4),
        "hit_rate": round(hit_sum / n, 4),
        "mrr": round(rr_sum / n, 4),
        "ndcg_at_k": round(ndcg_sum / n, 4),
        "diversity": round(diversity_sum / n, 4),
        "avg_latency_ms": round(latency_sum / n, 2),
        "per_query": rows,
    }


def compare(baseline: dict[str, Any], improved: dict[str, Any]) -> dict[str, Any]:
    keys = ("recall_at_k", "hit_rate", "mrr", "ndcg_at_k", "diversity", "avg_latency_ms")
    return {key: round(improved.get(key, 0) - baseline.get(key, 0), 4) for key in keys}