"""文档切分：递归字符切分（适配中文标点），支持 parent-child（小块建索引、大块回填上下文）。"""

from __future__ import annotations

from langchain_text_splitters import RecursiveCharacterTextSplitter

from .config import get_settings

_SEPARATORS = ["\n\n", "\n", "。", "！", "？", "；", "，", " ", ""]


def _split(text: str, size: int, overlap: int) -> list[str]:
    splitter = RecursiveCharacterTextSplitter(
        separators=_SEPARATORS,
        chunk_size=max(50, size),
        chunk_overlap=max(0, min(overlap, max(50, size) // 2)),
        keep_separator=True,
        length_function=len,
    )
    return [p.strip() for p in splitter.split_text(text) if p and p.strip()]


def split_documents(docs: list[dict]) -> list[dict]:
    """把文档切成 chunk；parent-child 模式下每块额外带 parent_text 用于回填上下文。"""
    s = get_settings()
    chunks: list[dict] = []
    for doc in docs:
        doc_id = str(doc.get("id") or doc.get("source") or "").strip()
        text = str(doc.get("content") or doc.get("text") or "").strip()
        if not doc_id or not text:
            continue
        meta = {
            "doc_id": doc_id,
            "title": str(doc.get("title") or doc_id),
            "category": str(doc.get("category") or "未分类"),
            "tags": list(doc.get("tags") or []),
            "source": str(doc.get("source") or doc.get("title") or doc_id),
        }
        if s.parent_child:
            index = 0
            for parent_index, parent in enumerate(_split(text, s.chunk_size, s.chunk_overlap)):
                for child in _split(parent, s.child_size, s.child_overlap):
                    chunks.append(
                        {
                            "id": f"{doc_id}::{index}",
                            **meta,
                            "chunk_index": index,
                            "text": child,
                            "parent_id": f"{doc_id}::p{parent_index}",
                            "parent_text": parent,
                        }
                    )
                    index += 1
        else:
            for index, part in enumerate(_split(text, s.chunk_size, s.chunk_overlap)):
                chunks.append({"id": f"{doc_id}::{index}", **meta, "chunk_index": index, "text": part})
    return chunks