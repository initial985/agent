"""RAG 门面：对外保留原有稳定接口（search/context/stats/list_docs/get_doc/reload），
内部委托企业级 backend.rag 引擎（Qdrant 混合检索 + bge 向量 + 可选重排 + 查询改写）。
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from backend import rag as rag_engine

_DATA_PATH = Path(__file__).resolve().parent.parent / "data" / "rag_knowledge.json"
_initialized = False


def _ensure_initialized() -> None:
    """首次访问时用内置知识库自动建库；失败不阻断上层。"""
    global _initialized
    if _initialized:
        return
    _initialized = True
    try:
        if rag_engine.stats().get("chunks", 0) == 0 and _DATA_PATH.exists():
            rag_engine.ingest_library(_DATA_PATH)
    except Exception:  # noqa: BLE001 - 初始化失败退化为空库
        pass


def reload() -> dict[str, Any]:
    global _initialized
    try:
        rag_engine.reset()
        if _DATA_PATH.exists():
            rag_engine.ingest_library(_DATA_PATH)
    finally:
        _initialized = True
    return stats()


def stats() -> dict[str, Any]:
    _ensure_initialized()
    st = rag_engine.stats()
    categories: dict[str, int] = {}
    for doc in rag_engine.list_docs():
        category = doc.get("category") or "未分类"
        categories[category] = categories.get(category, 0) + 1
    return {
        "documents": st.get("documents", 0),
        "chunks": st.get("chunks", 0),
        "categories": categories,
        "engine": "hybrid-qdrant-bm25",
        "chunk_strategy": "recursive",
        "embedding_provider": st.get("embedding_provider"),
        "embedding_model": st.get("embedding_model"),
    }


def list_docs() -> list[dict[str, Any]]:
    _ensure_initialized()
    return [
        {
            "id": doc.get("id"),
            "title": doc.get("title"),
            "category": doc.get("category"),
            "tags": doc.get("tags") or [],
        }
        for doc in rag_engine.list_docs()
    ]


def get_doc(doc_id: str) -> dict[str, Any] | None:
    _ensure_initialized()
    return rag_engine.get_store().get_document(doc_id)


def search(query: str, top_k: int = 3) -> list[dict[str, Any]]:
    _ensure_initialized()
    result = rag_engine.search(query, top_k=top_k)
    hits: list[dict[str, Any]] = []
    for hit in result.get("hits", []):
        hits.append(
            {
                "id": hit.get("doc_id") or hit.get("id"),
                "title": hit.get("title"),
                "category": hit.get("category"),
                "tags": hit.get("tags") or [],
                "content": hit.get("text", ""),
                "score": round(float(hit.get("score", 0.0)), 4),
                "matched_terms": [],
            }
        )
    return hits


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