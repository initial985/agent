"""检查点后端单测：默认文件后端 + Redis 不可用时回退文件后端。"""
import pytest

from backend import config
from backend.services import checkpoint_store as cs


@pytest.fixture(autouse=True)
def _iso(tmp_path, monkeypatch):
    monkeypatch.setattr(cs, "_DATA_PATH", tmp_path / "ck.json")
    monkeypatch.setattr(cs, "_redis_client", None)
    monkeypatch.setattr(cs, "_redis_tried", False)
    monkeypatch.setattr(config, "CHECKPOINT_TTL", 3600)
    monkeypatch.setattr(config, "CHECKPOINT_MAX", 1000)


def _state(sid="s1"):
    return {"session_id": sid, "step": 1, "messages": [], "pending": None, "approved_calls": {}, "final": ""}


def test_file_backend_default(monkeypatch):
    monkeypatch.setattr(config, "CHECKPOINT_BACKEND", "file")
    cs.save(_state())
    assert cs.load("s1")["step"] == 1
    assert cs.stats()["backend"] == "file"


def test_redis_without_url_falls_back_to_file(monkeypatch):
    monkeypatch.setattr(config, "CHECKPOINT_BACKEND", "redis")
    monkeypatch.setattr(config, "CHECKPOINT_REDIS_URL", "")
    cs.save(_state("s2"))
    assert cs.load("s2")["step"] == 1  # 回退文件后端仍可用
    assert cs.stats()["backend"] == "file"