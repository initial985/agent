"""接口级端到端：通过 TestClient 走真实 HTTP 路由验证 RAG 能力。"""

import pytest


def test_rag_http_endpoints(tmp_path, monkeypatch):
    monkeypatch.setenv("RAG_QDRANT_PATH", str(tmp_path / "qdrant"))
    monkeypatch.setenv("RAG_EMBEDDING_PROVIDER", "hash")
    monkeypatch.setenv("ENABLE_LLM", "off")

    from backend import config as app_config
    from backend.rag import config as rag_config
    from backend.rag import store as rag_store_module

    monkeypatch.setattr(app_config, "LLM_MODE", "off")
    rag_config.get_settings.cache_clear()
    rag_store_module._store = None

    from fastapi.testclient import TestClient

    import backend.main as main

    client = TestClient(main.app)

    # health（沙盒可能禁止 loopback，导致 TestClient 无法创建事件循环，环境性跳过）
    try:
        resp = client.get("/api/rag/health")
    except OSError as exc:
        pytest.skip(f"环境禁止 loopback，跳过 ASGI TestClient 测试：{exc}")
    assert resp.status_code == 200
    assert resp.json()["status"] == "ok"

    # search（自动建库后应有结果）
    resp = client.post("/api/rag/search", json={"query": "情绪降温", "top_k": 3})
    assert resp.status_code == 200
    assert resp.json()["count"] >= 1

    # ingest（上传 Markdown 建库）
    files = {"file": ("custom.md", "# 情绪\n\n先复述对方观点，再引导事实。".encode("utf-8"), "text/markdown")}
    resp = client.post("/api/rag/ingest", files=files, params={"category": "上传文档"})
    assert resp.status_code == 200
    assert resp.json()["added_chunks"] >= 1

    # ask（LLM 关闭 -> 返回检索片段 + 引用）
    resp = client.post("/api/rag/ask", json={"query": "情绪降温", "top_k": 2})
    assert resp.status_code == 200
    body = resp.json()
    assert isinstance(body.get("answer"), str) and body["answer"]
    assert "citations" in body and "hits" in body

    # reload
    resp = client.post("/api/rag/reload")
    assert resp.status_code == 200
    assert resp.json()["documents"] >= 1