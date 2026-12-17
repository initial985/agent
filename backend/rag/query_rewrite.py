"""查询改写（Query Rewriting）：用轻量模型把用户问题改写成多个检索友好查询。"""

from __future__ import annotations

from backend import config
from backend.services import llm, llm_cache, token_budget

_SYSTEM_TMPL = (
    "你是检索查询改写器。把用户问题改写成 {n} 个更适合知识库检索的短查询：\n"
    "包括同义改写、拆分子问题、去除口语、补充关键实体。\n"
    '只输出 JSON：{{"queries": ["...", "..."]}}，不要任何解释。'
)


def rewrite(query: str, num: int = 3) -> list[str]:
    """返回去重后的查询列表；命中缓存直接返回，改写失败时仅返回原 query。"""
    q = (query or "").strip()
    if not q:
        return []
    if (getattr(config, "LLM_MODE", "") or "").lower() == "off":
        return [q]
    n = max(1, num)
    key = llm_cache.make_key("rag_rewrite", q, n)
    cached = llm_cache.get(key)
    if isinstance(cached, list):
        return list(cached)
    queries: list[str] = []
    try:
        data = llm.chat_json(
            [
                {"role": "system", "content": _SYSTEM_TMPL.format(n=n)},
                {"role": "user", "content": q},
            ],
            temperature=0,
            max_tokens=token_budget.max_tokens_for("rewrite"),
            task="rewrite",
        )
        queries = [str(x).strip() for x in data.get("queries", []) if str(x).strip()]
    except Exception:  # noqa: BLE001 - 改写失败退化为原 query
        queries = []

    seen: set[str] = set()
    result: list[str] = []
    for item in [q, *queries]:
        if item and item not in seen:
            seen.add(item)
            result.append(item)
    result = result[: n + 1]
    # 仅在 LLM 成功产出改写结果时缓存；失败退化结果不缓存，避免把"降级"固化
    if queries:
        llm_cache.set(key, list(result), config.TOKEN_CACHE_TTL)
    return result