"""工具调用韧性单测：参数修复、错误分类与建议、幂等重试、超时重试、熔断、agent 侧反馈。"""
import time

import pytest

from backend.services import think_agent
from backend.tools import executor
from backend.tools.registry import registry
from backend.tools.schema import ToolSpec

_NAMES: list[str] = []


def _obj(props, required=None):
    return {"type": "object", "properties": props, "required": required or []}


def _reg(spec: ToolSpec) -> ToolSpec:
    registry.register(spec)
    _NAMES.append(spec.name)
    return spec


@pytest.fixture(autouse=True)
def _cleanup():
    yield
    for name in _NAMES:
        registry._specs.pop(name, None)
        executor._BREAKER.pop(name, None)
    _NAMES.clear()


def test_coerce_args_repairs_types_and_drops_unknown():
    spec = ToolSpec(
        "t_co", "t", "d",
        _obj({"n": {"type": "integer"}, "flag": {"type": "boolean"},
              "tags": {"type": "array"}, "s": {"type": "string"}}, ["n"]),
        lambda a: {},
    )
    args, repaired = executor.coerce_args(
        spec, {"n": "42", "flag": "true", "tags": "a,b", "s": 5, "unknown": 1}
    )
    assert args["n"] == 42
    assert args["flag"] is True
    assert args["tags"] == ["a", "b"]
    assert args["s"] == "5"
    assert "unknown" not in args
    assert repaired is True


def test_invalid_missing_required_reports_suggestion():
    _reg(ToolSpec("t_miss", "t", "d", _obj({"n": {"type": "integer"}}, ["n"]), lambda a: {}))
    out = executor.execute("t_miss", {})
    assert out["ok"] is False
    assert out["type"] == "invalid_args"
    assert out["missing"] == ["n"]
    assert out["suggestion"]


def test_idempotent_tool_retries_upstream_then_succeeds():
    calls = {"n": 0}

    def handler(a):
        calls["n"] += 1
        if calls["n"] == 1:
            raise ConnectionError("boom")
        return {"v": 1}

    _reg(ToolSpec("t_flaky", "t", "d", _obj({}), handler, max_retries=2, retry_backoff_s=0.0, timeout_s=2))
    out = executor.execute("t_flaky", {})
    assert out["ok"] is True
    assert out["attempts"] == 2


def test_non_idempotent_tool_not_retried():
    def handler(a):
        raise ConnectionError("down")

    _reg(ToolSpec("t_ni", "t", "d", _obj({}), handler, idempotent=False, max_retries=2, retry_backoff_s=0.0))
    out = executor.execute("t_ni", {})
    assert out["ok"] is False
    assert out["attempts"] == 1
    assert out["type"] == "upstream"


def test_timeout_retried_for_idempotent_tool():
    def handler(a):
        time.sleep(0.3)
        return {}

    _reg(ToolSpec("t_slow", "t", "d", _obj({}), handler, timeout_s=0.1, max_retries=1, retry_backoff_s=0.0))
    out = executor.execute("t_slow", {})
    assert out["ok"] is False
    assert out["type"] == "timeout"
    assert out["timeout"] is True
    assert out["attempts"] == 2


def test_breaker_opens_after_repeated_failures():
    def handler(a):
        raise ConnectionError("down")

    _reg(ToolSpec("t_bad", "t", "d", _obj({}), handler, max_retries=0, retry_backoff_s=0.0))
    for _ in range(executor.BREAKER_THRESHOLD):
        assert executor.execute("t_bad", {})["type"] == "upstream"
    out = executor.execute("t_bad", {})
    assert out["type"] == "circuit_open"
    assert out["retryable"] is True


def test_run_tool_surfaces_suggestion_to_agent():
    out = think_agent.run_tool("calculator", {})
    assert out["ok"] is False
    assert out["type"] == "invalid_args"
    assert out["suggestion"]
    assert "建议" in out["summary"]