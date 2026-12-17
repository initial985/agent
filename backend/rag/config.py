"""RAG 运行配置：全部可通过环境变量覆盖，未配置时保证有可用默认值。"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from functools import lru_cache

from backend import config as app_config

DATA_DIR = app_config.ROOT / "backend" / "data"


def _env(key: str, default: str = "") -> str:
    return os.getenv(key, default).strip()


def _env_int(key: str, default: int) -> int:
    try:
        return int(_env(key, str(default)) or default)
    except ValueError:
        return default


def _env_bool(key: str, default: bool = False) -> bool:
    value = _env(key, "").lower()
    if not value:
        return default
    return value in ("1", "true", "on", "yes")


@dataclass(frozen=True)
class RAGSettings:
    qdrant_path: str = field(
        default_factory=lambda: _env("RAG_QDRANT_PATH", str(DATA_DIR / "qdrant"))
    )
    collection: str = field(default_factory=lambda: _env("RAG_COLLECTION", "kan_shan_rag"))
    vector_dim: int = field(default_factory=lambda: _env_int("RAG_VECTOR_DIM", 1024))

    chunk_size: int = field(default_factory=lambda: _env_int("RAG_CHUNK_SIZE", 500))
    chunk_overlap: int = field(default_factory=lambda: _env_int("RAG_CHUNK_OVERLAP", 80))

    retrieve_per_query: int = field(
        default_factory=lambda: _env_int("RAG_RETRIEVE_PER_QUERY", 8)
    )
    final_top_k: int = field(default_factory=lambda: _env_int("RAG_TOP_K", 5))
    rewrite_num: int = field(default_factory=lambda: _env_int("RAG_REWRITE_NUM", 3))

    embedding_provider: str = field(
        default_factory=lambda: _env("RAG_EMBEDDING_PROVIDER", "auto").lower()
    )
    embedding_base_url: str = field(default_factory=lambda: _env("EMBEDDING_BASE_URL", ""))
    embedding_api_key: str = field(default_factory=lambda: _env("EMBEDDING_API_KEY", ""))
    embedding_model: str = field(
        default_factory=lambda: _env("EMBEDDING_MODEL", "BAAI/bge-m3")
    )

    rerank_enabled: bool = field(
        default_factory=lambda: _env_bool("RAG_RERANK_ENABLED", False)
    )
    rerank_base_url: str = field(default_factory=lambda: _env("RERANK_BASE_URL", ""))
    rerank_api_key: str = field(default_factory=lambda: _env("RERANK_API_KEY", ""))
    rerank_model: str = field(
        default_factory=lambda: _env("RERANK_MODEL", "BAAI/bge-reranker-v2-m3")
    )

    # 来源多样化：同一文档在 top_k 中最多保留多少个 chunk（0=不限）
    max_per_doc: int = field(default_factory=lambda: _env_int("RAG_MAX_PER_DOC", 2))
    # 检索结果缓存 TTL（秒），0=关闭
    retrieval_cache_ttl: int = field(
        default_factory=lambda: _env_int("RAG_RETRIEVAL_CACHE_TTL", 300)
    )


@lru_cache(maxsize=1)
def get_settings() -> RAGSettings:
    return RAGSettings()


def resolve_embedding_provider(settings: RAGSettings | None = None) -> str:
    """解析向量后端：api（走 BGE HTTP 接口）/ hash（本地轻量兜底）。"""
    s = settings or get_settings()
    if s.embedding_provider in ("api", "hash"):
        return s.embedding_provider
    return "api" if (s.embedding_base_url and s.embedding_api_key) else "hash"