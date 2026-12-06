from __future__ import annotations

import json
import re
import time
from dataclasses import dataclass, field
from typing import Any, Callable

from backend.services import memory_store, rag_store, zhihu_client

HOT_WORDS = [
    "废物", "绑架", "枷锁", "不尊重", "逃避", "懒惰", "接盘",
    "消耗", "可耻", "没赢家", "绝望", "排斥", "攻击", "狠狠",
]

FALLACY_RULES: list[tuple[list[str], str, str]] = [
    (["上岸", "劝你的人", "被裹挟"], "诉诸动机", "用'谁在说'代替'说得对不对'，把立场来源当论据。"),
    (["放弃", "可耻", "自我安慰", "逃避"], "稻草人谬误", "把对方观点极端化后再反驳，打的是一个虚构的靶子。"),
    (["所有人", "都", "没人"], "以偏概全", "用个别现象代替整体，忽略了沉默的大多数。"),
    (["不尊重", "没赢家", "消耗"], "情绪化对立", "把对事的判断升级成对人的评价，火药味盖过了论据。"),
]


@dataclass
class SkillSpec:
    name: str
    title: str
    description: str
    category: str
    input_schema: dict[str, Any]
    handler: Callable[[dict[str, Any]], dict[str, Any]]
    tags: list[str] = field(default_factory=list)

    def public(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "title": self.title,
            "description": self.description,
            "category": self.category,
            "tags": self.tags,
            "input_schema": self.input_schema,
        }

    def mcp_tool(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "description": f"{self.title}：{self.description}",
            "inputSchema": self.input_schema,
        }


@dataclass
class SkillResult:
    name: str
    ok: bool
    summary: str
    data: dict[str, Any]
    elapsed_ms: int

    def to_dict(self, include_data: bool = True) -> dict[str, Any]:
        payload = {
            "name": self.name,
            "ok": self.ok,
            "summary": self.summary,
            "elapsed_ms": self.elapsed_ms,
        }
        if include_data:
            payload["data"] = self.data
        return payload


def _evidence_text(args: dict[str, Any]) -> str:
    evidence = args.get("evidence") or []
    if isinstance(evidence, list):
        parts = []
        for item in evidence:
            if isinstance(item, dict):
                parts.append(str(item.get("title", "")))
                parts.append(str(item.get("excerpt", "")))
        if parts:
            return "".join(parts)
    return str(args.get("text", "") or "")


def _zhihu_search(args: dict[str, Any]) -> dict[str, Any]:
    queries = args.get("queries") or []
    if not isinstance(queries, list):
        queries = []
    query = str(args.get("query", "") or "").strip()
    if query and not queries:
        queries = [query]
    queries = [str(q).strip() for q in queries if str(q).strip()]
    if not queries:
        raise ValueError("query 或 queries 至少提供一个")
    top_k = int(args.get("top_k", 8) or 8)
    items = zhihu_client.search_multi(queries, top_k=max(1, min(top_k, 50)))
    return {
        "items": items,
        "count": len(items),
        "queries": queries,
        "last_error": zhihu_client.get_last_error(),
    }


def _rag_search(args: dict[str, Any]) -> dict[str, Any]:
    query = str(args.get("query", "") or "").strip()
    if not query:
        raise ValueError("query 不能为空")
    hits = rag_store.search(query, top_k=int(args.get("top_k", 3) or 3))
    return {"query": query, "hits": hits, "count": len(hits)}


def _emotion_gauge(args: dict[str, Any]) -> dict[str, Any]:
    text = _evidence_text(args)
    evidence = args.get("evidence") or []
    hot = sum(text.count(word) for word in HOT_WORDS)
    sides = len(
        {
            str(item.get("stance"))
            for item in evidence
            if isinstance(item, dict) and item.get("stance") not in (None, "", "neutral")
        }
    )
    attack = max(10, min(98, 20 + hot * 11 + sides * 6))
    opposition = max(10, min(98, 35 + sides * 20 + len(evidence) * 2))
    reason = max(5, min(95, 100 - attack))
    score = max(5, min(96, int(0.6 * attack + 0.4 * opposition)))
    if score >= 70:
        level, label = "high", "戾气偏重"
    elif score >= 45:
        level, label = "mid", "略有火气"
    else:
        level, label = "low", "理性温和"
    return {
        "score": score,
        "label": label,
        "level": level,
        "dimensions": {"攻击性": attack, "对立感": opposition, "理性度": reason},
    }


def _fallacy_scan(args: dict[str, Any]) -> dict[str, Any]:
    text = _evidence_text(args)
    hits = []
    for keywords, name, detail in FALLACY_RULES:
        if any(keyword in text for keyword in keywords):
            hits.append({"name": name, "side": "both", "detail": detail})
    return {"fallacies": hits[:4], "count": len(hits[:4])}


def _evidence_balance(args: dict[str, Any]) -> dict[str, Any]:
    evidence = args.get("evidence") or []
    pro = sum(1 for item in evidence if isinstance(item, dict) and item.get("stance") == "pro")
    con = sum(1 for item in evidence if isinstance(item, dict) and item.get("stance") == "con")
    neutral = sum(1 for item in evidence if isinstance(item, dict) and item.get("stance") == "neutral")
    balanced = pro >= 1 and con >= 1
    enough = len(evidence) >= 4
    note = "证据正反均衡" if balanced else "正反证据不均衡，建议补搜另一方"
    if not enough:
        note += "；样本偏少"
    return {
        "pro": pro,
        "con": con,
        "neutral": neutral,
        "total": len(evidence),
        "balanced": balanced,
        "enough": enough,
        "note": note,
    }


def _memory_lookup(args: dict[str, Any]) -> dict[str, Any]:
    user_id = str(args.get("user_id", "") or "").strip()
    if not user_id:
        raise ValueError("user_id 不能为空")
    return memory_store.public_view(user_id, turn_limit=int(args.get("limit", 8) or 8))


def _source_preview(args: dict[str, Any]) -> dict[str, Any]:
    item = args.get("item") if isinstance(args.get("item"), dict) else args
    stance = item.get("stance")
    return {
        "title": item.get("title", ""),
        "author": item.get("author", "知乎用户"),
        "stance": stance if stance in ("pro", "con", "neutral") else "neutral",
        "votes": int(item.get("votes", 0) or 0),
        "comments": int(item.get("comments", 0) or 0),
        "excerpt": item.get("excerpt", ""),
        "url": item.get("url", ""),
    }


class SkillRegistry:
    def __init__(self) -> None:
        self._skills: dict[str, SkillSpec] = {}
        self._register_builtins()

    def register(self, spec: SkillSpec) -> None:
        self._skills[spec.name] = spec

    def get(self, name: str) -> SkillSpec | None:
        return self._skills.get(name)

    def specs(self) -> list[dict[str, Any]]:
        return [spec.public() for spec in self._skills.values()]

    def mcp_tools(self) -> list[dict[str, Any]]:
        return [spec.mcp_tool() for spec in self._skills.values()]

    def run(self, name: str, arguments: dict[str, Any] | None = None) -> SkillResult:
        started = time.perf_counter()
        spec = self._skills.get(name)
        if not spec:
            return SkillResult(name, False, f"未注册的 Skill：{name}", {}, 0)
        try:
            data = spec.handler(arguments or {})
            elapsed = int((time.perf_counter() - started) * 1000)
            if name == "zhihu_search":
                summary = f"知乎检索 {data.get('count', 0)} 条讨论"
            elif name == "rag_search":
                summary = f"RAG 命中 {data.get('count', 0)} 条知识"
            elif name == "emotion_gauge":
                summary = f"情绪温度 {data.get('score', 0)}%（{data.get('label', '')}）"
            elif name == "fallacy_scan":
                summary = f"扫描到 {data.get('count', 0)} 个可能谬误"
            elif name == "evidence_balance":
                summary = data.get("note", "证据平衡分析完成")
            elif name == "memory_lookup":
                summary = f"读取 {data.get('count', 0)} 轮历史记忆"
            else:
                summary = f"{spec.title}执行完成"
            return SkillResult(name, True, summary, data, elapsed)
        except Exception as exc:
            elapsed = int((time.perf_counter() - started) * 1000)
            return SkillResult(name, False, f"{spec.title}失败：{exc}", {}, elapsed)

    def _register_builtins(self) -> None:
        self.register(
            SkillSpec(
                name="zhihu_search",
                title="知乎讨论检索",
                description="按多个查询检索知乎站内讨论，按相关性与赞同数排序。",
                category="检索",
                tags=["zhihu", "evidence"],
                input_schema={
                    "type": "object",
                    "properties": {
                        "query": {"type": "string", "description": "单个检索词"},
                        "queries": {"type": "array", "items": {"type": "string"}, "description": "多路检索词"},
                        "top_k": {"type": "integer", "description": "返回条数", "default": 8},
                    },
                },
                handler=_zhihu_search,
            )
        )
        self.register(
            SkillSpec(
                name="rag_search",
                title="调解知识库检索",
                description="从内部调解方法论知识库中检索相关框架与谬误定义。",
                category="知识",
                tags=["rag", "knowledge", "bm25"],
                input_schema={
                    "type": "object",
                    "properties": {
                        "query": {"type": "string", "description": "检索问题"},
                        "top_k": {"type": "integer", "description": "返回条数", "default": 3},
                    },
                    "required": ["query"],
                },
                handler=_rag_search,
            )
        )
        self.register(
            SkillSpec(
                name="emotion_gauge",
                title="情绪温度计",
                description="根据讨论文本估算攻击性、对立感和理性度。",
                category="分析",
                tags=["emotion", "safety"],
                input_schema={
                    "type": "object",
                    "properties": {
                        "text": {"type": "string"},
                        "evidence": {"type": "array", "items": {"type": "object"}},
                    },
                },
                handler=_emotion_gauge,
            )
        )
        self.register(
            SkillSpec(
                name="fallacy_scan",
                title="逻辑谬误扫描",
                description="识别稻草人、诉诸动机、以偏概全等常见逻辑问题。",
                category="分析",
                tags=["fallacy", "logic"],
                input_schema={
                    "type": "object",
                    "properties": {
                        "text": {"type": "string"},
                        "evidence": {"type": "array", "items": {"type": "object"}},
                    },
                },
                handler=_fallacy_scan,
            )
        )
        self.register(
            SkillSpec(
                name="evidence_balance",
                title="证据平衡检查",
                description="统计正反中立证据数量，判断是否需要补搜。",
                category="分析",
                tags=["evidence", "balance"],
                input_schema={
                    "type": "object",
                    "properties": {"evidence": {"type": "array", "items": {"type": "object"}}},
                },
                handler=_evidence_balance,
            )
        )
        self.register(
            SkillSpec(
                name="memory_lookup",
                title="用户记忆查询",
                description="读取指定用户的历史对话、关注话题和记忆摘要。",
                category="记忆",
                tags=["memory", "personalization"],
                input_schema={
                    "type": "object",
                    "properties": {
                        "user_id": {"type": "string"},
                        "limit": {"type": "integer", "default": 8},
                    },
                    "required": ["user_id"],
                },
                handler=_memory_lookup,
            )
        )
        self.register(
            SkillSpec(
                name="source_preview",
                title="原文预览格式化",
                description="把一条知乎证据整理成右侧原文预览所需结构。",
                category="展示",
                tags=["source", "preview"],
                input_schema={
                    "type": "object",
                    "properties": {"item": {"type": "object"}},
                    "required": ["item"],
                },
                handler=_source_preview,
            )
        )


registry = SkillRegistry()


def to_json_text(data: Any) -> str:
    return json.dumps(data, ensure_ascii=False)