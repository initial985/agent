"""文档加载：JSON 文档库、纯文本、Markdown、PDF、（可选）DOCX / HTML → 内部 doc 结构。"""

from __future__ import annotations

import hashlib
import io
import json
import re
from pathlib import Path

from .config import get_settings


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
    """加载 JSON 文档库（数组），每项含 id/title/content/category/tags/source。"""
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


def _html_to_text(raw: str) -> str:
    raw = re.sub(r"(?is)<(script|style)[^>]*>.*?</\1>", " ", raw)
    text = re.sub(r"(?s)<[^>]+>", " ", raw)
    return re.sub(r"\s+", " ", text).strip()


def _pdf_text(data: bytes) -> str:
    """抽取 PDF 文本：pypdf → PyMuPDF →（扫描件）RapidOCR 兜底。"""
    s = get_settings()
    text = ""
    try:
        from pypdf import PdfReader

        reader = PdfReader(io.BytesIO(data))
        text = "\n".join((page.extract_text() or "") for page in reader.pages).strip()
    except Exception:  # noqa: BLE001
        text = ""
    if len(text) < s.ocr_min_chars:
        try:
            import pymupdf

            pdf = pymupdf.open(stream=data, filetype="pdf")
            text = "\n".join(page.get_text() for page in pdf).strip()
            pdf.close()
        except Exception:  # noqa: BLE001
            pass
    if len(text) < s.ocr_min_chars and s.ocr_enabled:
        try:
            from . import ocr

            if ocr.available():
                text = ocr.ocr_pdf(data, dpi=s.ocr_dpi) or text
        except Exception:  # noqa: BLE001
            pass
    return text


def _extract_text(filename: str, data: bytes) -> str:
    suffix = Path(filename).suffix.lower()
    if suffix == ".pdf":
        return _pdf_text(data)
    if suffix in (".html", ".htm"):
        return _html_to_text(data.decode("utf-8", "ignore"))
    if suffix == ".docx":
        try:
            import docx  # type: ignore

            document = docx.Document(io.BytesIO(data))
            return "\n".join(p.text for p in document.paragraphs).strip()
        except Exception:  # noqa: BLE001
            return data.decode("utf-8", "ignore").strip()
    return data.decode("utf-8", "ignore").strip()


def load_upload(filename: str, data: bytes, category: str = "上传文档", tags=None) -> list[dict]:
    """解析单个上传文件为 doc 列表（按内容 hash 生成稳定 id，天然去重）。"""
    safe_name = Path(filename or "upload.txt").name
    text = _extract_text(safe_name, data)
    if not text:
        return []
    digest = hashlib.md5(text.encode("utf-8")).hexdigest()[:10]
    stem = Path(safe_name).stem or "upload"
    doc_id = f"upload::{stem}::{digest}"
    return [_make_doc(doc_id, stem, text, category, tags, safe_name)]


def load_path(path: str | Path, category: str = "文件") -> list[dict]:
    """按扩展名加载单个文件（JSON 库 / 其它文本型文件）。"""
    p = Path(path)
    if p.suffix.lower() == ".json":
        return load_library(p)
    return load_upload(p.name, p.read_bytes(), category=category)

_DOC_EXTS = {".pdf", ".md", ".markdown", ".txt", ".html", ".htm", ".docx", ".json"}


def load_dir(path: str | Path, category: str = "文件") -> list[dict]:
    """批量加载目录下所有文档（递归，支持 PDF/MD/TXT/HTML/DOCX/JSON）。

    单个文件解析失败会被跳过，不阻断整体导入；返回合并后的 doc 列表。
    """
    base = Path(path)
    docs: list[dict] = []
    for p in sorted(base.rglob("*")):
        if p.is_file() and p.suffix.lower() in _DOC_EXTS:
            try:
                docs.extend(load_path(p, category=category))
            except Exception:  # noqa: BLE001 - 单文件失败跳过
                continue
    return docs

def load_dir_report(path: str | Path, category: str = "文件") -> tuple[list[dict], list[dict]]:
    """批量加载目录并返回逐文件解析报告（用于判断哪些 PDF 是扫描件/抽取为空）。"""
    base = Path(path)
    docs: list[dict] = []
    report: list[dict] = []
    for p in sorted(base.rglob("*")):
        if not (p.is_file() and p.suffix.lower() in _DOC_EXTS):
            continue
        rel = str(p.relative_to(base))
        try:
            got = load_path(p, category=category)
            chars = sum(len(d.get("content", "")) for d in got)
            report.append({"file": rel, "docs": len(got), "chars": chars, "ok": chars > 0})
            docs.extend(got)
        except Exception as exc:  # noqa: BLE001
            report.append({"file": rel, "docs": 0, "chars": 0, "ok": False, "error": str(exc)[:80]})
    return docs, report