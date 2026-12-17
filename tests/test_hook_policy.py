"""可阻断策略单测：run_policy 的 allow/deny/require_approval/rewrite 与优先级。"""
from backend.services import think_agent as ta


def _clean(phase, fn):
    try:
        ta._HOOKS[phase].remove(fn)
    except ValueError:
        pass


def test_default_allow():
    assert ta.run_policy("before_tool", {"name": "x"})["decision"]["action"] == "allow"


def test_deny():
    def deny(payload):
        return {"action": "deny", "reason": "blocked"}

    ta.register_hook("before_tool", deny)
    try:
        decision = ta.run_policy("before_tool", {"name": "x"})["decision"]
        assert decision["action"] == "deny"
        assert decision["reason"] == "blocked"
    finally:
        _clean("before_tool", deny)


def test_priority_require_approval_over_rewrite():
    def rewrite(payload):
        return {"action": "rewrite", "arguments": {"a": 1}}

    def approval(payload):
        return {"action": "require_approval"}

    for fn in (rewrite, approval):
        ta.register_hook("before_tool", fn)
    try:
        assert ta.run_policy("before_tool", {"name": "x"})["decision"]["action"] == "require_approval"
    finally:
        for fn in (rewrite, approval):
            _clean("before_tool", fn)


def test_rewrite_arguments():
    def rewrite(payload):
        return {"action": "rewrite", "arguments": {"path": "ok.txt"}}

    ta.register_hook("before_tool", rewrite)
    try:
        decision = ta.run_policy("before_tool", {"name": "fs_read", "arguments": {}})["decision"]
        assert decision["action"] == "rewrite"
        assert decision["arguments"] == {"path": "ok.txt"}
    finally:
        _clean("before_tool", rewrite)


def test_deny_beats_require_approval():
    def deny(payload):
        return {"action": "deny", "reason": "x"}

    def approval(payload):
        return {"action": "require_approval"}

    for fn in (approval, deny):
        ta.register_hook("before_tool", fn)
    try:
        assert ta.run_policy("before_tool", {"name": "x"})["decision"]["action"] == "deny"
    finally:
        for fn in (approval, deny):
            _clean("before_tool", fn)