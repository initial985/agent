"""局部 + 全局上下文压缩单测：预算触发、整轮压缩与 tool_calls 配对、分级提炼、全局维护。"""
from backend import config
from backend.services import context_manager as cm


def _msg(role, content="", **extra):
    m = {"role": role, "content": content}
    m.update(extra)
    return m


def _pairs_ok(msgs):
    """校验 assistant.tool_calls 与其 tool 结果成对，无孤立。"""
    pending = set()
    for m in msgs:
        role = m.get("role")
        if role == "assistant":
            if pending:
                return False
            for tc in m.get("tool_calls") or []:
                pending.add(tc.get("id"))
        elif role == "tool":
            pending.discard(m.get("tool_call_id"))
        elif role == "user":
            if pending:
                return False
    return not pending


def _long_conversation():
    msgs = [_msg("system", "你是看山")]
    for i in range(10):
        msgs.append(_msg("user", f"你好呀，今天想随便聊聊天，这是第{i}次"))
        msgs.append(_msg("assistant", "好的，随时陪你聊～"))
    msgs.append(_msg("user", "我是律师，记住我的立场是支持"))
    msgs.append(_msg("assistant", "好的，记住了"))
    msgs.append(_msg("user", "帮我计算 2+2"))
    msgs.append(
        _msg(
            "assistant",
            "",
            tool_calls=[{"id": "c1", "type": "function", "function": {"name": "calculator", "arguments": "{}"}}],
        )
    )
    msgs.append(_msg("tool", '{"ok": true, "result": 4}', tool_call_id="c1"))
    msgs.append(_msg("assistant", "结果是 4"))
    msgs.append(_msg("user", "哈哈好的"))
    return msgs


def test_no_compress_when_under_budget():
    msgs = _long_conversation()
    res = cm.fit_messages(msgs, budget_tokens=10**6, keep_recent_turns=2)
    assert res.compressed is False
    assert len(res.messages) == len(msgs)


def test_local_compress_preserves_tool_pairs_and_extracts_digest():
    msgs = _long_conversation()
    res = cm.fit_messages(msgs, budget_tokens=10, keep_recent_turns=2)
    assert res.compressed is True
    assert _pairs_ok(res.messages)  # tool_calls 与 tool 结果配对完整
    assert res.after_tokens < res.before_tokens
    system = res.messages[0]["content"]
    assert "压缩摘要" in system
    # 分级提炼：闲聊进 gist、关键事实与立场被保留
    assert "你好" in res.digest.get("chitchat_gist", "")
    assert any("律师" in f["text"] for f in res.digest.get("key_facts", []))
    assert res.digest.get("user_stance") == "pro"
    # 最近轮原文保留
    joined = " ".join(str(m.get("content") or "") for m in res.messages)
    assert "帮我计算 2+2" in joined


def test_tool_content_compaction_marks_omission():
    out = cm._compact_tool_content("x" * 2000, 600)
    assert "省略" in out
    assert len(out) < 2000


def test_fit_for_llm_disabled_returns_same(monkeypatch):
    monkeypatch.setattr(config, "CONTEXT_COMPRESS_ENABLED", False)
    msgs = _long_conversation()
    assert cm.fit_for_llm(msgs) == msgs


def test_tiny_conversation_not_forced_to_expand():
    msgs = [
        _msg("system", "s"),
        _msg("user", "你好"),
        _msg("assistant", "hi"),
        _msg("user", "谢谢"),
        _msg("assistant", "不客气"),
    ]
    res = cm.fit_messages(msgs, budget_tokens=1, keep_recent_turns=1)
    # 摘要开销大于收益 → 不压缩，返回原文
    assert res.compressed is False
    assert res.after_tokens == res.before_tokens


def test_global_maintain_keeps_key_turns_drops_chitchat():
    turns = [{"user": f"闲聊{i}", "topic": "", "stance": "", "report": {}} for i in range(35)]
    turns += [{"user": f"议题{i}", "topic": f"t{i}", "stance": "pro", "report": {}} for i in range(10)]
    kept = cm.maintain_global_turns(turns, max_turns=40)
    assert len(kept) == 40
    assert sum(1 for t in kept if t.get("topic")) == 10  # 关键轮次全部保留
    assert sum(1 for t in kept if not t.get("topic")) == 30  # 仅淘汰了 5 条闲聊


def test_global_maintain_noop_when_within_limit():
    turns = [{"user": "x", "topic": "t"} for _ in range(5)]
    assert cm.maintain_global_turns(turns, max_turns=40) == turns