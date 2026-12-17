from backend.rag import retriever


class FakeStore:
    def __init__(self):
        self.chunks = {
            "c1": {"id": "c1", "doc_id": "d1", "title": "A", "text": "alpha"},
            "c2": {"id": "c2", "doc_id": "d2", "title": "B", "text": "beta"},
        }

    def dense_search(self, vector, limit):
        return [("c1", 0.9), ("c2", 0.5)]

    def bm25_search(self, query, limit):
        return [("c2", 2.0)]

    def get_chunk(self, cid):
        return self.chunks.get(cid)


class FakeEmbedder:
    def embed_query(self, text):
        return [0.1, 0.2]


def _patch_base(monkeypatch, store):
    monkeypatch.setattr(retriever, "get_store", lambda: store)
    monkeypatch.setattr(retriever, "get_embedder", lambda: FakeEmbedder())
    monkeypatch.setattr(retriever, "rewrite", lambda q, n: [q])


def test_hybrid_rrf_and_citations(monkeypatch):
    _patch_base(monkeypatch, FakeStore())
    monkeypatch.setattr(retriever, "get_reranker", lambda: None)
    res = retriever.hybrid_search("alpha", top_k=2)
    assert len(res["hits"]) == 2
    assert len(res["citations"]) == len(res["hits"])
    assert res["citations"][0]["n"] == 1
    # c2 同时被 dense 与 bm25 命中，RRF 融合分应更高
    assert res["hits"][0]["id"] == "c2"


def test_rerank_reorders(monkeypatch):
    _patch_base(monkeypatch, FakeStore())

    class FakeReranker:
        def rerank(self, query, documents, top_n):
            # 把候选索引 1 排到最前
            return [(1, 0.99), (0, 0.10)]

    monkeypatch.setattr(retriever, "get_reranker", lambda: FakeReranker())
    res = retriever.hybrid_search("alpha", top_k=2)
    assert res["hits"][0]["score"] == 0.99