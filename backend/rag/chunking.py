"""文档切分：使用成熟库 langchain-text-splitters 的递归字符切分，适配中文标点。"""

from __future__ import annotations

from langchain_text_splitters import RecursiveCharacterTextSplitter

from backend.rag.config import get_settings

_SEPARATORS = ["\n\n", "\n", "。", "！", "？", "；", "，", " ", ""]


def split_documents(docs: list[dict]) -> list[dict]:
    """把文档列表切成 chunk 列表，每个 chunk 带完整元数据。"""
    s = get_settings()
    splitter = RecursiveCharacterTextSplitter(
        separators=_SEPARATORS,
        chunk_size=max(50, s.chunk_size),
        chunk_overlap=max(0, min(s.chunk_overlap, s.chunk_size // 2)),
        keep_separator=True,
        length_function=len,
    )
    chunks: list[dict] = []
    for doc in docs:
        doc_id = str(doc.get("id") or doc.get("source") or "").strip()
        text = str(doc.get("content") or doc.get("text") or "").strip()
        if not doc_id or not text:
            continue
        title = str(doc.get("title") or doc_id)
        category = str(doc.get("category") or "未分类")
        tags = list(doc.get("tags") or [])
        source = str(doc.get("source") or title)
        parts = [p for p in splitter.split_text(text) if p and p.strip()] or [text]
        for index, part in enumerate(parts):
            chunks.append(
                {
                    "id": f"{doc_id}::{index}",
                    "doc_id": doc_id,
                    "title": title,
                    "category": category,
                    "tags": tags,
                    "source": source,
                    "chunk_index": index,
                    "text": part.strip(),
                }
            )
    return chunks