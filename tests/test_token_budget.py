"""Token 经济性单测：估算、裁剪、证据精选、历史窗口、缓存、输出预算与调用接线。"""
import json

from backend import config
from backend.services import llm, llm_cache, llm_tasks, token_budget


def test_estimate_tokens_cjk_and_ascii():
    assert token_budget.estimate_tokens("你好世界") == 4
    assert token_budget.estimate_tokens("abcdefgh") == 2  # 8 字符 / 4
    assert token_budget.estimate_tokens("") == 0


def test_cap_text():
    out = token_budget.cap_text("x" * 200, 140)
    assert out.endswith("…")
    assert len(out) == 141
    assert token_budget.cap_text("hi", 140) == "hi"


def test_pick_evidence_balance_and_truncate():
    evidence = [
        {"title": f"t{i}", "stance": ("pro" if i % 2 == 0 else "con"), "votes": i, "excerpt": "长" * 500}
        for i in range(20)
    ]
    picked = token_budget.pick_evidence(evidence, top_k=8, excerpt_chars=140)
    assert len(picked) == 8
    assert all(len(p["excerpt"]) <= 141 for p in picked)
    stances = {p["stance"] for p in picked}
    assert "pro" in stances and "con" in stances  # 正反均衡


def test_pick_evidence_fewer_than_topk():
    assert len(token_budget.pick_evidence([{"title": "a", "excerpt": "x"}], top_k=8)) == 1


def test_window_history_limits_turns():
    history = []
    for i in range(40):
        history.append({"role": "user", "content": f"u{i}"})
        history.append({"role": "assistant", "content": f"a{i}"})
    out = token_budget.window_history(history, turns=6)
    assert len(out) == 12
    assert out[-1]["content"] == "a39"


def test_llm_cache_get_set_ttl():
    llm_cache.clear()
    llm_cache.set("k1", [1, 2], ttl=60)
    assert llm_cache.get("k1") == [1, 2]
    llm_cache.set("k2", "v", ttl=0)  # ttl<=0 视为不过期
    assert llm_cache.get("k2") == "v"


def test_max_tokens_for():
    assert token_budget.max_tokens_for("analyze") == 600
    assert token_budget.max_tokens_for("nope", default=321) == 321


def test_analyze_sends_selected_evidence(monkeypatch):
    captured = {}

    def fake_chat_json(messages, **kwargs):
        captured["payload"] = json.loads(messages[-1]["content"])
        captured["kwargs"] = kwargs
        return {"pro": [], "con": [], "fallacies": [], "reflection": ""}

    monkeypatch.setattr(llm, "chat_json", fake_chat_json)
    evidence = [
        {"title": f"t{i}", "stance": ("pro" if i % 2 == 0 else "con"), "votes": i, "excerpt": "长" * 500}
        for i in range(20)
    ]
    llm_tasks.analyze("话题", evidence, "neutral")
    assert len(captured["payload"]["evidence"]) <= config.TOKEN_EVIDENCE_TOP_K
    assert all(
        len(e["excerpt"]) <= config.TOKEN_EXCERPT_CHARS + 1 for e in captured["payload"]["evidence"]
    )
    assert captured["kwargs"].get("max_tokens") == token_budget.max_tokens_for("analyze")


def test_rewrite_cache_hit_avoids_second_call(monkeypatch):
    from backend.rag import query_rewrite

    llm_cache.clear()
    calls = {"n": 0}

    def fake_chat_json(messages, **kwargs):
        calls["n"] += 1
        return {"queries": ["q1", "q2"]}

    monkeypatch.setattr(llm, "chat_json", fake_chat_json)
    first = query_rewrite.rewrite("某个问题", 3)
    second = query_rewrite.rewrite("某个问题", 3)
    assert first == second
    assert calls["n"] == 1  # 第二次命中缓存，不再调模型


def test_llm_build_kwargs_passes_max_tokens():
    kwargs = llm._build_kwargs([{"role": "user", "content": "x"}], 0.0, None, None, None, 123)
    assert kwargs["max_tokens"] == 123