"""RAG 答疑：基于混合检索结果拼装带引用的上下文，调用 LLM 生成受控回答。"""

from __future__ import annotations

from backend.rag.retriever import hybrid_search
from backend.services import llm

_SYSTEM = (
    "你是严谨的知识库问答助手。只能依据【资料】回答，禁止编造；"
    "每条结论后用 [编号] 标注来源；资料不足时明确说明「资料中未提及」。"
)


def _build_context(hits: list[dict]) -> str:
    lines: list[str] = []
    for index, hit in enumerate(hits):
        lines.append(f"[{index + 1}] {hit.get('title', '')}\n{hit.get('text', '').strip()}")
    return "\n\n".join(lines)


def answer(query: str, top_k: int | None = None) -> dict:
    result = hybrid_search(query, top_k)
    hits = result["hits"]
    citations = result["citations"]
    if not hits:
        return {
            "answer": "知识库中暂未找到相关资料，请补充文档或换个问法。",
            "queries": result["queries"],
            "citations": [],
            "hits": [],
        }

    if llm.enabled():
        context = _build_context(hits)
        messages = [
            {"role": "system", "content": _SYSTEM},
            {"role": "user", "content": f"【资料】\n{context}\n\n【问题】\n{query}"},
        ]
        text = llm.chat_text(messages, temperature=0.2)
    else:
        snippet = "\n".join(f"[{i + 1}] {h.get('text', '')[:120]}" for i, h in enumerate(hits))
        text = "（当前未启用大模型，以下为知识库检索到的相关片段）\n" + snippet

    return {
        "answer": text,
        "queries": result["queries"],
        "citations": citations,
        "hits": hits,
    }