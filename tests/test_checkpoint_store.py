"""持久化检查点单测：保存/读取、TTL 过期、容量淘汰、删除、无 session 跳过。"""
import time

import pytest

from backend import config
from backend.services import checkpoint_store as cs


@pytest.fixture(autouse=True)
def _iso(tmp_path, monkeypatch):
    monkeypatch.setattr(cs, "_DATA_PATH", tmp_path / "ck.json")
    monkeypatch.setattr(config, "CHECKPOINT_TTL", 3600)
    monkeypatch.setattr(config, "CHECKPOINT_MAX", 1000)


def _state(sid="s1", step=2):
    return {
        "session_id": sid, "user_id": "u", "step": step, "max_steps": 6,
        "messages": [{"role": "user", "content": "hi"}],
        "pending": {"name": "shell_run"}, "approved_calls": {"c1": True},
        "final": "", "message": "hi", "nickname": "n", "intent": {"intent": "chat"},
    }


def test_save_load_roundtrip():
    cs.save(_state())
    rec = cs.load("s1")
    assert rec["step"] == 2
    assert rec["pending"]["name"] == "shell_run"
    assert rec["approved_calls"]["c1"] is True


def test_ttl_expiry():
    cs.save(_state())
    data = cs._load()
    data["checkpoints"]["s1"]["updated_at"] = time.time() - 7200
    cs._save(data)
    assert cs.load("s1") is None


def test_capacity_lru(monkeypatch):
    monkeypatch.setattr(config, "CHECKPOINT_MAX", 2)
    for i in range(4):
        cs.save(_state(f"s{i}"))
    assert cs.stats()["checkpoints"] <= 2


def test_delete_and_missing():
    cs.save(_state())
    cs.delete("s1")
    assert cs.load("s1") is None
    assert cs.load("nope") is None


def test_save_without_session_noop():
    cs.save({"step": 1})
    assert cs.stats()["checkpoints"] == 0