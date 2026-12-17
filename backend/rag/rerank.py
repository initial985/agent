"""重排后端：调用 OpenAI/Cohere 兼容的 rerank 接口（默认 BAAI/bge-reranker-v2-m3）。"""

from __future__ import annotations

import requests

from backend.rag.config import get_settings


class ApiReranker:
    def __init__(self):
        s = get_settings()
        self.url = s.rerank_base_url.rstrip("/") + "/rerank"
        self.key = s.rerank_api_key
        self.model = s.rerank_model

    def rerank(self, query: str, documents: list[str], top_n: int) -> list[tuple[int, float]]:
        resp = requests.post(
            self.url,
            headers={
                "Authorization": f"Bearer {self.key}",
                "Content-Type": "application/json",
            },
            json={"model": self.model, "query": query, "documents": documents, "top_n": top_n},
            timeout=60,
        )
        if resp.status_code != 200:
            raise RuntimeError(f"rerank HTTP {resp.status_code}: {resp.text[:200]}")
        results = resp.json().get("results", [])
        return [
            (int(item.get("index", 0)), float(item.get("relevance_score", 0.0)))
            for item in results
        ]


def get_reranker():
    """未启用或缺 Key 时返回 None，由上层跳过重排。"""
    s = get_settings()
    if s.rerank_enabled and s.rerank_base_url and s.rerank_api_key:
        return ApiReranker()
    return None