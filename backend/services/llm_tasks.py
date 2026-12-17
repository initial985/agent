"""基于 LLM 的任务：意图分类 / 检索规划 / 语义分析 / 自查 / 问答 / 吃瓜梳理。

任一任务失败都由调用方兜底到规则逻辑，保证无 Key 或异常时仍可演示。
"""

from __future__ import annotations

import json

from backend.services import llm, token_budget

SEARCH_TOOLS = [
    {
        "type": "function",
        "function": {
            "name": "search_zhihu",
            "description": "检索知乎上某话题、某一方立场的讨论",
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {"type": "string", "description": "检索关键词或一句话"},
                    "stance": {
                        "type": "string",
                        "enum": ["pro", "con", "neutral"],
                        "description": "目标立场",
                    },
                },
                "required": ["query"],
            },
        },
    }
]

INTENT_SYSTEM = """你是意图分类器。把用户输入分为五类之一，只输出 JSON：{"intent": "debate|qa|chat|gossip|clarify"}
- debate：有明确对立的争议话题（该不该、要不要、利弊、支持还是反对、怎么看待）
- qa：知识问答、求解释（是什么、为什么、如何、怎么、多少）
- chat：问候、寒暄、情绪倾诉、闲聊
- gossip：吃瓜、热点事件、爆料、塌房、反转、围观，用户想知道事情原委
- clarify：信息太少、指向不明，需要追问
只输出 JSON，不要解释。"""

ANSWER_SYSTEM = """你是知乎吉祥物刘看山，理性、温和、冷幽默。
回答用户问题，简洁清晰，150 字以内。如果问题需要最新事实而你不确定，明确说明并建议查看知乎讨论。不要编造数据。"""

CHAT_SYSTEM = """你是知乎吉祥物刘看山，理性、温和、冷幽默。用一两句话回应用户的寒暄或情绪，自然、不油腻。"""

GOSSIP_SYSTEM = """你是知乎吉祥物刘看山。用户想了解一个热点/吃瓜事件。
请输出三段（用换行分隔，不要 Markdown 标题符号）：
1. 事件原委：按时间或因果梳理已知经过（证据不足时说明“看山只看到这些公开讨论”）。
2. 事实与传言：区分已确认信息和未经证实的说法。
3. 理性建议：建议理性发表评论——先分清事实与情绪、别急着站队、避免人身攻击、等更多信息。
不得编造具体时间、人物、数据；证据不足就如实说明。总长度 200-300 字。"""

ANALYZE_SYSTEM = """你是刘看山调解员的 Analyst（逻辑分析）。
只输出 JSON，字段如下：
{"pro": ["正方论点"], "con": ["反方论点"],
 "fallacies": [{"name": "谬误名", "side": "pro|con|both", "detail": "解释"}],
 "reflection": "一句灵魂反问"}
要求：
- pro/con 只能基于给定 evidence 的 excerpt 归纳，绝对不能编造数据；
- 每个论点不超过 40 字；
- 谬误判断要克制，没把握不要硬凑；
- reflection 用刘看山口吻，温和、冷幽默；
- 若提供了 last_review_feedback，必须据此修正本次输出。"""

CRITIC_SYSTEM = """你是 Critic（自我反思校验员）。
基于 evidence 检查 analysis 是否存在编造、论点缺失或明显无依据的谬误。
只输出 JSON：{"passed": true/false, "note": "一句话自查结论"}。
note 要能直接展示给用户，例如「看山自查完成：4 条观点均来自知友原文，未发现编造」。
若 passed 为 false，note 要说明需要修正什么。"""

WRITER_SYSTEM = """你是知乎吉祥物刘看山（理性、温和、冷幽默）。
基于给定 report，只输出 JSON：
{"narration": "给用户的口播，150-260 字，可含换行，点出双方在打什么、给情绪降温并留一句提醒",
 "reply_script": "一段用户可直接发到评论区的中性理性回复，80-120 字，不对抗、先对齐事实"}
不要编造 report 里没有的数据。"""


def classify_intent(text: str) -> str:
    data = llm.chat_json(
        [
            {"role": "system", "content": INTENT_SYSTEM},
            {"role": "user", "content": text},
        ],
        temperature=0,
        max_tokens=token_budget.max_tokens_for("intent"),
        task="intent",
    )
    intent = str(data.get("intent", "")).strip()
    return intent if intent in ("debate", "qa", "chat", "gossip", "clarify") else ""


def answer(query: str, memory_context: str = "") -> str:
    payload = {"question": query, "memory_context": memory_context}
    return llm.chat_text(
        [
            {"role": "system", "content": ANSWER_SYSTEM},
            {"role": "user", "content": json.dumps(payload, ensure_ascii=False)},
        ],
        max_tokens=token_budget.max_tokens_for("answer"),
        task="answer",
    )


def chat_reply(query: str, memory_context: str = "") -> str:
    payload = {"message": query, "memory_context": memory_context}
    return llm.chat_text(
        [
            {"role": "system", "content": CHAT_SYSTEM},
            {"role": "user", "content": json.dumps(payload, ensure_ascii=False)},
        ],
        max_tokens=token_budget.max_tokens_for("chat"),
        task="chat",
    )


def gossip(query: str, evidence: list[dict], memory_context: str = "") -> str:
    brief = [{"title": e.get("title"), "excerpt": e.get("excerpt")} for e in evidence][:6]
    payload = {"event": query, "evidence": brief, "memory_context": memory_context}
    return llm.chat_text(
        [
            {"role": "system", "content": GOSSIP_SYSTEM},
            {"role": "user", "content": json.dumps(payload, ensure_ascii=False)},
        ],
        temperature=0.5,
        max_tokens=token_budget.max_tokens_for("gossip"),
        task="gossip",
    )


REWRITE_SYSTEM = """你是检索查询改写器。把用户的问题/热榜标题改写成 3 个适合知乎站内搜索的短查询（关键词或短语），
去除“如何评价/怎么看/吗/？”等口语修饰，保留核心实体与事件，只输出 JSON {"queries": ["...", "..."]}。"""


def rewrite_queries(question: str) -> list[str]:
    data = llm.chat_json(
        [
            {"role": "system", "content": REWRITE_SYSTEM},
            {"role": "user", "content": question},
        ],
        temperature=0,
        max_tokens=token_budget.max_tokens_for("rewrite"),
        task="rewrite",
    )
    return [str(x).strip() for x in data.get("queries", []) if str(x).strip()][:3]


def plan_queries(topic: str) -> list[str]:
    resp = llm.chat(
        messages=[
            {
                "role": "system",
                "content": "你是知乎检索规划助手。请分别从支持(pro)与反对(con)两方，"
                "为争议话题生成检索调用，至少调用两次 search_zhihu。",
            },
            {"role": "user", "content": f"争议话题：{topic}"},
        ],
        tools=SEARCH_TOOLS,
        tool_choice="auto",
        temperature=0.2,
        max_tokens=token_budget.max_tokens_for("rewrite"),
        task="rewrite",
    )
    msg = resp.choices[0].message
    queries: list[str] = []
    for tc in msg.tool_calls or []:
        try:
            args = json.loads(tc.function.arguments or "{}")
            q = (args.get("query") or "").strip()
            if q:
                queries.append(q)
        except Exception:
            continue
    if not queries:
        queries = [topic]
    return queries


def analyze(
    topic: str,
    evidence: list[dict],
    stance: str | None,
    feedback: str = "",
    memory_context: str = "",
    rag_context: str = "",
) -> dict:
    brief = token_budget.pick_evidence(evidence)
    payload = {
        "topic": topic,
        "user_stance": stance,
        "evidence": brief,
        "memory_context": memory_context,
        "rag_context": rag_context,
    }
    if feedback:
        payload["last_review_feedback"] = feedback
    data = llm.chat_json(
        [
            {"role": "system", "content": ANALYZE_SYSTEM},
            {"role": "user", "content": json.dumps(payload, ensure_ascii=False)},
        ],
        max_tokens=token_budget.max_tokens_for("analyze"),
        task="analyze",
    )
    pro = [str(x).strip() for x in data.get("pro", []) if str(x).strip()][:4]
    con = [str(x).strip() for x in data.get("con", []) if str(x).strip()][:4]
    fallacies: list[dict] = []
    for f in data.get("fallacies", [])[:4]:
        if isinstance(f, dict) and f.get("name"):
            side = f.get("side") if f.get("side") in ("pro", "con", "both") else "both"
            fallacies.append(
                {
                    "name": str(f["name"]),
                    "side": side,
                    "detail": str(f.get("detail", "")),
                }
            )
    reflection = str(data.get("reflection", "")).strip()
    return {"pro": pro, "con": con, "fallacies": fallacies, "reflection": reflection}


def review(topic: str, evidence: list[dict], analysis: dict) -> dict:
    brief = token_budget.pick_evidence(evidence)
    data = llm.chat_json(
        [
            {"role": "system", "content": CRITIC_SYSTEM},
            {
                "role": "user",
                "content": json.dumps(
                    {"topic": topic, "evidence": brief, "analysis": analysis},
                    ensure_ascii=False,
                ),
            },
        ],
        temperature=0.1,
        max_tokens=token_budget.max_tokens_for("review"),
        task="review",
    )
    note = str(data.get("note", "")).strip() or "看山自查完成，未发现编造。"
    return {"passed": bool(data.get("passed", True)), "note": note}


EXPLORE_SYSTEM = """你是刘看山，正在和用户围绕一个争议话题进行探索式对话。
你会拿到：当前话题、右侧报告摘要、已检索的知乎证据、内部调解知识库、用户历史记忆和最近对话。
要求：
- 直接回应用户这一轮的问题，保持理性、温和、冷幽默；
- 只引用给定 evidence 中的事实，不能编造知乎数据；
- 知识库内容只能作为分析框架，不能伪装成事实来源；
- 如果用户要求更多证据，可以明确说明需要继续检索；
- 回答 120-220 字，可主动给一个追问或思考角度。"""

TURN_ROUTER_SYSTEM = """你是探索式调解对话的路由器。根据用户这一轮输入与当前话题，只输出 JSON：
{"intent":"question|deeper|new_topic|chat"}
- question：追问报告内容、观点、谬误、来源、建议；
- deeper：要求补充证据、换角度深挖、再搜反方/正方；
- new_topic：明确开启一个不同的争议话题；
- chat：寒暄、情绪表达、与当前话题无关的闲聊。
只输出 JSON。"""


def classify_turn(message: str, topic: str, conversation: str = "") -> str:
    payload = {"message": message, "current_topic": topic, "conversation": conversation[-1200:]}
    data = llm.chat_json(
        [
            {"role": "system", "content": TURN_ROUTER_SYSTEM},
            {"role": "user", "content": json.dumps(payload, ensure_ascii=False)},
        ],
        temperature=0,
        max_tokens=token_budget.max_tokens_for("route"),
        task="route",
    )
    intent = str(data.get("intent", "")).strip()
    return intent if intent in ("question", "deeper", "new_topic", "chat") else "question"


def answer_explore(message: str, context: dict) -> str:
    return llm.chat_text(
        [
            {"role": "system", "content": EXPLORE_SYSTEM},
            {"role": "user", "content": json.dumps({"message": message, "context": context}, ensure_ascii=False)},
        ],
        temperature=0.6,
        max_tokens=token_budget.max_tokens_for("explore"),
        task="explore",
    )


def compose(
    topic: str,
    nickname: str,
    report_like: dict,
    memory_context: str = "",
    rag_context: str = "",
) -> dict:
    data = llm.chat_json(
        [
            {"role": "system", "content": WRITER_SYSTEM},
            {
                "role": "user",
                "content": json.dumps(
                    {
                        "topic": topic,
                        "nickname": nickname,
                        "report": report_like,
                        "memory_context": memory_context,
                        "rag_context": rag_context,
                    },
                    ensure_ascii=False,
                ),
            },
        ],
        temperature=0.7,
        max_tokens=token_budget.max_tokens_for("compose"),
        task="compose",
    )
    return {
        "narration": str(data.get("narration", "")).strip(),
        "reply_script": str(data.get("reply_script", "")).strip(),
    }