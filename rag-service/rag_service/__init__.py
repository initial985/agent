"""RAG Service 包入口：统一暴露建库、检索、答疑、统计能力。"""

from __future__ import annotations

from .chunking import split_documents
from .generate import answer
from .loaders import load_dir, load_library, load_path, load_upload
from .retrieve import hybrid_search
from .store import get_store

__all__ = [
    "ingest_documents",
    "ingest_library",
    "ingest_upload",
    "ingest_path",
    "ingest_dir",
    "search",
    "answer",
    "stats",
    "list_docs",
    "get_document",
    "reset",
]


def ingest_documents(docs: list[dict]) -> int:
    return get_store().ingest(split_documents(docs))


def ingest_library(path) -> int:
    return ingest_documents(load_library(path))


def ingest_upload(filename: str, data: bytes, category: str = "上传文档", tags=None) -> int:
    return ingest_documents(load_upload(filename, data, category=category, tags=tags))


def ingest_path(path, category: str = "文件") -> int:
    from pathlib import Path

    p = Path(path)
    if p.is_dir():
        return ingest_dir(p, category=category)
    return ingest_documents(load_path(path, category=category))


def ingest_dir(path, category: str = "文件") -> int:
    return ingest_documents(load_dir(path, category=category))


def search(query: str, top_k: int | None = None) -> dict:
    return hybrid_search(query, top_k)


def stats() -> dict:
    return get_store().stats()


def list_docs() -> list[dict]:
    return get_store().list_docs()


def get_document(doc_id: str) -> dict | None:
    return get_store().get_document(doc_id)


def reset() -> None:
    get_store().reset()