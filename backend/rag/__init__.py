"""企业级 RAG 包入口：统一暴露建库、检索、答疑、统计能力。"""

from __future__ import annotations

from backend.rag.chunking import split_documents
from backend.rag.loaders import load_library, load_upload
from backend.rag.qa import answer
from backend.rag.retriever import hybrid_search
from backend.rag.store import get_store

__all__ = [
    "ingest_documents",
    "ingest_library",
    "ingest_upload",
    "search",
    "answer",
    "stats",
    "list_docs",
    "reset",
]


def ingest_documents(docs: list[dict]) -> int:
    """切分并写入文档，返回写入 chunk 数。"""
    chunks = split_documents(docs)
    return get_store().ingest(chunks)


def ingest_library(path) -> int:
    return ingest_documents(load_library(path))


def ingest_upload(filename: str, data: bytes, category: str = "上传文档", tags=None) -> int:
    return ingest_documents(load_upload(filename, data, category=category, tags=tags))


def search(query: str, top_k: int | None = None) -> dict:
    return hybrid_search(query, top_k)


def stats() -> dict:
    return get_store().stats()


def list_docs() -> list[dict]:
    return get_store().list_docs()


def reset() -> None:
    get_store().reset()