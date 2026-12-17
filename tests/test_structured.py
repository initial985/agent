"""稳定结构化输出单测：脏 JSON 修复、chat_json 容错、Schema 校验与纠正重试。"""
import pytest

from backend.services import json_utils, llm, structured


class _Msg:
    def __init__(self, content):
        self.content = content


class _Choice:
    def __init__(self, content):
        self.message = _Msg(content)


class _Resp:
    def __init__(self, content):
        self.choices = [_Choice(content)]


def test_parse_plain():
    assert json_utils.parse_json_loose('{"a": 1}') == {"a": 1}


def test_parse_fenced():
    text = '这是结果：\n```json\n{"a": 1, "b": [1,2]}\n```\n希望有用'
    assert json_utils.parse_json_loose(text) == {"a": 1, "b": [1, 2]}


def test_parse_with_prefix_text():
    out = json_utils.parse_json_loose('好的，结果如下 {"intent":"qa"} 请查收')
    assert out["intent"] == "qa"


def test_parse_trailing_comma():
    assert json_utils.parse_json_loose('{"a": 1, "b": 2,}') == {"a": 1, "b": 2}


def test_parse_chinese_quotes():
    assert json_utils.parse_json_loose('{“a”: 1}') == {"a": 1}


def test_parse_python_literal():
    assert json_utils.parse_json_loose("{'a': True, 'b': None}") == {"a": True, "b": None}


def test_parse_list():
    assert json_utils.parse_json_loose("[1, 2, 3]") == [1, 2, 3]


def test_parse_empty_raises():
    with pytest.raises(json_utils.JsonParseError):
        json_utils.parse_json_loose("   ")


def test_chat_json_tolerates_dirty(monkeypatch):
    monkeypatch.setattr(llm, "chat", lambda *a, **k: _Resp('```json\n{"intent":"chat"}\n```'))
    assert llm.chat_json([{"role": "user", "content": "hi"}]) == {"intent": "chat"}


def test_call_model_json_validator_defaults(monkeypatch):
    monkeypatch.setattr(llm, "chat", lambda *a, **k: _Resp('{"answer": "hi"}'))
    out = structured.call_model_json(
        [{"role": "user", "content": "q"}], validator=structured.StructuredAnswer
    )
    assert out["answer"] == "hi"
    assert out["key_points"] == []  # 缺省字段兜底


def test_call_model_json_retry_then_success(monkeypatch):
    calls = {"n": 0}

    def fake_chat(*a, **k):
        calls["n"] += 1
        if calls["n"] == 1:
            return _Resp("这不是 JSON")
        return _Resp('{"answer": "恢复成功"}')

    monkeypatch.setattr(llm, "chat", fake_chat)
    out = structured.call_model_json(
        [{"role": "user", "content": "q"}],
        validator=structured.StructuredAnswer,
        retries=1,
    )
    assert out["answer"] == "恢复成功"
    assert calls["n"] == 2


def test_call_model_json_fail_raises(monkeypatch):
    monkeypatch.setattr(llm, "chat", lambda *a, **k: _Resp("完全不是 JSON"))
    with pytest.raises(ValueError):
        structured.call_model_json([{"role": "user", "content": "q"}], retries=0)


def test_answer_structured_uses_schema(monkeypatch):
    monkeypatch.setattr(llm, "chat", lambda *a, **k: _Resp('{"answer":"最终答复","confidence":0.9}'))
    out = structured.answer_structured([{"role": "user", "content": "q"}])
    assert out["answer"] == "最终答复"
    assert out["confidence"] == 0.9