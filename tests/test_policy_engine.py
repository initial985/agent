"""配置化策略引擎单测：规则加载、评估、安装注册到 run_policy、禁用不注册。"""
import pytest

from backend import config
from backend.services import policy_engine as pe
from backend.services import think_agent as ta

_RULES_JSON = (
    '{"rules": ['
    '{"id": "d", "phase": "before_tool", "match": {"tool": "shell_run", "args_contains_any": ["rm -rf"]},'
    ' "action": "deny", "reason": "bad"},'
    '{"id": "a", "phase": "before_tool", "match": {"tool": "fs_write"}, "action": "require_approval"}'
    "]}"
)


@pytest.fixture(autouse=True)
def _isolate():
    snapshot = {phase: list(hooks) for phase, hooks in ta._HOOKS.items()}
    saved_rules = pe._RULES
    yield
    ta._HOOKS.clear()
    ta._HOOKS.update(snapshot)
    pe._RULES = saved_rules


@pytest.fixture
def rules_file(tmp_path):
    path = tmp_path / "rules.json"
    path.write_text(_RULES_JSON, encoding="utf-8")
    return path


def test_load_and_evaluate(rules_file):
    pe._RULES = pe.load_rules(str(rules_file))
    assert len(pe._RULES) == 2
    assert pe.evaluate({"name": "shell_run", "arguments": {"command": "rm -rf /"}})["action"] == "deny"
    assert pe.evaluate({"name": "shell_run", "arguments": {"command": "ls -l"}}) is None
    assert pe.evaluate({"name": "fs_write", "arguments": {"path": "x"}})["action"] == "require_approval"


def test_install_registers_policy_hook(rules_file, monkeypatch):
    monkeypatch.setattr(config, "POLICY_ENABLED", True)
    pe.install(str(rules_file))
    try:
        decision = ta.run_policy("before_tool", {"name": "shell_run", "arguments": {"command": "rm -rf /"}})
        assert decision["decision"]["action"] == "deny"
    finally:
        pe.uninstall()


def test_disabled_does_not_register(rules_file, monkeypatch):
    monkeypatch.setattr(config, "POLICY_ENABLED", False)
    pe.install(str(rules_file))
    assert not any(
        getattr(hook, "__name__", "").startswith("policy_") for hook in ta._HOOKS.get("before_tool", [])
    )