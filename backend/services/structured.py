"""严格结构化输出：json_object + 强 schema 提示 + 稳健解析修复 + Pydantic 校验 + 纠正重试。

稳定性来源（按成本从低到高）：
1) 稳健解析：剥代码块/夹带文字/尾逗号/中文引号，能修好的绝不重试（零额外 token）；
2) Schema 校验：Pydantic 模型校验，缺省字段用默认值兜底；
3) 纠正重试：仅在确实无法解析时，带“上次错误 + 原文”再问一次，明确只输出 JSON。

说明：DeepSeek 等 OpenAI 兼容接口通常只支持 response_format={"type":"json_object"}，
无法强制 json_schema，因此靠“强提示 + 容错解析 + 校验 + 受控纠正重试”实现工程上的严格结构化。
"""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field

from backend import config
from backend.services import json_utils, llm, token_budget


class StructuredAnswer(BaseModel):
    answer: str
    key_points: list[str] = Field(default_factory=list)
    citations: list[dict] = Field(default_factory=list)
    confidence: float = 0.0
    follow_up: str = ""


STRUCT_SYSTEM = (
    "你必须严格以 JSON 对象输出，且符合以下字段结构："
    '{"answer": "对用户的最终可读回答", '
    '"key_points": ["关键要点"], '
    '"citations": [{"title": "来源标题", "source": "来源或URL"}], '
    '"confidence": 0.0, '
    '"follow_up": "可选的追问或下一步"}。'
    "只输出 JSON，不要任何解释、Markdown 代码块或多余文本。answer 必填且不能为空。"
)


def _validate(validator: Any, data: dict[str, Any]) -> dict[str, Any]:
    if validator is None:
        return data
    if isinstance(validator, type) and issubclass(validator, BaseModel):
        return validator.model_validate(data).model_dump()
    if callable(validator):
        return validator(data)
    return data


def call_model_json(
    messages: list[dict[str, Any]],
    *,
    system: str | None = None,
    temperature: float = 0.3,
    task: str = "structured",
    max_tokens: int | None = None,
    validator: Any | None = None,
    retries: int | None = None,
) -> dict[str, Any]:
    """调用模型并返回经稳健解析（可选校验）的 JSON dict；彻底失败抛 ValueError。"""
    retries = config.TOKEN_STRUCTURED_RETRIES if retries is None else max(0, retries)
    conv: list[dict[str, Any]] = []
    if system:
        conv.append({"role": "system", "content": system})
    conv += [
        m for m in messages if isinstance(m, dict) and m.get("role") in ("user", "assistant")
    ]

    last_text = ""
    last_err = "模型无输出"
    for attempt in range(retries + 1):
        try:
            resp = llm.chat(
                conv,
                temperature=temperature,
                response_format={"type": "json_object"},
                max_tokens=max_tokens or token_budget.max_tokens_for(task),
                task=task,
            )
            last_text = (resp.choices[0].message.content or "").strip()
            data = json_utils.parse_json_loose(last_text)
            if isinstance(data, list) and data and isinstance(data[0], dict):
                data = data[0]
            if not isinstance(data, dict):
                raise json_utils.JsonParseError("顶层不是 JSON 对象")
            return _validate(validator, data)
        except Exception as exc:  # noqa: BLE001 - 解析/校验失败进入纠正重试
            last_err = str(exc)[:200]
            if attempt < retries:
                conv = conv + [
                    {"role": "assistant", "content": last_text or "(空)"},
                    {
                        "role": "user",
                        "content": (
                            f"上一轮输出无法解析为合法 JSON（{last_err}）。"
                            "请只输出一个严格合法的 JSON 对象，不要解释、不要 Markdown 代码块。"
                        ),
                    },
                ]
    raise ValueError(f"结构化输出失败：{last_err}")


def answer_structured(
    messages: list[dict[str, Any]],
    temperature: float = 0.4,
    retries: int | None = None,
) -> dict[str, Any]:
    """调用模型并返回经校验的结构化答复 dict；失败抛 ValueError 由调用方降级。"""
    return call_model_json(
        messages,
        system=STRUCT_SYSTEM,
        temperature=temperature,
        task="structured",
        validator=StructuredAnswer,
        retries=retries,
    )