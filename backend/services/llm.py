"""模型客户端封装：支持 DeepSeek（OpenAI SDK）与 CodeArts / inferhub 网关，自动兜底。

- 提供者由 config.resolve_provider() 决定：inferhub / deepseek / none。
- inferhub 走 OpenAI 兼容的 /chat/completions，返回结构与 OpenAI SDK 对齐（.choices[0].message）。
- inferhub 调用异常且 DeepSeek 可用时，自动回退 DeepSeek，保证应用不中断。
- 惰性导入 openai，未安装/未启用时不影响规则模式运行。
"""

from __future__ import annotations

import logging
from functools import lru_cache
from typing import Any

from backend import config
from backend.services import inferhub_client, json_utils

logger = logging.getLogger("kanshan.llm")

_fallback_warned = False


class _Obj:
    """把 OpenAI 格式的 dict 转成可用属性访问的对象，兼容 .choices[0].message.content 用法。"""

    def __init__(self, data: dict):
        for key, value in data.items():
            setattr(self, key, _wrap(value))

    def get(self, key, default=None):
        return getattr(self, key, default)

    def __getattr__(self, name):
        # 缺失字段（如 tool_calls）返回 None，避免调用方 AttributeError
        return None


def _wrap(value):
    if isinstance(value, dict):
        return _Obj(value)
    if isinstance(value, list):
        return [_wrap(item) for item in value]
    return value


@lru_cache(maxsize=1)
def _deepseek_client():
    from openai import OpenAI

    return OpenAI(
        api_key=config.DEEPSEEK_API_KEY,
        base_url=config.DEEPSEEK_BASE_URL,
    )


def enabled() -> bool:
    return config.llm_enabled()


def _build_kwargs(messages, temperature, response_format, tools, tool_choice, max_tokens=None) -> dict[str, Any]:
    kwargs: dict[str, Any] = {
        "messages": messages,
        "temperature": temperature,
    }
    if max_tokens is not None:
        kwargs["max_tokens"] = int(max_tokens)
    if response_format is not None:
        kwargs["response_format"] = response_format
    if tools is not None:
        kwargs["tools"] = tools
        if tool_choice is not None:
            kwargs["tool_choice"] = tool_choice
    return kwargs


def _chat_deepseek(kwargs: dict[str, Any]):
    payload = dict(kwargs)
    payload["model"] = config.DEEPSEEK_MODEL
    return _deepseek_client().chat.completions.create(**payload)


def _chat_inferhub(kwargs: dict[str, Any]):
    payload = dict(kwargs)
    payload["model"] = config.INFERHUB_MODEL
    data = inferhub_client.chat_completions(payload)
    return _wrap(data)


def _record_usage(task: str, messages, resp) -> None:
    """按字符粗估并记录一次调用的 token 用量（失败不影响主流程）。"""
    try:
        from backend.services import token_budget

        prompt_chars = sum(
            len(item.get("content") or "") for item in messages if isinstance(item, dict)
        )
        content = ""
        try:
            content = resp.choices[0].message.content or ""
        except Exception:  # noqa: BLE001
            content = ""
        token_budget.record_usage(task, prompt_chars, len(content))
    except Exception:  # noqa: BLE001 - 计量失败不拖垮主流程
        pass


def chat(
    messages,
    temperature: float = 0.6,
    response_format=None,
    tools=None,
    tool_choice=None,
    max_tokens: int | None = None,
    task: str = "llm",
):
    global _fallback_warned
    kwargs = _build_kwargs(messages, temperature, response_format, tools, tool_choice, max_tokens)
    provider = config.resolve_provider()

    if provider == "inferhub":
        try:
            resp = _chat_inferhub(kwargs)
        except Exception as exc:  # noqa: BLE001 - 调用失败时回退 DeepSeek
            if config.deepseek_configured():
                if not _fallback_warned:
                    logger.warning("inferhub 调用失败，自动回退 DeepSeek：%s", exc)
                    _fallback_warned = True
                resp = _chat_deepseek(kwargs)
            else:
                raise
    elif provider == "deepseek":
        resp = _chat_deepseek(kwargs)
    else:
        raise RuntimeError("未配置可用的大模型（DeepSeek 或 inferhub）")

    _record_usage(task, messages, resp)
    return resp


def chat_text(messages, temperature: float = 0.7, max_tokens: int | None = None, task: str = "llm") -> str:
    resp = chat(messages, temperature=temperature, max_tokens=max_tokens, task=task)
    return (resp.choices[0].message.content or "").strip()


def chat_json(messages, temperature: float = 0.3, max_tokens: int | None = None, task: str = "json") -> dict:
    payload = list(messages)
    if not any(m.get("role") == "system" for m in payload):
        payload.insert(0, {"role": "system", "content": "你只输出合法 JSON，不要任何额外文字。"})
    resp = chat(
        payload,
        temperature=temperature,
        response_format={"type": "json_object"},
        max_tokens=max_tokens,
        task=task,
    )
    text = (resp.choices[0].message.content or "{}").strip()
    data = json_utils.parse_json_loose(text)
    if isinstance(data, list) and data and isinstance(data[0], dict):
        data = data[0]
    if not isinstance(data, dict):
        raise ValueError("模型输出不是 JSON 对象")
    return data