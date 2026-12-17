"""工具子系统单测：注册、P0 工具真实执行、执行器校验与审批门控。"""
import hashlib

from backend.tools import execute, list_tools, registry


def test_registry_has_tools():
    names = {spec.name for spec in registry.all()}
    for expected in (
        "calculator", "current_time", "text_stats", "json_tool", "regex_test",
        "hash_text", "uuid_gen", "unit_convert", "base64_tool", "random_pick",
        "fs_list", "fs_read", "fs_write", "shell_run", "run_tests",
    ):
        assert expected in names
    assert len(list_tools()) == len(registry.all())


def test_calculator():
    out = execute("calculator", {"expression": "12*8/(1+3)+5%"})
    assert out["ok"] is True
    assert out["result"]["result"] == 24.05


def test_unit_convert_length():
    out = execute("unit_convert", {"value": 100, "from_unit": "cm", "to_unit": "m"})
    assert out["result"]["result"] == 1.0


def test_unit_convert_temperature():
    out = execute("unit_convert", {"value": 100, "from_unit": "c", "to_unit": "f"})
    assert out["result"]["result"] == 212.0


def test_json_tool_validate_and_format():
    assert execute("json_tool", {"action": "validate", "data": '{"a":1}'})["result"]["valid"] is True
    formatted = execute("json_tool", {"action": "format", "data": '{"a":1}'})["result"]["result"]
    assert "\n" in formatted


def test_regex_test():
    out = execute("regex_test", {"pattern": r"\d+", "text": "a12b345"})
    assert out["result"]["count"] == 2


def test_hash_text():
    expected = hashlib.sha256(b"abc").hexdigest()
    assert execute("hash_text", {"text": "abc", "algo": "sha256"})["result"]["digest"] == expected


def test_text_stats():
    out = execute("text_stats", {"text": "ab 你好\nworld"})
    assert out["result"]["cjk_chars"] == 2
    assert out["result"]["lines"] == 2


def test_base64_roundtrip():
    enc = execute("base64_tool", {"action": "encode", "text": "看山"})["result"]["result"]
    dec = execute("base64_tool", {"action": "decode", "text": enc})["result"]["result"]
    assert dec == "看山"


def test_uuid_and_random():
    assert len(execute("uuid_gen", {"count": 3})["result"]["items"]) == 3
    picked = execute("random_pick", {"items": ["a", "b", "c"], "count": 2})["result"]["result"]
    assert len(picked) == 2


def test_missing_required_arg():
    out = execute("calculator", {})
    assert out["ok"] is False
    assert "必填" in out["error"]


def test_unknown_tool():
    out = execute("not_exist", {})
    assert out["ok"] is False


def test_high_risk_requires_approval():
    out = execute("shell_run", {"command": "echo hi"})
    assert out["ok"] is False
    assert out["need_approval"] is True
    assert out["risk"] == "high"


def test_fs_write_requires_approval():
    out = execute("fs_write", {"path": "x.txt", "content": "hi"})
    assert out["ok"] is False
    assert out["need_approval"] is True