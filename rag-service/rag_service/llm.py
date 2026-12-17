"""OpenAI 兼容 LLM 客户端（可选）：用于查询改写、HyDE、带引用生成。

未配置 LLM 时，检索仍可工作（改写退化为原 query、生成退化为抽取式摘要）。
"""

from __future__ import annotations

import json
import re
from typing import Any

import requests

from .config import get_settings


def enabled() -> bool:
    s = get_settings()
    return bool(s.llm_base_url and s.llm_api_key)


def chat(messages: list[dict[str, str]], temperature: float = 0.2, max_tokens: int = 1024) -> str:
    s = get_settings()
    if not enabled():
        raise RuntimeError("LLM 未配置（缺 LLM_BASE_URL / LLM_API_KEY）")
    url = s.llm_base_url.rstrip("/") + "/chat/completions"
    resp = requests.post(
        url,
        headers={"Authorization": f"Bearer {s.llm_api_key}", "Content-Type": "application/json"},
        json={"model": s.llm_model, "messages": messages, "temperature": temperature, "max_tokens": max_tokens},
        timeout=60,
    )
    if resp.status_code != 200:
        raise RuntimeError(f"LLM HTTP {resp.status_code}: {resp.text[:200]}")
    data = resp.json()
    return data["choices"][0]["message"]["content"]


def chat_json(messages: list[dict[str, str]], temperature: float = 0.0, max_tokens: int = 512) -> dict[str, Any]:
    text = chat(messages, temperature=temperature, max_tokens=max_tokens)
    match = re.search(r"\{.*\}", text, re.S)
    if not match:
        return {}
    try:
        return json.loads(match.group(0))
    except json.JSONDecodeError:
        return {}