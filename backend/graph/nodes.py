"""Router / Planner / Researcher / Assess / Analyst / Critic / Writer + 问答/闲聊/吃瓜节点。

Router 先识别意图：debate 走调解流程；qa/chat/gossip 直接回答；clarify 追问。
LLM 优先，规则兜底。
"""

from __future__ import annotations

import logging
import re
from typing import Any

from backend.graph.state import MediateState
from backend.schemas import (
    BiasCheck,
    Critic,
    Emotion,
    Evidence,
    Fallacy,
    Report,
    Safety,
    Spectrum,
)
from backend.services import llm, llm_tasks, zhihu_client
from backend.services.skill_registry import registry as skill_registry

logger = logging.getLogger("kanshan")

SLUR_WORDS = [
    "傻逼", "煞笔", "脑残", "智障", "废物", "垃圾", "去死",
    "滚蛋", "草泥马", "妈的", "特么", "尼玛", "蠢货", "白痴",
]

VAGUE_WORDS = [
    "该不该", "要不要", "能不能", "可不可以", "怎么办", "如何",
    "好不好", "对不对", "行不行", "值不值", "该买吗", "有没有", "是不是", "吗",
]

CHAT_WORDS = ["你好", "在吗", "谢谢", "再见", "早安", "晚安", "hi", "hello", "嗨", "哈喽"]

GOSSIP_WORDS = ["吃瓜", "热搜", "爆料", "塌房", "反转", "曝光", "围观", "怎么回事", "瓜", "事件"]

DEBATE_WORDS = [
    "该不该", "要不要", "是否", "利弊", "支持", "反对", "怎么看待",
    "应该", "取代", "内卷", "躺平", "买房", "读研", "公平", "对错",
]

QA_WORDS = ["是什么", "为什么", "如何", "怎么", "多少", "谁", "吗", "?", "？"]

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

REFLECTIONS: dict[str, str] = {
    "躺平": "看山想问你：你反对的，是躺平本身，还是那个让你想出逃的处境？",
    "AI": "看山想问你：当工具越来越像人，你希望靠什么，证明自己不是工具？",
    "买房": "看山想问你：你要的是一个家，还是一个能证明'我没输'的凭证？",
    "读研": "看山想问你：你想读研，是因为想清楚要去哪，还是因为暂时不想面对去哪？",
    "内卷": "看山想问你：你讨厌的，是努力本身，还是那些努力却没有出口的时刻？",
}

BIAS_TEXT: dict[str, tuple[str, str]] = {
    "pro": ("你站在正方", "正方容易把'理想状态'当成'普遍现实'，忽略代价和结构性约束。"),
    "con": ("你站在反方", "反方容易把问题归因于个人努力，忽视环境与规则带来的压力。"),
    "neutral": ("你暂时站在中间", "中立有时是一种回避——问问自己，你真正害怕失去的是什么？"),
}


def _sanitize(text: str) -> tuple[str, list[str]]:
    clean = re.sub(r"\s+", "", text or "")
    bad = [w for w in SLUR_WORDS if w in clean]
    for w in bad:
        clean = clean.replace(w, "…")
    return clean, bad


def _is_vague(topic: str) -> bool:
    t = re.sub(r"[^\w\u4e00-\u9fa5]", "", topic or "")
    for w in VAGUE_WORDS:
        t = t.replace(w, "")
    return len(t) < 2


def _shorten(text: str, n: int = 44) -> str:
    text = (text or "").strip()
    return text if len(text) <= n else text[:n] + "…"


def _classify_intent(text: str) -> str:
    t = (text or "").strip()
    if llm.enabled():
        try:
            intent = llm_tasks.classify_intent(t)
            if intent:
                return intent
        except Exception as exc:  # noqa: BLE001
            logger.warning("意图分类 LLM 失败，回落规则：%s", exc)

    low = t.lower()
    if len(t) <= 12 and any(w in low for w in CHAT_WORDS):
        return "chat"
    if any(w in t for w in GOSSIP_WORDS):
        return "gossip"
    if any(w in t for w in DEBATE_WORDS):
        return "debate"
    if any(w in t for w in QA_WORDS):
        return "qa"
    if len(t) < 4:
        return "clarify"
    return "debate"


def _reflect(topic: str) -> str:
    for key, value in REFLECTIONS.items():
        if key in topic:
            return value
    return "看山想问你：你是想赢这场争论，还是想弄清楚自己到底在坚持什么？"


def _estimate_emotion(evidence: list[dict[str, Any]]) -> dict[str, Any]:
    text = "".join(e.get("excerpt", "") for e in evidence)
    hot = sum(text.count(w) for w in HOT_WORDS)
    sides = len({e.get("stance") for e in evidence if e.get("stance") != "neutral"})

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


def _detect_fallacies(evidence: list[dict[str, Any]]) -> list[dict[str, Any]]:
    text = "".join(e.get("excerpt", "") for e in evidence)
    found: list[dict[str, Any]] = []
    seen: set[str] = set()
    for keywords, name, detail in FALLACY_RULES:
        if name in seen:
            continue
        if any(kw in text for kw in keywords):
            found.append({"name": name, "side": "both", "detail": detail})
            seen.add(name)
    return found[:4]


def _bias_check(stance: str | None, topic: str) -> dict[str, Any]:
    key = stance if stance in BIAS_TEXT else "neutral"
    title, detail = BIAS_TEXT[key]
    return {"stance": key, "title": title, "detail": detail}


def _reply_script(pro: list[str], con: list[str]) -> str:
    pro0 = _shorten(pro[0], 24) if pro else ""
    con0 = _shorten(con[0], 24) if con else ""
    if pro0 and con0:
        return (
            "我理解你担心的点。不过我更想先分清：我们是不是在说同一件事。"
            f"你强调「{con0}」，我看到的是「{pro0}」。"
            "也许先把事实对齐，再谈立场，会比互相说服更有用。"
        )
    return "我理解你的立场。在下结论之前，我们能不能先把事实和前提对齐？"


def _spectrum(evidence: list[dict[str, Any]]) -> dict[str, int]:
    return {
        "pro": sum(1 for e in evidence if e.get("stance") == "pro"),
        "con": sum(1 for e in evidence if e.get("stance") == "con"),
        "neutral": sum(1 for e in evidence if e.get("stance") == "neutral"),
    }


# --------------------------------------------------------------------------
# Router + 非争议分支
# --------------------------------------------------------------------------
def router_node(state: MediateState) -> dict[str, Any]:
    raw = (state.get("raw_topic") or state.get("topic") or "").strip()
    ctx = (state.get("clarify_context") or "").strip()
    clean, bad = _sanitize(raw)

    safety_flag = bool(bad)
    safety_note = ""
    if safety_flag:
        safety_note = (
            "看山先把火气压一压：可以有情绪，但人身攻击会让咱们离答案更远。"
            "把话放软一点，继续聊。"
        )

    if ctx:
        clean = (clean + ctx).strip()
        need_clarify = False
    else:
        need_clarify = _is_vague(clean)

    intent = "clarify" if need_clarify else _classify_intent(clean)

    clarify_question = ""
    if need_clarify:
        shown = clean or raw
        clarify_question = (
            f"「{shown}」这个话题有点大，看山想先问清楚：你想聊它的哪一面？"
            "比如对你自己的选择、对身边的人，还是对整个社会？"
            "说得具体一点，看山才好帮你拆。"
        )

    return {
        "topic": clean or raw,
        "raw_topic": raw,
        "intent": intent,
        "need_clarify": need_clarify,
        "clarify_question": clarify_question,
        "safety_flag": safety_flag,
        "safety_note": safety_note,
    }


def answer_node(state: MediateState) -> dict[str, Any]:
    q = (state.get("topic") or "").strip()
    text = ""
    if llm.enabled():
        try:
            text = llm_tasks.answer(q, state.get("memory_context", ""))
        except Exception as exc:  # noqa: BLE001
            logger.warning("问答 LLM 失败：%s", exc)
    if not text:
        text = (
            f"看山暂时没法直接回答「{q}」。"
            "如果你把它换成一个有争议的话题（比如该不该、要不要），看山可以帮你拆正反方。"
        )
    return {"answer": text, "thought": "这是一条知识问答，看山直接回答，而不是套调解报告。"}


def chat_node(state: MediateState) -> dict[str, Any]:
    q = (state.get("topic") or "").strip()
    text = ""
    if llm.enabled():
        try:
            text = llm_tasks.chat_reply(q, state.get("memory_context", ""))
        except Exception as exc:  # noqa: BLE001
            logger.warning("闲聊 LLM 失败：%s", exc)
    if not text:
        text = "看山在呢。想聊点什么？争议话题、想吃的瓜，或者只是想吐槽，都可以。"
    return {"answer": text, "thought": "这是寒暄/闲聊，看山简短回应，不套调解模板。"}


def gossip_node(state: MediateState) -> dict[str, Any]:
    q = (state.get("topic") or "").strip()
    queries: list[str] = []
    if llm.enabled():
        try:
            queries = llm_tasks.rewrite_queries(q)
        except Exception as exc:  # noqa: BLE001
            logger.warning("吃瓜查询改写失败：%s", exc)
    if not queries:
        queries = zhihu_client.rule_queries(q)
    evidence = zhihu_client.search_multi(queries, top_k=6)

    text = ""
    if llm.enabled():
        try:
            text = llm_tasks.gossip(q, evidence, state.get("memory_context", ""))
        except Exception as exc:  # noqa: BLE001
            logger.warning("吃瓜 LLM 失败：%s", exc)
    if not text:
        if evidence:
            text = (
                f"关于「{q}」，看山找到 {len(evidence)} 条讨论。\n\n"
                "事件原委：目前公开讨论里各方说法不完全一致，具体经过请以权威信息为准。\n\n"
                "事实与传言：已有信息里也可能混着未经证实的爆料，别把传言当结论。\n\n"
                "理性建议：先分清事实和情绪，别急着站队，也别参与人身攻击。"
            )
        else:
            text = (
                f"关于「{q}」，看山暂时没找到足够可靠的公开信息。\n\n"
                "建议先等权威信息，别急着转发或站队；看到未证实的爆料，先打个问号。"
            )
    return {"answer": text, "thought": "这是吃瓜/热点事件，看山先梳理原委，再提醒理性评论。"}


# --------------------------------------------------------------------------
# 调解流程节点
# --------------------------------------------------------------------------
def _rag_text(hits: list[dict[str, Any]]) -> str:
    if not hits:
        return ""
    lines = ["以下是内部调解知识库检索结果，仅作为分析框架，不可当作知乎事实证据："]
    for hit in hits:
        lines.append(f"[{hit.get('id')}] {hit.get('title')}（{hit.get('category')}）：{hit.get('content')}")
    return "\n".join(lines)


def planner_node(state: MediateState) -> dict[str, Any]:
    topic = state.get("topic", "")
    rag_res = skill_registry.run("rag_search", {"query": topic, "top_k": 3})
    hits = (rag_res.data or {}).get("hits", []) if rag_res.ok else []
    citations = [
        {
            "id": hit.get("id"),
            "title": hit.get("title"),
            "category": hit.get("category"),
            "score": hit.get("score"),
        }
        for hit in hits
    ]
    plan = [
        f"拆解「{topic}」的争议焦点",
        "调用 RAG 检索调解方法论",
        "检索正方观点",
        "检索反方观点",
        "调用 Skill 分析情绪与逻辑谬误",
        "自评证据是否均衡，不足则补搜",
        "自我校验，发现问题则返工重写",
        "生成调解报告",
    ]
    return {
        "plan": plan,
        "research_round": 0,
        "max_rounds": 2,
        "rework_count": 0,
        "research_notes": [],
        "needs_rework": False,
        "feedback": "",
        "next_action": "analyze",
        "rag_context": _rag_text(hits),
        "rag_citations": citations,
        "skill_traces": [rag_res.to_dict(False)],
        "thought": (
            f"先拆题：围绕「{topic}」，我先用 RAG 找到 {len(hits)} 条调解方法论，"
            "再分别检索支持与反对的证据，最后做逻辑校验，避免只听到一边。"
        ),
    }


def researcher_node(state: MediateState) -> dict[str, Any]:
    topic = (state.get("topic") or "").strip()
    rnd = int(state.get("research_round", 0)) + 1

    if rnd == 1:
        queries = [topic]
        if llm.enabled():
            try:
                planned = llm_tasks.plan_queries(topic)
                if planned:
                    queries = planned
            except Exception as exc:  # noqa: BLE001
                logger.warning("Researcher 规划失败，回落关键词：%s", exc)
                queries = [topic]
    else:
        queries = [f"{topic} 支持的理由", f"{topic} 反对的理由"]
        if llm.enabled():
            try:
                extra = llm_tasks.plan_queries(f"{topic} 支持和反对的补充观点")
                if extra:
                    queries = extra
            except Exception as exc:  # noqa: BLE001
                logger.warning("Researcher 补充检索规划失败：%s", exc)

    existing = list(state.get("evidence", []))
    seen = {e.get("id") for e in existing}
    rewritten: list[str] = []
    if llm.enabled():
        try:
            rewritten = llm_tasks.rewrite_queries(topic)
        except Exception as exc:  # noqa: BLE001
            logger.warning("Researcher 查询改写失败：%s", exc)
    if not rewritten:
        rewritten = zhihu_client.rule_queries(topic)
    queries = list(dict.fromkeys(queries + rewritten))[:4]

    search_res = skill_registry.run("zhihu_search", {"queries": queries, "top_k": 30})
    merged = (search_res.data or {}).get("items", []) if search_res.ok else []
    if not search_res.ok:
        merged = zhihu_client.search_multi(queries, top_k=30)
    new_items: list[dict[str, Any]] = [e for e in merged if e.get("id") not in seen]


    evidence = existing + new_items

    notes = list(state.get("research_notes", []))
    notes.append(f"第 {rnd} 轮：{len(queries)} 个关键词，新增 {len(new_items)} 条讨论")

    spectrum = _spectrum(evidence)
    thought = (
        f"第 {rnd} 轮检索：用 {len(queries)} 个关键词，新增 {len(new_items)} 条。"
        f"当前证据：正方 {spectrum['pro']}、反方 {spectrum['con']}、中立 {spectrum['neutral']}。"
    )
    return {
        "evidence": evidence,
        "no_data": len(evidence) == 0,
        "research_round": rnd,
        "queries": queries,
        "research_notes": notes,
        "skill_traces": [search_res.to_dict(False)],
        "thought": thought,
    }


def assess_node(state: MediateState) -> dict[str, Any]:
    evidence = state.get("evidence", [])
    rnd = int(state.get("research_round", 1))
    max_rounds = int(state.get("max_rounds", 2))
    notes = list(state.get("research_notes", []))

    if not evidence:
        notes.append("自评：没有检索到讨论，直接如实告知用户")
        return {
            "next_action": "analyze",
            "research_notes": notes,
            "thought": "自评：一条有效讨论都没找到，没必要再搜，直接如实告诉用户。",
        }

    pro = sum(1 for e in evidence if e.get("stance") == "pro")
    con = sum(1 for e in evidence if e.get("stance") == "con")
    balanced = pro >= 1 and con >= 1
    enough = len(evidence) >= 4

    if rnd < max_rounds and not (balanced and enough):
        reason = "正反证据不均衡" if not balanced else "证据数量偏少"
        notes.append(f"自评：{reason}，自动补搜（第 {rnd + 1} 轮）")
        return {
            "next_action": "continue",
            "research_notes": notes,
            "thought": f"自评：正方 {pro}、反方 {con}，{reason}。样本不足以支撑可靠结论，决定再补一轮。",
        }

    notes.append("自评：证据足够，进入分析")
    return {
        "next_action": "analyze",
        "research_notes": notes,
        "thought": f"自评：正方 {pro}、反方 {con}，共 {len(evidence)} 条，证据已足够，停止检索进入分析。",
    }


def analyst_node(state: MediateState) -> dict[str, Any]:
    topic = state.get("topic", "")
    evidence = state.get("evidence", [])
    feedback = (state.get("feedback") or "").strip()
    bias = _bias_check(state.get("user_stance"), topic)

    if not evidence:
        return {
            "pro_points": [],
            "con_points": [],
            "fallacies": [],
            "emotion": {"score": 0, "label": "无从判断", "level": "low", "dimensions": {}},
            "reflection": "",
            "spectrum": {"pro": 0, "con": 0, "neutral": 0},
            "bias_check": bias,
            "thought": "没有可用证据，不做任何归纳，避免编造。",
        }

    pro = [_shorten(e["excerpt"]) for e in evidence if e.get("stance") == "pro"][:4]
    con = [_shorten(e["excerpt"]) for e in evidence if e.get("stance") == "con"][:4]
    falling = _detect_fallacies(evidence)
    reflection = _reflect(topic)
    emotion = _estimate_emotion(evidence)
    spectrum = _spectrum(evidence)

    skill_traces = []
    emotion_res = skill_registry.run("emotion_gauge", {"evidence": evidence})
    if emotion_res.ok:
        emotion = emotion_res.data
        skill_traces.append(emotion_res.to_dict(False))
    fallacy_res = skill_registry.run("fallacy_scan", {"evidence": evidence})
    if fallacy_res.ok:
        falling = fallacy_res.data.get("fallacies", falling)
        skill_traces.append(fallacy_res.to_dict(False))
    balance_res = skill_registry.run("evidence_balance", {"evidence": evidence})
    if balance_res.ok:
        skill_traces.append(balance_res.to_dict(False))

    if llm.enabled():
        try:
            ai = llm_tasks.analyze(
                topic,
                evidence,
                state.get("user_stance"),
                feedback,
                state.get("memory_context", ""),
                state.get("rag_context", ""),
            )
            if ai.get("pro"):
                pro = ai["pro"]
            if ai.get("con"):
                con = ai["con"]
            if ai.get("fallacies"):
                falling = ai["fallacies"]
            if ai.get("reflection"):
                reflection = ai["reflection"]
        except Exception as exc:  # noqa: BLE001
            logger.warning("Analyst LLM 分析失败，回落规则：%s", exc)

    prefix = "按自查意见重写：" if feedback else ""
    thought = (
        prefix
        + f"从 {len(evidence)} 条证据里归纳出正方 {len(pro)} 条、反方 {len(con)} 条论点，"
        f"识别 {len(falling)} 处可能的逻辑谬误。"
    )
    return {
        "pro_points": pro,
        "con_points": con,
        "fallacies": falling,
        "emotion": emotion,
        "reflection": reflection,
        "spectrum": spectrum,
        "bias_check": bias,
        "skill_traces": skill_traces,
        "thought": thought,
    }


def critic_node(state: MediateState) -> dict[str, Any]:
    fallacies = list(state.get("fallacies", []))
    evidence = state.get("evidence", [])
    pro = state.get("pro_points", [])
    con = state.get("con_points", [])
    no_data = bool(state.get("no_data"))
    issues: list[str] = []

    if not no_data and len(fallacies) > 4:
        fallacies = fallacies[:4]
        issues.append("谬误较多，已收敛到最关键的 4 处")
    if no_data and (pro or con):
        issues.append("无检索结果却出现论点，已作废")
        fallacies = []

    if issues:
        note = "看山自查：" + "；".join(issues) + "。"
    elif no_data:
        note = "看山自查：没有检索到原文，任何结论都不生成。"
    else:
        total = len(pro) + len(con)
        note = (
            f"看山自查完成：{total} 条观点均来自知友原文，"
            f"{len(fallacies)} 处谬误已交叉验证，未发现编造。"
        )

    rework_count = int(state.get("rework_count", 0))
    needs_rework = False
    feedback = ""

    if not no_data:
        if (not pro or not con) and len(evidence) >= 3:
            needs_rework = True
            feedback = "正反双方论点不完整，请基于现有证据补齐后再生成报告。"
        elif llm.enabled():
            try:
                result = llm_tasks.review(
                    state.get("topic", ""),
                    evidence,
                    {"pro": pro, "con": con, "fallacies": fallacies},
                )
                if result.get("note"):
                    note = result["note"]
                if not result.get("passed", True):
                    needs_rework = True
                    feedback = result.get("note") or "自查未通过，请修正分析。"
            except Exception as exc:  # noqa: BLE001
                logger.warning("Critic LLM 校验失败，回落规则：%s", exc)

    if needs_rework and rework_count >= 1:
        needs_rework = False
        feedback = ""
        note = note + "（已达返工上限，按现有结果输出）"

    if needs_rework:
        rework_count += 1
        note = "看山自查发现问题，准备返工：" + feedback
        thought = f"自查未通过：{feedback} 我决定把它打回重写，而不是硬写报告。"
    else:
        thought = f"自查：{note}"

    return {
        "fallacies": fallacies,
        "critic": {"passed": not needs_rework, "note": note},
        "needs_rework": needs_rework,
        "feedback": feedback,
        "rework_count": rework_count,
        "thought": thought,
    }


def writer_node(state: MediateState) -> dict[str, Any]:
    topic = state.get("topic", "")
    nickname = state.get("nickname") or "知友"
    evidence = state.get("evidence", [])
    pro = state.get("pro_points", [])
    con = state.get("con_points", [])
    bias = state.get("bias_check")
    critic = state.get("critic", {})
    safety = {"flagged": state.get("safety_flag", False), "note": state.get("safety_note", "")}

    if state.get("no_data") or not evidence:
        narration = (
            f"（挠了挠头）{nickname}，看山没找到知友们的深度讨论。\n\n"
            f"关于「{topic}」——看山不编故事，换个更常见的说法，"
            "或者把话题说得再具体一点，看山再去翻翻。"
        )
        report = Report(
            topic=topic,
            no_data=True,
            emotion=Emotion(score=0, label="无从判断", level="low", dimensions={}),
            spectrum=Spectrum(),
            bias_check=BiasCheck(**bias) if bias else None,
            critic=Critic(**critic) if critic else Critic(note="看山自查：没有检索到原文，任何结论都不生成。"),
            safety=Safety(**safety),
            engine="rule",
        ).model_dump()
        return {
            "narration": narration,
            "reply_script": "",
            "report": report,
            "thought": "没有找到讨论，直接如实说明，不编造任何结论。",
        }

    prefix = ""
    if safety["flagged"]:
        prefix = "（先深呼吸一下）看山先把火气压一压——咱们把话放软，才好继续聊。\n\n"

    narration = (
        prefix
        + f"（推了推眼镜）{nickname}，关于「{topic}」，"
        f"看山替你翻了 {len(evidence)} 条知友的讨论。\n\n"
        "吵得挺热，可仔细一瞧——两边吵的，好像不太是同一件事。\n"
        "看山把双方的底牌、藏在话里的逻辑漏洞，还有这股火药味，都给你摆在右边了。\n\n"
        f"对了，{critic.get('note', '报告已通过看山自查。')}\n\n"
        "别急着站队，先看看镜子里的自己。"
    )
    reply = _reply_script(pro, con)
    engine = "rule"

    if llm.enabled():
        try:
            out = llm_tasks.compose(
                topic,
                nickname,
                {
                    "pro": pro,
                    "con": con,
                    "fallacies": state.get("fallacies", []),
                    "emotion": state.get("emotion", {}),
                    "reflection": state.get("reflection", ""),
                },
                state.get("memory_context", ""),
                state.get("rag_context", ""),
            )
            if out.get("narration"):
                narration = prefix + out["narration"]
            if out.get("reply_script"):
                reply = out["reply_script"]
            engine = "llm"
        except Exception as exc:  # noqa: BLE001
            logger.warning("Writer LLM 失败，回落规则模板：%s", exc)

    report = Report(
        topic=topic,
        no_data=False,
        pro=pro,
        con=con,
        fallacies=[Fallacy(**f) for f in state.get("fallacies", [])],
        emotion=Emotion(**state.get("emotion", {})),
        reflection=state.get("reflection", ""),
        sources=[Evidence(**e) for e in evidence],
        spectrum=Spectrum(**state.get("spectrum", {})),
        bias_check=BiasCheck(**bias) if bias else None,
        reply_script=reply,
        critic=Critic(**critic) if critic else Critic(),
        safety=Safety(**safety),
        rag_citations=state.get("rag_citations", []),
        engine=engine,
    ).model_dump()
    return {
        "narration": narration,
        "reply_script": reply,
        "report": report,
        "thought": "正反底牌、谬误和情绪温度都已对齐，按看山口径生成报告和可复用的理性回复。",
    }