"""能力执行层：注册式能力 + 参数校验 + 异常隔离 + 高危护栏 + 结果归一化。"""

from __future__ import annotations

import time
from typing import Callable

from backend import rag
from backend.services import llm_tasks, skill_registry
from backend.services.intent.schema import AbilityResult

_CLARIFY_TEXT = (
    "想再确认一下你的需求：①查内部知识库/文档 ②检索知乎讨论 "
    "③聊某个争议话题 ④让我操作文件/命令？"
)


def _rag_qa(slots: dict) -> AbilityResult:
    query = str(slots.get("query", "")).strip()
    if not query:
        raise ValueError("缺少 query")
    res = rag.answer(query)
    return AbilityResult(
        reply=res.get("answer", ""),
        data={"citations": res.get("citations", []), "hits": res.get("hits", [])},
    )


def _zhihu_search(slots: dict) -> AbilityResult:
    query = str(slots.get("query", "")).strip()
    if not query:
        raise ValueError("缺少 query")
    try:
        top_k = int(slots.get("top_k", 8) or 8)
    except (TypeError, ValueError):
        top_k = 8
    result = skill_registry.registry.run("zhihu_search", {"query": query, "top_k": max(1, min(top_k, 50))})
    items = (result.data or {}).get("items", []) if result.ok else []
    reply = result.summary or "知乎检索暂时不可用"
    if items:
        titles = "；".join(str(it.get("title", ""))[:30] for it in items[:3])
        reply = f"{reply}。例如：{titles}"
    return AbilityResult(ok=result.ok, reply=reply, data={"items": items})


def _gossip(slots: dict) -> AbilityResult:
    query = str(slots.get("query", "")).strip()
    result = skill_registry.registry.run("zhihu_search", {"query": query, "top_k": 6})
    items = (result.data or {}).get("items", []) if result.ok else []
    evidence = [
        {"title": it.get("title"), "excerpt": it.get("excerpt") or it.get("content")}
        for it in items
    ][:6]
    reply = llm_tasks.gossip(query, evidence, "")
    return AbilityResult(reply=reply, data={"items": items})


def _chat(slots: dict) -> AbilityResult:
    query = str(slots.get("query", "")).strip() or "你好"
    return AbilityResult(reply=llm_tasks.chat_reply(query, ""))


def _tool(slots: dict) -> AbilityResult:
    return AbilityResult(
        reply="这是需要操作电脑/文件的任务，请切换到「思考模式」agent 执行（会带权限审核）。",
        requires_approval=True,
        next="/api/think",
    )


def _mediate(slots: dict) -> AbilityResult:
    return AbilityResult(reply="这看起来是一个争议话题，建议进入调解流程拆解正反观点。", next="/api/prepare")


def _clarify(slots: dict) -> AbilityResult:
    return AbilityResult(reply=_CLARIFY_TEXT)


AbilityHandler = Callable[[dict], AbilityResult]

ABILITIES: dict[str, AbilityHandler] = {
    "rag_qa": _rag_qa,
    "zhihu_search": _zhihu_search,
    "gossip": _gossip,
    "chat": _chat,
    "tool": _tool,
    "mediate": _mediate,
    "clarify": _clarify,
}


def run_ability(name: str, slots: dict | None = None) -> AbilityResult:
    handler = ABILITIES.get(name)
    if not handler:
        return AbilityResult(ok=False, reply="未知能力，已忽略。", error=f"ability_not_found:{name}")
    started = time.perf_counter()
    try:
        result = handler(slots or {})
    except Exception as exc:  # noqa: BLE001 - 能力异常隔离，不拖垮整体
        return AbilityResult(
            ok=False,
            reply="这个能力暂时执行失败，请稍后再试。",
            error=str(exc)[:200],
            elapsed_ms=int((time.perf_counter() - started) * 1000),
        )
    result.elapsed_ms = int((time.perf_counter() - started) * 1000)
    return result