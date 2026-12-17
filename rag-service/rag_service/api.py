"""RAG Service HTTP API（FastAPI）。启动：uvicorn rag_service.api:app --port 8100"""

from __future__ import annotations

from fastapi import FastAPI, File, UploadFile
from pydantic import BaseModel

import rag_service as rag

from . import cache
from .eval import evaluate, load_golden, save_report
from .retrieve import hybrid_search

app = FastAPI(title="RAG Service", version="1.0.0", description="生产级混合检索 RAG 服务")


class SearchReq(BaseModel):
    query: str
    top_k: int | None = None
    max_per_doc: int | None = None
    filters: dict | None = None


class AskReq(BaseModel):
    query: str
    top_k: int | None = None


class EvalReq(BaseModel):
    golden_path: str
    top_k: int = 5


@app.get("/health")
def health() -> dict:
    return {"status": "ok", "stats": rag.stats(), "cache": cache.stats()}


@app.get("/stats")
def stats() -> dict:
    return {"stats": rag.stats(), "cache": cache.stats()}


@app.get("/docs/list")
def docs_list() -> dict:
    items = rag.list_docs()
    return {"items": items, "count": len(items)}


@app.post("/search")
def search(req: SearchReq) -> dict:
    return hybrid_search(req.query, req.top_k, max_per_doc=req.max_per_doc, filters=req.filters)


@app.post("/ask")
def ask(req: AskReq) -> dict:
    return rag.answer(req.query, req.top_k)


@app.post("/ingest")
async def ingest(file: UploadFile = File(...), category: str = "上传文档") -> dict:
    data = await file.read()
    added = rag.ingest_upload(file.filename or "upload.txt", data, category=category)
    return {"added_chunks": added, "stats": rag.stats()}


@app.post("/eval")
def run_eval(req: EvalReq) -> dict:
    golden = load_golden(req.golden_path)
    report = evaluate(lambda q, k: hybrid_search(q, k)["hits"], golden, top_k=req.top_k)
    paths = save_report(report, "docs", name="eval-report")
    return {"report": report, "files": paths}


@app.post("/reload")
def reload_index() -> dict:
    rag.reset()
    return {"stats": rag.stats()}