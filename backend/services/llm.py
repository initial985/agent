"""DeepSeek（OpenAI 兼容）客户端封装。

- 惰性导入 openai，未安装/未启用时不影响规则模式运行。
- 提供 chat / chat_text / chat_json 三种调用方式。
"""

from __future__ import annotations

import json
from functools import lru_cache
from typing import Any

from backend import config


@lru_cache(maxsize=1)
def _client():
    from openai import OpenAI

    return OpenAI(
        api_key=config.DEEPSEEK_API_KEY,
        base_url=config.DEEPSEEK_BASE_URL,
    )


def enabled() -> bool:
    return config.llm_enabled()


def chat(messages, temperature: float = 0.6, response_format=None, tools=None, tool_choice=None):
    kwargs: dict[str, Any] = {
        "model": config.DEEPSEEK_MODEL,
        "messages": messages,
        "temperature": temperature,
    }
    if response_format is not None:
        kwargs["response_format"] = response_format
    if tools is not None:
        kwargs["tools"] = tools
        if tool_choice is not None:
            kwargs["tool_choice"] = tool_choice
    return _client().chat.completions.create(**kwargs)


def chat_text(messages, temperature: float = 0.7) -> str:
    resp = chat(messages, temperature=temperature)
    return (resp.choices[0].message.content or "").strip()


def chat_json(messages, temperature: float = 0.3) -> dict:
    payload = list(messages)
    if not any(m.get("role") == "system" for m in payload):
        payload.insert(0, {"role": "system", "content": "你只输出合法 JSON，不要任何额外文字。"})
    resp = chat(payload, temperature=temperature, response_format={"type": "json_object"})
    text = (resp.choices[0].message.content or "{}").strip()
    return json.loads(text)