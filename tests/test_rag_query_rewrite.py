from backend.rag import query_rewrite
from backend.services import llm


def test_rewrite_fallback_keeps_query(monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("no llm")

    monkeypatch.setattr(llm, "chat_json", boom)
    assert query_rewrite.rewrite("如何降温", 3) == ["如何降温"]


def test_rewrite_dedup_and_order(monkeypatch):
    monkeypatch.setattr(
        llm, "chat_json", lambda *a, **k: {"queries": ["a", "b", "如何降温", "a"]}
    )
    out = query_rewrite.rewrite("如何降温", 3)
    assert out[0] == "如何降温"
    assert "a" in out and "b" in out
    assert len(out) == len(set(out))


def test_rewrite_empty():
    assert query_rewrite.rewrite("") == []