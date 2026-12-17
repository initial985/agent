"""短期记忆（TTL 持久会话缓冲）单测：追加/读取、滚动摘要、TTL 过期、容量淘汰、清理。"""
import time

import pytest

from backend import config
from backend.services import session_buffer as sb


@pytest.fixture(autouse=True)
def _isolate(tmp_path, monkeypatch):
    monkeypatch.setattr(sb, "_DATA_PATH", tmp_path / "buf.json")
    monkeypatch.setattr(config, "SESSION_BUFFER_TTL", 3600)
    monkeypatch.setattr(config, "SESSION_BUFFER_MAX", 1000)
    monkeypatch.setattr(config, "SESSION_BUFFER_KEEP_TURNS", 6)
    monkeypatch.setattr(config, "SESSION_BUFFER_MAX_TURNS", 12)


def test_append_and_history():
    sb.append("u#think", "你好", "你好呀")
    sb.append("u#think", "我叫小明", "记住了")
    hist = sb.history_for("u#think")
    assert [m["role"] for m in hist] == ["user", "assistant", "user", "assistant"]
    assert hist[-1]["content"] == "记住了"


def test_rolling_summary_when_over_threshold(monkeypatch):
    monkeypatch.setattr(config, "SESSION_BUFFER_KEEP_TURNS", 2)
    monkeypatch.setattr(config, "SESSION_BUFFER_MAX_TURNS", 3)
    for i in range(6):
        sb.append("u#think", f"我是记者，关注教育公平第{i}次", "好的，已记住你的关注点")
    rec = sb.get("u#think")
    assert len(rec["messages"]) <= 4  # 保留最近 2 轮
    assert rec["summary"].strip()  # 旧轮被压成滚动摘要


def test_ttl_expired_returns_none(monkeypatch):
    sb.append("u#think", "hi", "hey")
    data = sb._load()
    data["buffers"]["u#think"]["updated_at"] = time.time() - 7200  # 超过 1h TTL
    sb._save(data)
    assert sb.get("u#think") is None


def test_capacity_lru_eviction(monkeypatch):
    monkeypatch.setattr(config, "SESSION_BUFFER_MAX", 2)
    for i in range(4):
        sb.append(f"k{i}", "hi", "hey")
    assert sb.stats()["buffers"] <= 2


def test_summary_for_and_delete():
    sb.append("u#think", "hi", "hey")
    assert isinstance(sb.summary_for("u#think"), str)
    sb.delete("u#think")
    assert sb.get("u#think") is None


def test_empty_key_noop():
    sb.append("", "hi", "hey")
    assert sb.stats()["buffers"] == 0