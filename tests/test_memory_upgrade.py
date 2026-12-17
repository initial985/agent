"""记忆升级单测：结构化事实抽取、去重、语义召回、上下文注入、向后兼容。"""
import pytest

from backend.services import memory_store as ms


@pytest.fixture(autouse=True)
def _isolate(tmp_path, monkeypatch):
    monkeypatch.setattr(ms, "_DATA_PATH", tmp_path / "mem.json")
    monkeypatch.setenv("RAG_EMBEDDING_PROVIDER", "hash")
    from backend.rag import config as rag_config

    rag_config.get_settings.cache_clear()
    yield
    rag_config.get_settings.cache_clear()


def test_extract_and_record_facts():
    ms.record_turn("u1", "知友", "我是记者，记住我关注教育公平，立场是支持", "好的已记住",
                   topic="教育公平", stance="pro")
    facts = ms.get("u1")["facts"]
    kinds = {f["kind"] for f in facts}
    assert "stance" in kinds and "fact" in kinds
    assert any("教育公平" in f["text"] for f in facts)


def test_dedup_same_fact():
    for _ in range(3):
        ms.record_turn("u1", "知友", "我是记者，记住我关注教育公平，立场是支持", "好的",
                       topic="教育公平", stance="pro")
    texts = [f["text"] for f in ms.get("u1")["facts"]]
    assert len(texts) == len(set(texts))


def test_recall_relevant_fact():
    ms.record_turn("u1", "知友", "我是记者，关注教育公平，立场是支持", "好的", topic="教育公平", stance="pro")
    ms.record_turn("u1", "知友", "我最近在减肥，喜欢跑步", "好的", topic="健身")
    res = ms.recall("u1", "教育公平的政策怎么看", 3)
    assert res
    assert any("教育" in f["text"] for f in res)


def test_context_for_prompt_injects_recall():
    ms.record_turn("u1", "知友", "我是记者，关注教育公平", "好的", topic="教育公平")
    ctx = ms.context_for_prompt("u1", query="教育公平")
    assert "长期记忆" in ctx


def test_context_without_query_backward_compatible():
    ms.record_turn("u1", "知友", "随便聊聊今天天气", "好呀")
    ctx = ms.context_for_prompt("u1")
    assert "历史对话记忆" in ctx


def test_new_user_has_empty_facts():
    assert ms.get("nobody")["facts"] == []
    assert ms.recall("nobody", "随便问问") == []