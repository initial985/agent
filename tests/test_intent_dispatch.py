"""分发执行测试：各能力路由 / 高危审批 / 低置信澄清 / 指标。"""
from types import SimpleNamespace

from backend import rag
from backend.services import intent, llm, llm_tasks, skill_registry


def _disable(monkeypatch):
    monkeypatch.setattr(llm, "enabled", lambda: False)


def test_dispatch_rag(monkeypatch):
    _disable(monkeypatch)
    monkeypatch.setattr(rag, "answer", lambda q: {"answer": "A", "citations": [{"n": 1}], "hits": [{"id": "x"}]})
    out = intent.dispatch("我的文档里规定是什么")
    assert out["intent"] == "rag_qa"
    assert out["reply"] == "A"
    assert out["action"] == "rag_qa"
    assert out["ok"] is True


def test_dispatch_zhihu(monkeypatch):
    _disable(monkeypatch)
    fake = SimpleNamespace(ok=True, summary="知乎检索 1 条讨论", data={"items": [{"title": "T1"}]})
    monkeypatch.setattr(skill_registry.registry, "run", lambda name, args: fake)
    out = intent.dispatch("知乎上大家怎么看")
    assert out["intent"] == "zhihu_search"
    assert out["data"]["items"][0]["title"] == "T1"


def test_dispatch_chat(monkeypatch):
    _disable(monkeypatch)
    monkeypatch.setattr(llm_tasks, "chat_reply", lambda q, c="": "hi")
    out = intent.dispatch("你好")
    assert out["intent"] == "chat"
    assert out["reply"] == "hi"


def test_tool_requires_approval(monkeypatch):
    _disable(monkeypatch)
    out = intent.dispatch("运行命令并删除这个文件")
    assert out["intent"] == "tool"
    assert out["requires_approval"] is True
    assert out["next"] == "/api/think"


def test_low_confidence_to_clarify(monkeypatch):
    monkeypatch.setattr(llm, "enabled", lambda: True)
    monkeypatch.setattr(llm, "chat_json", lambda *a, **k: {"intent": "rag_qa", "confidence": 0.1, "slots": {"query": "x"}})
    out = intent.dispatch("那个")
    assert out["intent"] == "clarify"


def test_metrics_increment(monkeypatch):
    _disable(monkeypatch)
    monkeypatch.setattr(llm_tasks, "chat_reply", lambda q, c="": "hi")
    before = intent.metrics.snapshot()["total"]
    intent.dispatch("你好")
    after = intent.metrics.snapshot()["total"]
    assert after == before + 1