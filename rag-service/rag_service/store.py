"""RAG 存储底座：Qdrant（本地嵌入式）负责向量，rank_bm25 负责关键词，混合召回。

写入按内容 id 做 upsert（幂等、可增量更新）；rev 版本号用于检索缓存失效。
"""

from __future__ import annotations

import atexit
import uuid

from qdrant_client import QdrantClient
from qdrant_client.models import Distance, PointStruct, VectorParams
from rank_bm25 import BM25Okapi

from .config import get_settings, resolve_embedding_provider
from .embeddings import _tokenize, get_embedder

_NS = uuid.UUID("6f1c2b7e-8a3d-4c1e-9b2f-0a5d6e7f8a90")


def point_id(chunk_id: str) -> str:
    return str(uuid.uuid5(_NS, chunk_id))


class RAGStore:
    def __init__(self) -> None:
        self.settings = get_settings()
        self._client: QdrantClient | None = None
        self._embedder = None
        self._chunks: dict[str, dict] = {}
        self._bm25_ids: list[str] = []
        self._bm25: BM25Okapi | None = None
        self._loaded = False
        self.rev = 0

    def _ensure(self) -> None:
        if self._loaded:
            return
        self._client = QdrantClient(path=self.settings.qdrant_path)
        self._embedder = get_embedder()
        self._ensure_collection()
        self._load_memory()
        self._loaded = True

    def _ensure_collection(self) -> None:
        name = self.settings.collection
        dim = self.settings.vector_dim
        if self._client.collection_exists(name):
            info = self._client.get_collection(name)
            if info.config.params.vectors.size == dim:
                return
            self._client.delete_collection(name)
        self._client.create_collection(
            collection_name=name,
            vectors_config=VectorParams(size=dim, distance=Distance.COSINE),
        )

    def _load_memory(self) -> None:
        self._chunks.clear()
        offset = None
        while True:
            records, offset = self._client.scroll(
                collection_name=self.settings.collection,
                limit=256,
                with_payload=True,
                with_vectors=False,
                offset=offset,
            )
            for rec in records:
                payload = rec.payload or {}
                cid = payload.get("id")
                if cid:
                    self._chunks[cid] = payload
            if offset is None:
                break
        self._rebuild_bm25()

    def _rebuild_bm25(self) -> None:
        self._bm25_ids = list(self._chunks.keys())
        corpus = [_tokenize(self._chunks[cid]["text"]) for cid in self._bm25_ids]
        corpus = [tokens or ["_"] for tokens in corpus]
        self._bm25 = BM25Okapi(corpus) if corpus else None

    def ingest(self, chunks: list[dict]) -> int:
        self._ensure()
        if not chunks:
            return 0
        vectors = self._embedder.embed_texts([c["text"] for c in chunks])
        points = [
            PointStruct(id=point_id(c["id"]), vector=vec, payload=c)
            for c, vec in zip(chunks, vectors)
        ]
        self._client.upsert(collection_name=self.settings.collection, points=points)
        for c in chunks:
            self._chunks[c["id"]] = c
        self._rebuild_bm25()
        self.rev += 1
        return len(chunks)

    def delete_doc(self, doc_id: str) -> int:
        self._ensure()
        targets = [cid for cid, c in self._chunks.items() if c.get("doc_id") == doc_id]
        if not targets:
            return 0
        self._client.delete(
            collection_name=self.settings.collection,
            points_selector=[point_id(cid) for cid in targets],
        )
        for cid in targets:
            self._chunks.pop(cid, None)
        self._rebuild_bm25()
        self.rev += 1
        return len(targets)

    def reset(self) -> None:
        self._ensure()
        self._client.delete_collection(self.settings.collection)
        self._ensure_collection()
        self._chunks.clear()
        self._rebuild_bm25()
        self.rev += 1

    def dense_search(self, vector: list[float], limit: int) -> list[tuple[str, float]]:
        self._ensure()
        res = self._client.query_points(
            collection_name=self.settings.collection,
            query=vector,
            limit=limit,
            with_payload=True,
        )
        out: list[tuple[str, float]] = []
        for point in res.points:
            cid = (point.payload or {}).get("id")
            if cid:
                out.append((cid, float(point.score)))
        return out

    def bm25_search(self, query: str, limit: int) -> list[tuple[str, float]]:
        self._ensure()
        if not self._bm25 or not self._bm25_ids:
            return []
        scores = self._bm25.get_scores(_tokenize(query))
        ranked = sorted(range(len(scores)), key=lambda i: scores[i], reverse=True)[:limit]
        return [(self._bm25_ids[i], float(scores[i])) for i in ranked]

    def get_chunk(self, chunk_id: str) -> dict | None:
        self._ensure()
        return self._chunks.get(chunk_id)

    def get_document(self, doc_id: str) -> dict | None:
        self._ensure()
        items = [c for c in self._chunks.values() if c.get("doc_id") == doc_id]
        if not items:
            return None
        items.sort(key=lambda c: c.get("chunk_index", 0))
        first = items[0]
        return {
            "id": doc_id,
            "title": first.get("title"),
            "category": first.get("category"),
            "tags": first.get("tags", []),
            "content": "\n".join(str(c.get("text", "")) for c in items),
        }

    def stats(self) -> dict:
        self._ensure()
        doc_ids = {c.get("doc_id") for c in self._chunks.values()}
        return {
            "enabled": True,
            "chunks": len(self._chunks),
            "documents": len(doc_ids),
            "embedding_provider": resolve_embedding_provider(self.settings),
            "embedding_model": self.settings.embedding_model,
            "vector_dim": self.settings.vector_dim,
            "collection": self.settings.collection,
            "rev": self.rev,
        }

    def list_docs(self) -> list[dict]:
        self._ensure()
        docs: dict[str, dict] = {}
        for c in self._chunks.values():
            doc_id = c.get("doc_id")
            if doc_id and doc_id not in docs:
                docs[doc_id] = {
                    "id": doc_id,
                    "title": c.get("title"),
                    "category": c.get("category"),
                    "source": c.get("source"),
                    "tags": c.get("tags", []),
                }
        return list(docs.values())


_store: RAGStore | None = None


def get_store() -> RAGStore:
    global _store
    if _store is None:
        _store = RAGStore()
    return _store

def _close_store() -> None:
    global _store
    if _store is not None and getattr(_store, "_client", None) is not None:
        try:
            _store._client.close()
            _store._client = None
        except Exception:  # noqa: BLE001
            pass


atexit.register(_close_store)