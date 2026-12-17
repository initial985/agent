from backend.rag import config as rag_config
from backend.rag import store as rag_store_module


def _reset_env(tmp_path, monkeypatch):
    monkeypatch.setenv("RAG_QDRANT_PATH", str(tmp_path / "qdrant"))
    monkeypatch.setenv("RAG_EMBEDDING_PROVIDER", "hash")
    rag_config.get_settings.cache_clear()
    rag_store_module._store = None


def test_ingest_idempotent_and_delete(tmp_path, monkeypatch):
    _reset_env(tmp_path, monkeypatch)
    from backend.rag import get_store, ingest_library, stats

    n1 = ingest_library("backend/data/rag_knowledge.json")
    assert n1 > 0
    assert stats()["chunks"] == n1

    # 重复建库应幂等（同 chunk id upsert 覆盖，不增长）
    ingest_library("backend/data/rag_knowledge.json")
    assert stats()["chunks"] == n1

    docs = get_store().list_docs()
    assert docs
    removed = get_store().delete_doc(docs[0]["id"])
    assert removed > 0
    assert stats()["chunks"] == n1 - removed