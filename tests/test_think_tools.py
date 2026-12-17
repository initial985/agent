"""think_agent 接入 backend.tools 的集成测试（不触发真实 shell 执行）。"""
from backend.services import think_agent


def test_tools_schema_from_registry():
    schemas = think_agent._tools().openai_tools()
    names = {s["function"]["name"] for s in schemas}
    assert len(schemas) == 15
    assert {"calculator", "fs_read", "shell_run", "run_tests"} <= names


def test_is_sensitive_by_risk():
    assert think_agent.is_sensitive("shell_run") is True
    assert think_agent.is_sensitive("run_tests") is True
    assert think_agent.is_sensitive("fs_write") is True
    assert think_agent.is_sensitive("calculator") is False
    assert think_agent.is_sensitive("fs_read") is False


def test_title_from_registry():
    assert think_agent.title("calculator") == "计算器"


def test_run_tool_calculator():
    out = think_agent.run_tool("calculator", {"expression": "1+1"})
    assert out["ok"] is True
    assert out["data"]["result"] == 2


def test_think_system_mentions_tools():
    assert "calculator" in think_agent.THINK_SYSTEM