"""文档加载：从知识库 JSON、纯文本、Markdown、PDF 载入为内部 doc 结构。"""

from __future__ import annotations

import hashlib
import io
import json
import os
import re
from pathlib import Path


def _make_doc(doc_id: str, title: str, text: str, category: str, tags, source: str) -> dict:
    return {
        "id": doc_id,
        "title": title,
        "content": text,
        "category": category,
        "tags": list(tags or []),
        "source": source,
    }


def load_library(path: str | Path) -> list[dict]:
    """加载 rag_knowledge.json 之类的文档库（JSON 数组）。"""
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    docs = data if isinstance(data, list) else []
    result: list[dict] = []
    for doc in docs:
        doc_id = str(doc.get("id") or doc.get("source") or "").strip()
        text = str(doc.get("content") or doc.get("text") or "").strip()
        if not doc_id or not text:
            continue
        result.append(
            _make_doc(
                doc_id=doc_id,
                title=str(doc.get("title") or doc_id),
                text=text,
                category=str(doc.get("category") or "未分类"),
                tags=doc.get("tags") or [],
                source=str(doc.get("source") or doc.get("title") or doc_id),
            )
        )
    return result


def _pdf_text(data: bytes) -> str:
    text = ""
    try:
        from pypdf import PdfReader

        reader = PdfReader(io.BytesIO(data))
        text = "\n".join((page.extract_text() or "") for page in reader.pages).strip()
    except Exception:  # noqa: BLE001
        text = ""
    if len(text) < 20:
        try:
            import pymupdf

            pdf = pymupdf.open(stream=data, filetype="pdf")
            text = "\n".join(page.get_text() for page in pdf).strip()
            pdf.close()
        except Exception:  # noqa: BLE001
            pass
    if len(text) < 20 and os.getenv("RAG_OCR_ENABLED", "true").lower() in ("1", "true", "on", "yes"):
        try:
            from . import ocr

            if ocr.available():
                text = ocr.ocr_pdf(data, dpi=int(os.getenv("RAG_OCR_DPI", "200"))) or text
        except Exception:  # noqa: BLE001
            pass
    return text


def _extract_text(filename: str, data: bytes) -> str:
    suffix = Path(filename).suffix.lower()
    if suffix == ".pdf":
        return _pdf_text(data)
    if suffix == ".docx":
        try:
            import docx

            document = docx.Document(io.BytesIO(data))
            return "\n".join(p.text for p in document.paragraphs).strip()
        except Exception:  # noqa: BLE001
            return data.decode("utf-8", "ignore").strip()
    if suffix in (".html", ".htm"):
        raw = data.decode("utf-8", "ignore")
        raw = re.sub(r"(?is)<(script|style)[^>]*>.*?</\1>", " ", raw)
        return re.sub(r"\s+", " ", re.sub(r"(?s)<[^>]+>", " ", raw)).strip()
    return data.decode("utf-8", "ignore").strip()


def load_upload(filename: str, data: bytes, category: str = "上传文档", tags=None) -> list[dict]:
    """解析单个上传文件为 doc 列表（按内容 hash 生成稳定 id）。"""
    safe_name = Path(filename or "upload.txt").name
    text = _extract_text(safe_name, data)
    if not text:
        return []
    digest = hashlib.md5(text.encode("utf-8")).hexdigest()[:10]
    stem = Path(safe_name).stem or "upload"
    doc_id = f"upload::{stem}::{digest}"
    return [_make_doc(doc_id, stem, text, category, tags, safe_name)]