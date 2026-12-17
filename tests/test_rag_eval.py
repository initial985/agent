"""RAG 评测库单测：指标计算、来源多样化选取、golden 相关性合法性。"""
import json
from pathlib import Path

from backend.rag.eval import compare, evaluate
from backend.rag.retriever import _select_diverse

ROOT = Path(__file__).resolve().parent.parent


def _search(mapping):
    return lambda q, k: mapping[q]


def test_metrics_recall_hit_mrr_ndcg():
    golden = [
        {"query": "q1", "relevant_doc_ids": ["d1"]},
        {"query": "q2", "relevant_doc_ids": ["d2"]},
    ]
    mapping = {
        "q1": [{"doc_id": "d1"}, {"doc_id": "x"}],
        "q2": [{"doc_id": "x"}, {"doc_id": "d2"}],
    }
    res = evaluate(_search(mapping), golden, top_k=2)
    assert res["recall_at_k"] == 1.0
    assert res["hit_rate"] == 1.0
    assert res["mrr"] == 0.75  # q1 rank1 -> 1.0, q2 rank2 -> 0.5
    # q2 相关文档在 rank2，nDCG 略低于 1；q1 为 1，平均约 0.8155
    assert abs(res["ndcg_at_k"] - 0.8155) < 1e-3


def test_metrics_handles_miss():
    golden = [{"query": "q", "relevant_doc_ids": ["d9"]}]
    res = evaluate(_search({"q": [{"doc_id": "a"}]}), golden, top_k=3)
    assert res["recall_at_k"] == 0.0
    assert res["hit_rate"] == 0.0
    assert res["mrr"] == 0.0


def test_compare_delta():
    base = {"recall_at_k": 0.5, "diversity": 0.4}
    impr = {"recall_at_k": 0.6, "diversity": 0.7}
    delta = compare(base, impr)
    assert delta["recall_at_k"] == 0.1
    assert delta["diversity"] == 0.3


def test_select_diverse_caps_per_doc():
    ordered = [
        ({"doc_id": "a"}, 0.9),
        ({"doc_id": "a"}, 0.8),
        ({"doc_id": "a"}, 0.7),
        ({"doc_id": "b"}, 0.6),
    ]
    picked = _select_diverse(ordered, k=3, max_per_doc=1)
    docs = [c["doc_id"] for c, _ in picked]
    assert docs[:2] == ["a", "b"]  # 先保证多样性
    assert len(picked) == 3


def test_select_diverse_disabled_keeps_order():
    ordered = [({"doc_id": "a"}, 0.9), ({"doc_id": "a"}, 0.8)]
    picked = _select_diverse(ordered, k=5, max_per_doc=0)
    assert [c["doc_id"] for c, _ in picked] == ["a", "a"]


def test_golden_references_exist_in_library():
    library = json.loads((ROOT / "backend" / "data" / "rag_knowledge.json").read_text(encoding="utf-8"))
    valid_ids = {doc["id"] for doc in library}
    golden = json.loads((ROOT / "backend" / "data" / "rag_golden.json").read_text(encoding="utf-8"))
    assert len(golden) >= 15
    for item in golden:
        assert item["query"].strip()
        assert item["relevant_doc_ids"]
        assert set(item["relevant_doc_ids"]).issubset(valid_ids)