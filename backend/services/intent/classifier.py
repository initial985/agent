"""多层意图分类流水线：规则快通道 → LLM 结构化分类(重试) → 启发式兜底。"""

from __future__ import annotations

import logging
import re
import time

from backend.services import llm
from backend.services.intent.registry import registry
from backend.services.intent.schema import ALLOWED_SLOT_KEYS, IntentResult

logger = logging.getLogger("kanshan.intent.classifier")

MAX_INPUT_LEN = 2000
_INJECTION = re.compile(r"(ignore\s+previous|忽略(以上|之前)|system\s*prompt|你现在是)", re.IGNORECASE)

# 高精度快通道信号（命中即高置信，避免一次 LLM 往返）
_FAST = [
    ("tool", ("删除", "写入文件", "写入配置", "运行命令", "执行命令", "构建", "跑测试", "pytest", "读取文件", "读取日志", "shell"), 0.9),
    ("rag_qa", ("知识库", "我的文档", "上传的文档", "上传的文件", "资料里", "手册里", "论文里", "规定里"), 0.9),
    ("zhihu_search", ("知乎", "热榜", "高赞", "评论区", "网友"), 0.88),
    ("gossip", ("吃瓜", "塌房", "反转", "爆料"), 0.88),
    ("mediate", ("该不该", "要不要", "利弊", "谁对谁错", "怎么看待"), 0.86),
    ("chat", ("你好", "您好", "hi", "hello", "在吗", "谢谢", "再见", "早安", "晚安"), 0.9),
]

_HEURISTIC: dict[str, tuple[str, ...]] = {
    "tool": ("文件", "目录", "读取", "写入", "创建", "删除", "运行", "执行", "命令", "构建", "测试", "日志", "代码", "脚本"),
    "gossip": ("瓜", "热点", "围观"),
    "mediate": ("争议", "吵架", "理性", "站队", "好坏", "值不值", "是福是祸", "该不该", "要不要", "利弊"),
    "zhihu_search": ("讨论区", "大家怎么看"),
    "rag_qa": ("文档", "资料", "手册", "论文", "规定", "根据", "笔记"),
    "chat": ("哈", "呀", "呢"),
}


def _normalize(text: str) -> str:
    return (text or "").strip()[:MAX_INPUT_LEN]


def _sanitize_slots(raw: object, text: str) -> dict:
    slots: dict = {}
    if isinstance(raw, dict):
        for key, value in raw.items():
            if key in ALLOWED_SLOT_KEYS and value not in (None, ""):
                slots[key] = value
    if "top_k" in slots:
        try:
            slots["top_k"] = int(slots["top_k"])
        except (TypeError, ValueError):
            slots.pop("top_k", None)
    if not slots.get("query"):
        slots["query"] = text
    return slots


def _rule_fast(text: str) -> dict | None:
    low = text.lower()
    for intent, words, confidence in _FAST:
        if any(word in low for word in words):
            return {
                "intent": intent,
                "confidence": confidence,
                "slots": {"query": text},
                "reason": f"规则快通道命中 {intent}",
            }
    return None


def _rule_heuristic(text: str) -> dict:
    low = text.lower()
    scores = {name: sum(1 for w in words if w in low) for name, words in _HEURISTIC.items()}
    best = max(scores, key=scores.get)
    best_score = scores[best]
    if best_score > 0:
        return {
            "intent": best,
            "confidence": min(0.8, 0.45 + 0.12 * best_score),
            "slots": {"query": text},
            "reason": f"启发式命中 {best} 关键词 {int(best_score)} 个",
        }
    if any(w in text for w in ("那个", "这个", "它", "刚才", "上面说")) or len(text) <= 3:
        return {"intent": "clarify", "confidence": 0.35, "slots": {"query": text}, "reason": "指代不明或信息过少"}
    if any(w in text for w in ("帮我", "看看", "弄一下", "搞一下")) and len(text) <= 8:
        return {"intent": "clarify", "confidence": 0.35, "slots": {"query": text}, "reason": "意图不明确，需澄清"}
    if any(w in text for w in ("怎么", "为什么", "如何", "是什么", "多少", "吗", "？", "?")):
        return {"intent": "rag_qa", "confidence": 0.5, "slots": {"query": text}, "reason": "疑问句兜底"}
    return {"intent": "chat", "confidence": 0.4, "slots": {"query": text}, "reason": "默认闲聊"}


def _from_llm(data: dict, text: str) -> dict | None:
    intent = str(data.get("intent") or "").strip()
    if intent not in registry.names():
        return None
    try:
        confidence = float(data.get("confidence", 0.7))
    except (TypeError, ValueError):
        confidence = 0.7
    return {
        "intent": intent,
        "confidence": max(0.0, min(1.0, confidence)),
        "slots": _sanitize_slots(data.get("slots"), text),
        "reason": str(data.get("reason") or "").strip() or "LLM 判定",
    }


def classify(text: str, context: str = "", history: str = "") -> IntentResult:
    started = time.perf_counter()
    text = _normalize(text)
    trace: list[dict] = []

    if not text:
        return IntentResult(intent="clarify", confidence=0.0, reason="空输入", source="rule")
    if _INJECTION.search(text):
        trace.append({"layer": "guard", "note": "疑似指令注入，已降级为普通问答"})

    fast = _rule_fast(text)
    if fast and fast["confidence"] >= 0.85:
        trace.append({"layer": "rule_fast", "intent": fast["intent"], "confidence": fast["confidence"]})
        return IntentResult(**fast, source="rule", latency_ms=_ms(started), trace=trace)

    if llm.enabled():
        system_prompt = registry.build_prompt()
        user_prompt = ""
        if context:
            user_prompt += f"对话上下文：{context[:300]}\n"
        if history:
            user_prompt += f"最近对话：{history[-600:]}\n"
        user_prompt += f"用户输入：{text}"
        for attempt in (1, 2):
            try:
                data = llm.chat_json(
                    [
                        {"role": "system", "content": system_prompt},
                        {"role": "user", "content": user_prompt},
                    ],
                    temperature=0,
                )
                parsed = _from_llm(data, text)
                if parsed:
                    trace.append(
                        {"layer": "llm", "attempt": attempt, "intent": parsed["intent"],
                         "confidence": parsed["confidence"]}
                    )
                    return IntentResult(**parsed, source="llm", model="classifier", latency_ms=_ms(started), trace=trace)
                trace.append({"layer": "llm", "attempt": attempt, "error": "invalid_intent_or_schema"})
            except Exception as exc:  # noqa: BLE001 - 结构化失败重试一次后兜底
                trace.append({"layer": "llm", "attempt": attempt, "error": str(exc)[:160]})
                logger.warning("意图 LLM 第 %s 次失败：%s", attempt, exc)

    fallback = _rule_heuristic(text)
    trace.append({"layer": "fallback", "intent": fallback["intent"]})
    return IntentResult(**fallback, source="fallback", latency_ms=_ms(started), trace=trace)


def _ms(started: float) -> int:
    return int((time.perf_counter() - started) * 1000)