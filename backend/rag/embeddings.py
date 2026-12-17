"""向量化后端（可插拔）：

- ApiEmbedding：调用 OpenAI 兼容的 embedding 接口（如 BAAI/bge-m3），生产用。
- HashEmbedding：本地轻量哈希向量（字符 n-gram），无依赖、稳定，作为兜底。
"""

from __future__ import annotations

import hashlib
import math
import re

import requests

from backend.rag.config import get_settings, resolve_embedding_provider


def _l2(vec: list[float]) -> list[float]:
    norm = math.sqrt(sum(v * v for v in vec)) or 1.0
    return [v / norm for v in vec]


def _tokenize(text: str) -> list[str]:
    text = (text or "").lower()
    tokens = re.findall(r"[a-z0-9_]{2,}", text)
    zh = re.findall(r"[\u4e00-\u9fff]", text)
    tokens.extend(zh)
    tokens.extend(zh[i] + zh[i + 1] for i in range(len(zh) - 1))
    tokens.extend(zh[i] + zh[i + 1] + zh[i + 2] for i in range(len(zh) - 2))
    return tokens


class HashEmbedding:
    """稳定的本地哈希向量：md5 决定维度桶，TF 累加后 L2 归一化。"""

    def __init__(self, dim: int):
        self.dim = max(64, dim)

    def _one(self, text: str) -> list[float]:
        vec = [0.0] * self.dim
        for token in _tokenize(text):
            bucket = int(hashlib.md5(token.encode("utf-8")).hexdigest(), 16) % self.dim
            vec[bucket] += 1.0
        return _l2(vec)

    def embed_texts(self, texts: list[str]) -> list[list[float]]:
        return [self._one(t) for t in texts]

    def embed_query(self, text: str) -> list[float]:
        return self._one(text)


class ApiEmbedding:
    """OpenAI 兼容 embedding 接口（默认 BAAI/bge-m3）。"""

    def __init__(self):
        s = get_settings()
        self.url = s.embedding_base_url.rstrip("/") + "/embeddings"
        self.key = s.embedding_api_key
        self.model = s.embedding_model
        self.dim = s.vector_dim
        self.batch = 16

    def embed_texts(self, texts: list[str]) -> list[list[float]]:
        vectors: list[list[float]] = []
        for start in range(0, len(texts), self.batch):
            chunk = texts[start : start + self.batch]
            resp = requests.post(
                self.url,
                headers={
                    "Authorization": f"Bearer {self.key}",
                    "Content-Type": "application/json",
                },
                json={"model": self.model, "input": chunk},
                timeout=60,
            )
            if resp.status_code != 200:
                raise RuntimeError(f"embedding HTTP {resp.status_code}: {resp.text[:200]}")
            data = resp.json().get("data", [])
            data = sorted(data, key=lambda d: d.get("index", 0))
            if len(data) != len(chunk):
                raise RuntimeError("embedding 返回数量不匹配")
            vectors.extend(_l2([float(x) for x in item.get("embedding", [])]) for item in data)
        return vectors

    def embed_query(self, text: str) -> list[float]:
        return self.embed_texts([text])[0]


def get_embedder():
    s = get_settings()
    if resolve_embedding_provider(s) == "api":
        return ApiEmbedding()
    return HashEmbedding(s.vector_dim)