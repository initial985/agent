"""LangGraph 编排：带意图分流、自我循环、可暂停的 Agent。

Router 先识别意图：
    clarify -> END（追问）
    qa      -> answer  -> END（直接回答）
    chat    -> chat    -> END（简短回应）
    gossip  -> gossip  -> END（事件原委 + 理性建议）
    debate  -> planner -> researcher <-> assess -> analyst <-> critic -> writer -> END

人在回路：
    prepare_graph: Router -> 非争议直接回答 / 争议跑到检索自评后暂停
    confirm_graph: Analyst <-> Critic -> Writer
"""

from __future__ import annotations

from langgraph.graph import END, START, StateGraph

from backend.graph.nodes import (
    analyst_node,
    answer_node,
    assess_node,
    chat_node,
    critic_node,
    gossip_node,
    planner_node,
    researcher_node,
    router_node,
    writer_node,
)
from backend.graph.state import MediateState


def _route_intent(state: MediateState) -> str:
    intent = state.get("intent") or "debate"
    if intent in ("clarify", "qa", "chat", "gossip"):
        return intent
    return "debate"


def _route_after_assess(state: MediateState) -> str:
    return "continue" if state.get("next_action") == "continue" else "analyze"


def _route_after_critic(state: MediateState) -> str:
    return "rework" if state.get("needs_rework") else "write"


def _add_dispatch(graph) -> None:
    graph.add_node("router", router_node)
    graph.add_node("answer", answer_node)
    graph.add_node("chat", chat_node)
    graph.add_node("gossip", gossip_node)
    graph.add_edge(START, "router")
    graph.add_conditional_edges(
        "router",
        _route_intent,
        {
            "clarify": END,
            "qa": "answer",
            "chat": "chat",
            "gossip": "gossip",
            "debate": "planner",
        },
    )
    graph.add_edge("answer", END)
    graph.add_edge("chat", END)
    graph.add_edge("gossip", END)


def build_graph():
    graph = StateGraph(MediateState)
    _add_dispatch(graph)
    graph.add_node("planner", planner_node)
    graph.add_node("researcher", researcher_node)
    graph.add_node("assess", assess_node)
    graph.add_node("analyst", analyst_node)
    graph.add_node("critic", critic_node)
    graph.add_node("writer", writer_node)

    graph.add_edge("planner", "researcher")
    graph.add_edge("researcher", "assess")
    graph.add_conditional_edges("assess", _route_after_assess, {"continue": "researcher", "analyze": "analyst"})
    graph.add_edge("analyst", "critic")
    graph.add_conditional_edges("critic", _route_after_critic, {"rework": "analyst", "write": "writer"})
    graph.add_edge("writer", END)
    return graph.compile()


def build_prepare_graph():
    graph = StateGraph(MediateState)
    _add_dispatch(graph)
    graph.add_node("planner", planner_node)
    graph.add_node("researcher", researcher_node)
    graph.add_node("assess", assess_node)

    graph.add_edge("planner", "researcher")
    graph.add_edge("researcher", "assess")
    graph.add_conditional_edges("assess", _route_after_assess, {"continue": "researcher", "analyze": END})
    return graph.compile()


def build_confirm_graph():
    graph = StateGraph(MediateState)
    graph.add_node("analyst", analyst_node)
    graph.add_node("critic", critic_node)
    graph.add_node("writer", writer_node)

    graph.add_edge(START, "analyst")
    graph.add_edge("analyst", "critic")
    graph.add_conditional_edges("critic", _route_after_critic, {"rework": "analyst", "write": "writer"})
    graph.add_edge("writer", END)
    return graph.compile()


app_graph = build_graph()
prepare_graph = build_prepare_graph()
confirm_graph = build_confirm_graph()