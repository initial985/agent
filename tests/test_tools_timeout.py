"""工具出错/超时处理测试：统一超时 + 错误分类 + 结构化回灌。"""
import time

from backend.services import think_agent
from backend.tools import execute
from backend.tools.registry import registry
from backend.tools.schema import ToolSpec


def test_invalid_args_classified():
    out = execute("calculator", {})
    assert out["ok"] is False
    assert out["type"] == "invalid_args"
    assert out["retryable"] is False


def test_exception_classified():
    out = execute("calculator", {"expression": "1/0"})
    assert out["ok"] is False
    assert out["type"] == "exception"


def test_timeout_enforced():
    def slow(args):
        time.sleep(0.3)
        return {"x": 1}

    spec = ToolSpec("__tmp_slow__", "慢工具", "", {"type": "object", "properties": {}}, slow, timeout_s=0)
    registry.register(spec)
    try:
        out = execute("__tmp_slow__", {})
        assert out["ok"] is False
        assert out["timeout"] is True
        assert out["type"] == "timeout"
        assert out["retryable"] is True
    finally:
        registry._specs.pop("__tmp_slow__", None)


def test_run_tool_propagates_error():
    out = think_agent.run_tool("calculator", {})
    assert out["ok"] is False
    assert out["type"] == "invalid_args"
    assert out["retryable"] is False


def test_run_tool_success():
    out = think_agent.run_tool("calculator", {"expression": "2*3"})
    assert out["ok"] is True
    assert out["data"]["result"] == 6