"""统一 AgentRuntime 单测：无工具直接收尾、敏感工具触发审批暂停、think_loop 委托运行时。"""
import asyncio

import pytest

from backend.services import agent_runtime, think_agent as ta


class _Fn:
    def __init__(self, name, arguments):
        self.name = name
        self.arguments = arguments


class _TC:
    def __init__(self, tid, name, arguments="{}"):
        self.id = tid
        self.function = _Fn(name, arguments)


class _Msg:
    def __init__(self, content="", tool_calls=None):
        self.content = content
        self.tool_calls = tool_calls


class _Choice:
    def __init__(self, message):
        self.message = message


class _Resp:
    def __init__(self, message):
        self.choices = [_Choice(message)]


def _state():
    return {
        "step": 0,
        "max_steps": 3,
        "session_id": "s1",
        "messages": [{"role": "system", "content": "sys"}],
        "approved_calls": {},
        "pending": None,
        "final": "",
    }


def _collect(agen):
    async def run():
        return [event async for event in agen]

    try:
        loop = asyncio.new_event_loop()
    except OSError as exc:  # 环境禁止 loopback，无法创建事件循环
        pytest.skip(f"环境禁止创建事件循环（loopback），跳过异步运行时测试：{exc}")
    try:
        return loop.run_until_complete(run())
    finally:
        loop.close()


def test_runtime_wiring():
    import inspect

    runtime = agent_runtime.get_runtime()
    assert hasattr(runtime, "run") and hasattr(runtime, "resume")
    # think_loop 已委托为异步生成器
    assert inspect.isasyncgenfunction(ta.think_loop)


def test_runtime_no_tool_sets_final(monkeypatch):
    monkeypatch.setattr(ta.llm, "chat", lambda *a, **k: _Resp(_Msg(content="你好呀")))
    monkeypatch.setattr(ta, "_structured_final", lambda state, text: "FINAL:" + text)
    state = _state()
    events = _collect(agent_runtime.get_runtime().run(state))
    assert state["final"] == "FINAL:你好呀"
    assert isinstance(events, list)


def test_runtime_sensitive_tool_pauses_for_approval(monkeypatch):
    monkeypatch.setattr(
        ta.llm, "chat", lambda *a, **k: _Resp(_Msg(content="", tool_calls=[_TC("c1", "shell_run")]))
    )
    state = _state()
    events = _collect(agent_runtime.get_runtime().run(state))
    kinds = [kind for kind, _ in events]
    assert "approval" in kinds
    assert state["pending"]["name"] == "shell_run"


def test_think_loop_delegates_to_runtime(monkeypatch):
    monkeypatch.setattr(ta.llm, "chat", lambda *a, **k: _Resp(_Msg(content="ok")))
    monkeypatch.setattr(ta, "_structured_final", lambda state, text: "DELEGATED")
    state = _state()
    events = _collect(ta.think_loop(state))
    assert state["final"] == "DELEGATED"
    assert isinstance(events, list)