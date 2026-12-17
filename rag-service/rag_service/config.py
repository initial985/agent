"""RAG Service 配置：全部通过环境变量覆盖，自带默认值，完全独立于其它工程。"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
DEFAULT_QDRANT = BASE_DIR / "data" / "qdrant"

try:  # 可选：加载 rag-service/.env，便于独立部署
    from dotenv import load_dotenv

    load_dotenv(BASE_DIR / ".env")
except Exception:  # noqa: BLE001
    pass


def _env(key: str, default: str = "") -> str:
    return os.getenv(key, default).strip()


def _int(key: str, default: int) -> int:
    try:
        return int(_env(key, str(default)) or default)
    except ValueError:
        return default


def _float(key: str, default: float) -> float:
    try:
        return float(_env(key, str(default)) or default)
    except ValueError:
        return default


def _bool(key: str, default: bool = False) -> bool:
    value = _env(key, "").lower()
    if not value:
        return default
    return value in ("1", "true", "on", "yes")


@dataclass(frozen=True)
class Settings:
    # 存储
    qdrant_path: str = field(default_factory=lambda: _env("RAGSVC_QDRANT_PATH", str(DEFAULT_QDRANT)))
    collection: str = field(default_factory=lambda: _env("RAGSVC_COLLECTION", "rag_service"))
    vector_dim: int = field(default_factory=lambda: _int("RAGSVC_VECTOR_DIM", 1024))

    # 切分
    chunk_size: int = field(default_factory=lambda: _int("RAGSVC_CHUNK_SIZE", 500))
    chunk_overlap: int = field(default_factory=lambda: _int("RAGSVC_CHUNK_OVERLAP", 80))
    parent_child: bool = field(default_factory=lambda: _bool("RAGSVC_PARENT_CHILD", False))
    child_size: int = field(default_factory=lambda: _int("RAGSVC_CHILD_SIZE", 220))
    child_overlap: int = field(default_factory=lambda: _int("RAGSVC_CHILD_OVERLAP", 40))

    # 检索
    retrieve_per_query: int = field(default_factory=lambda: _int("RAGSVC_RETRIEVE_PER_QUERY", 8))
    final_top_k: int = field(default_factory=lambda: _int("RAGSVC_TOP_K", 5))
    rewrite_num: int = field(default_factory=lambda: _int("RAGSVC_REWRITE_NUM", 3))
    rrf_k: int = field(default_factory=lambda: _int("RAGSVC_RRF_K", 60))
    mmr_enabled: bool = field(default_factory=lambda: _bool("RAGSVC_MMR_ENABLED", True))
    mmr_lambda: float = field(default_factory=lambda: _float("RAGSVC_MMR_LAMBDA", 0.7))
    hyde_enabled: bool = field(default_factory=lambda: _bool("RAGSVC_HYDE_ENABLED", False))
    max_per_doc: int = field(default_factory=lambda: _int("RAGSVC_MAX_PER_DOC", 2))
    cache_ttl: int = field(default_factory=lambda: _int("RAGSVC_CACHE_TTL", 300))

    # OCR（扫描件 PDF）
    ocr_enabled: bool = field(default_factory=lambda: _bool("RAGSVC_OCR_ENABLED", True))
    ocr_dpi: int = field(default_factory=lambda: _int("RAGSVC_OCR_DPI", 200))
    ocr_min_chars: int = field(default_factory=lambda: _int("RAGSVC_OCR_MIN_CHARS", 20))

    # 向量
    embedding_provider: str = field(default_factory=lambda: _env("RAG_EMBEDDING_PROVIDER", "auto").lower())
    embedding_base_url: str = field(default_factory=lambda: _env("EMBEDDING_BASE_URL", ""))
    embedding_api_key: str = field(default_factory=lambda: _env("EMBEDDING_API_KEY", ""))
    embedding_model: str = field(default_factory=lambda: _env("EMBEDDING_MODEL", "BAAI/bge-m3"))

    # 重排
    rerank_enabled: bool = field(default_factory=lambda: _bool("RAG_RERANK_ENABLED", False))
    rerank_base_url: str = field(default_factory=lambda: _env("RERANK_BASE_URL", ""))
    rerank_api_key: str = field(default_factory=lambda: _env("RERANK_API_KEY", ""))
    rerank_model: str = field(default_factory=lambda: _env("RERANK_MODEL", "BAAI/bge-reranker-v2-m3"))

    # 生成（可选，缺省走抽取式兜底）
    llm_base_url: str = field(default_factory=lambda: _env("DEEPSEEK_BASE_URL") or _env("LLM_BASE_URL", ""))
    llm_api_key: str = field(default_factory=lambda: _env("DEEPSEEK_API_KEY") or _env("LLM_API_KEY", ""))
    llm_model: str = field(default_factory=lambda: _env("DEEPSEEK_MODEL") or _env("LLM_MODEL", "deepseek-chat"))


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()


def resolve_embedding_provider(settings: Settings | None = None) -> str:
    """向量后端：api（BGE HTTP 接口）/ hash（本地轻量兜底）。"""
    s = settings or get_settings()
    if s.embedding_provider in ("api", "hash"):
        return s.embedding_provider
    return "api" if (s.embedding_base_url and s.embedding_api_key) else "hash"