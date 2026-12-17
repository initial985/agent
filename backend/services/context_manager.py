"""局部 + 全局双层上下文压缩。

- 局部压缩（LocalCompressor）：作用于单会话 working set（历史消息 / 工具结果 / 证据）。
  按内容类型分级压缩：闲聊可强压、结果保留结构、证据与工具提炼要点，产出结构化 ContextDigest。
- 全局压缩（GlobalCompressor）：作用于长期记忆 turns，保守维护——只淘汰纯闲聊，
  含话题/立场/报告的关键轮次优先保留，关键信息不做改写。

安全：压缩以「整轮」为单位，保证 assistant.tool_calls 与其 tool 结果成对保留/成对删除。
"""

from __future__ import annotations

import json
import re
import time
from dataclasses import dataclass, field
from typing import Any

from pydantic import BaseModel, Field

from backend import config
from backend.services import token_budget


class Fact(BaseModel):
    text: str
    source: str = ""
    confidence: float = 0.0


class ToolObservation(BaseModel):
    tool: str
    status: str = ""
    summary: str = ""


class ContextDigest(BaseModel):
    """局部压缩的结构化产物：既压缩又保结构，便于后续精准回填。"""

    chitchat_gist: str = ""
    key_facts: list[Fact] = Field(default_factory=list)
    user_stance: str = ""
    stance_history: list[dict] = Field(default_factory=list)
    decisions: list[str] = Field(default_factory=list)
    tool_observations: list[ToolObservation] = Field(default_factory=list)
    citations: list[dict] = Field(default_factory=list)
    open_questions: list[str] = Field(default_factory=list)


@dataclass
class FitResult:
    messages: list[dict[str, Any]]
    digest: dict[str, Any] = field(default_factory=dict)
    before_tokens: int = 0
    after_tokens: int = 0
    compressed: bool = False


_STATS = {"local_compressed": 0, "tokens_saved": 0, "global_trimmed": 0}

_CHITCHAT_WORDS = (
    "你好", "您好", "谢谢", "多谢", "哈哈", "呵呵", "嘿嘿", "在吗", "早安", "晚安",
    "无聊", "好累", "开心", "难过", "嗯嗯", "收到", "好的", "加油", "辛苦了",
)
_SALIENT_WORDS = (
    "记住", "记得", "我叫", "我是", "我喜欢", "我要", "我的", "结论", "因为", "所以",
    "http", "%", "必须", "一定", "已经", "确认",
)


def _is_chitchat(text: str) -> bool:
    t = (text or "").strip()
    return len(t) <= 40 and any(word in t for word in _CHITCHAT_WORDS)


def _detect_stance(text: str) -> str:
    if any(word in text for word in ("支持", "赞成", "同意", "站正", "挺")):
        return "pro"
    if any(word in text for word in ("反对", "不赞成", "不认同", "站反")):
        return "con"
    if "中立" in text:
        return "neutral"
    return ""


def _salient_sentences(text: str) -> list[str]:
    out: list[str] = []
    for sent in re.split(r"[。！？!?\n]", text or ""):
        s = sent.strip()
        if not s:
            continue
        if any(ch.isdigit() for ch in s) or any(word in s for word in _SALIENT_WORDS):
            out.append(s[:80])
    return out[:3]


def _split_turns(body: list[dict[str, Any]]) -> list[list[dict[str, Any]]]:
    """以 user 消息为界切分为整轮；每轮内 assistant.tool_calls 与 tool 结果保持配对。"""
    turns: list[list[dict[str, Any]]] = []
    current: list[dict[str, Any]] = []
    for msg in body:
        if msg.get("role") == "user" and current:
            turns.append(current)
            current = [msg]
        else:
            current.append(msg)
    if current:
        turns.append(current)
    return turns


def _compact_tool_content(content: str, limit: int) -> str:
    s = content or ""
    if len(s) <= limit:
        return s
    head = s[: limit // 2]
    tail = s[-(limit // 2):]
    return f"{head}\n…[中间省略 {len(s) - limit} 字]…\n{tail}"


def _digest_from_turns(turns: list[list[dict[str, Any]]]) -> dict[str, Any]:
    chitchat: list[str] = []
    facts: list[dict[str, Any]] = []
    stance = ""
    stance_history: list[dict[str, Any]] = []
    decisions: list[str] = []
    observations: list[dict[str, Any]] = []
    questions: list[str] = []
    now = time.strftime("%Y-%m-%d %H:%M:%S")

    for turn in turns:
        id_to_name: dict[str, str] = {}
        for msg in turn:
            if msg.get("role") == "assistant" and msg.get("tool_calls"):
                for tc in msg["tool_calls"]:
                    id_to_name[tc.get("id")] = (tc.get("function") or {}).get("name", "tool")
        for msg in turn:
            role = msg.get("role")
            content = str(msg.get("content") or "").strip()
            if role == "user":
                if _is_chitchat(content):
                    chitchat.append(content[:40])
                    continue
                found = _detect_stance(content)
                if found:
                    stance = found
                    stance_history.append({"stance": found, "ts": now})
                for sent in _salient_sentences(content):
                    if all(f["text"] != sent for f in facts):
                        facts.append({"text": sent, "source": "user", "confidence": 0.6})
                if content.endswith(("?", "？")):
                    questions.append(content[:60])
            elif role == "assistant" and not msg.get("tool_calls"):
                if any(word in content for word in ("结论", "决定", "建议", "因此", "综上")):
                    decisions.append(content[:80])
            elif role == "tool":
                name = id_to_name.get(msg.get("tool_call_id"), "tool")
                status = "ok"
                try:
                    data = json.loads(content)
                    if isinstance(data, dict):
                        if data.get("ok") is False:
                            status = "failed"
                        elif data.get("status"):
                            status = str(data["status"])
                except Exception:  # noqa: BLE001 - 非 JSON 工具输出
                    pass
                observations.append({"tool": name, "status": status, "summary": content[:120]})

    return ContextDigest(
        chitchat_gist="；".join(chitchat[-3:]),
        key_facts=facts[:8],
        user_stance=stance,
        stance_history=stance_history[-5:],
        decisions=decisions[:5],
        tool_observations=observations[:8],
        open_questions=questions[:5],
    ).model_dump()


def _render_digest(digest: dict[str, Any]) -> str:
    if not digest:
        return ""
    lines = ["【更早对话的压缩摘要（仅供参考，可能省略细节）】"]
    if digest.get("chitchat_gist"):
        lines.append(f"- 闲聊概要：{digest['chitchat_gist']}")
    if digest.get("user_stance"):
        lines.append(f"- 用户立场：{digest['user_stance']}")
    if digest.get("key_facts"):
        facts = "；".join(f["text"] for f in digest["key_facts"])
        lines.append(f"- 关键事实：{facts}")
    if digest.get("decisions"):
        lines.append("- 已确认结论：" + "；".join(digest["decisions"]))
    if digest.get("tool_observations"):
        obs = "；".join(f"[{o['tool']}] {o['status']}: {o['summary']}" for o in digest["tool_observations"])
        lines.append(f"- 工具观察：{obs}")
    if digest.get("open_questions"):
        lines.append("- 待解决问题：" + "；".join(digest["open_questions"]))
    return "\n".join(lines)


def fit_messages(
    messages: list[dict[str, Any]],
    *,
    budget_tokens: int,
    keep_recent_turns: int,
) -> FitResult:
    """估算并压缩；仅在超过预算时按「整轮」压缩更早对话，保留最近若干轮原文。"""
    msgs = list(messages or [])
    before = token_budget.estimate_messages_tokens(msgs)
    if before <= budget_tokens or not msgs:
        return FitResult(msgs, {}, before, before, False)

    system_msgs = [m for m in msgs if m.get("role") == "system"]
    body = [m for m in msgs if m.get("role") != "system"]
    turns = _split_turns(body)
    if len(turns) <= keep_recent_turns:
        compacted = [
            {**m, "content": _compact_tool_content(str(m.get("content") or ""), config.CONTEXT_TOOL_SUMMARY_CHARS)}
            if m.get("role") == "tool"
            else m
            for m in body
        ]
        new_msgs = system_msgs + compacted
        after = token_budget.estimate_messages_tokens(new_msgs)
        if after < before:
            _STATS["local_compressed"] += 1
            _STATS["tokens_saved"] += before - after
        return FitResult(new_msgs, {}, before, after, after < before)

    old_turns = turns[:-keep_recent_turns]
    recent_turns = turns[-keep_recent_turns:]
    digest = _digest_from_turns(old_turns)
    recent_msgs = [m for turn in recent_turns for m in turn]

    system_text = "\n\n".join(str(m.get("content") or "") for m in system_msgs)
    digest_text = _render_digest(digest)
    new_system = {"role": "system", "content": system_text + (("\n\n" + digest_text) if digest_text else "")}
    new_msgs = [new_system] + recent_msgs
    after = token_budget.estimate_messages_tokens(new_msgs)
    if after >= before:
        # 摘要开销不划算（被压内容太小）：回退为仅压缩工具结果；仍不省则返回原文
        compacted = [
            {**m, "content": _compact_tool_content(str(m.get("content") or ""), config.CONTEXT_TOOL_SUMMARY_CHARS)}
            if m.get("role") == "tool"
            else m
            for m in body
        ]
        fallback_msgs = system_msgs + compacted
        fb_after = token_budget.estimate_messages_tokens(fallback_msgs)
        if fb_after < before:
            _STATS["local_compressed"] += 1
            _STATS["tokens_saved"] += before - fb_after
            return FitResult(fallback_msgs, {}, before, fb_after, True)
        return FitResult(msgs, {}, before, before, False)
    _STATS["local_compressed"] += 1
    _STATS["tokens_saved"] += before - after
    return FitResult(new_msgs, digest, before, after, True)


def fit_for_llm(messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """think_agent 调用前使用：按配置预算压缩一份「发送副本」，不修改原始 messages。"""
    if not config.CONTEXT_COMPRESS_ENABLED:
        return list(messages)
    budget = int(config.LLM_MAX_CONTEXT * config.CONTEXT_TRIGGER_RATIO)
    return fit_messages(
        messages,
        budget_tokens=budget,
        keep_recent_turns=config.CONTEXT_KEEP_RECENT_TURNS,
    ).messages


def _is_key_turn(turn: dict[str, Any]) -> bool:
    return bool(turn.get("topic") or turn.get("stance") or turn.get("report"))


def maintain_global_turns(turns: list[dict[str, Any]], max_turns: int | None = None) -> list[dict[str, Any]]:
    """全局压缩：优先淘汰纯闲聊的旧轮次，保留含话题/立场/报告的关键轮次。"""
    max_turns = config.GLOBAL_MAX_TURNS if max_turns is None else max_turns
    items = list(turns or [])
    if len(items) <= max_turns:
        return items
    overflow = len(items) - max_turns
    drop: set[int] = set()
    for idx, turn in enumerate(items):
        if len(drop) >= overflow:
            break
        if isinstance(turn, dict) and not _is_key_turn(turn):
            drop.add(idx)
    if len(drop) < overflow:
        for idx in range(len(items)):
            if len(drop) >= overflow:
                break
            drop.add(idx)
    kept = [turn for idx, turn in enumerate(items) if idx not in drop]
    _STATS["global_trimmed"] += len(drop)
    return kept


def stats() -> dict[str, Any]:
    return dict(_STATS)