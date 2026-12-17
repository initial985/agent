from __future__ import annotations

from rag_service.eval import evaluate
from rag_service.retrieve import _mmr, _rrf_add


def test_rrf_add_orders_by_rank():
    fused = {"a": 0.0, "b": 0.0}
    _rrf_add(fused, [("a", 1.0), ("b", 0.5)], rrf_k=60)
    assert fused["a"] > fused["b"] > 0


def test_mmr_prefers_diverse_results():
    # 查询向量与 a 最相关，但 b、c 高度相似（冗余）；MMR 应避免同时选 b、c
    query = [1.0, 0.0, 0.0]
    items = [
        ({"id": "a"}, 0.9, [1.0, 0.0, 0.0]),
        ({"id": "b"}, 0.8, [0.99, 0.01, 0.0]),
        ({"id": "c"}, 0.7, [0.98, 0.02, 0.0]),
        ({"id": "d"}, 0.6, [0.0, 1.0, 0.0]),
    ]
    chosen = _mmr(query, items, k=2, lam=0.3)
    ids = [c[0]["id"] for c in chosen]
    assert "a" in ids
    # 第二个应偏向 d（新颖），而非与 b/c 冗余
    assert ids[1] == "d"


def test_evaluate_metrics():
    def fake_search(query: str, k: int):
        return [{"doc_id": "d1"}, {"doc_id": "d2"}, {"doc_id": "d3"}]

    golden = [
        {"query": "q1", "relevant_doc_ids": ["d1"]},
        {"query": "q2", "relevant_doc_ids": ["d2", "d9"]},
    ]
    report = evaluate(fake_search, golden, top_k=3)
    assert report["queries"] == 2
    assert report["hit_rate"] == 1.0
    assert 0.0 < report["recall_at_k"] <= 1.0
    assert report["mrr"] > 0