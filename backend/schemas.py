"""接口契约（Pydantic 模型）。

前后端、以及未来接入真实 LLM 时，都以这里的数据结构为准。
"""

from __future__ import annotations

from typing import Any, Literal, Optional

from pydantic import BaseModel, Field


class ChatRequest(BaseModel):
    """POST /api/chat 的请求体。"""

    message: str = Field(..., description="用户输入的争议话题或追问")
    nickname: str = Field(default="知友", description="当前登录昵称")
    user_id: str = Field(default="", description="当前用户 ID，用于隔离历史记忆")
    session_id: str = Field(default="", description="探索式对话会话 ID")
    mode: Literal["search", "thinking"] = Field(default="search", description="检索模式或思考模式")
    history: list[dict] = Field(default_factory=list, description="历史对话")
    user_stance: Optional[Literal["pro", "con", "neutral"]] = Field(
        default=None, description="用户自报立场，用于偏见体检"
    )
    clarify_context: str = Field(default="", description="对上一轮澄清追问的回答")


class Evidence(BaseModel):
    """一条知乎讨论证据（mock 与真实接口共用结构）。"""

    id: str
    title: str
    author: str
    votes: int = 0
    comments: int = 0
    top_comments: list[str] = Field(default_factory=list)
    stance: Literal["pro", "con", "neutral"] = "neutral"
    excerpt: str
    url: str = ""
    source: str = ""


class Fallacy(BaseModel):
    """一处逻辑谬误 / 跨服聊天。"""

    name: str = Field(..., description="谬误名称，如：稻草人谬误")
    side: Literal["pro", "con", "both"] = "both"
    detail: str = Field(..., description="对谬误的具体解释")


class Emotion(BaseModel):
    """情绪温度。"""

    score: int = Field(..., ge=0, le=100, description="火药味 0-100")
    label: str = Field(..., description="如：戾气重 / 理性讨论 / 温和")
    level: Literal["high", "mid", "low"] = "mid"
    dimensions: dict[str, int] = Field(default_factory=dict)


class Spectrum(BaseModel):
    """立场光谱分布（基于检索到的讨论人数）。"""

    pro: int = 0
    con: int = 0
    neutral: int = 0


class BiasCheck(BaseModel):
    """偏见体检：针对用户自报立场给出的盲点提醒。"""

    stance: Literal["pro", "con", "neutral"] = "neutral"
    title: str
    detail: str


class Safety(BaseModel):
    """安全护栏结果。"""

    flagged: bool = False
    note: str = ""


class Critic(BaseModel):
    """Critic 自我反思结果。"""

    passed: bool = True
    note: str = ""


class Report(BaseModel):
    """右侧可视化报告面板的数据结构。"""

    topic: str
    no_data: bool = Field(default=False, description="是否未检索到知乎讨论")
    pro: list[str] = Field(default_factory=list)
    con: list[str] = Field(default_factory=list)
    fallacies: list[Fallacy] = Field(default_factory=list)
    emotion: Emotion
    reflection: str = ""
    sources: list[Evidence] = Field(default_factory=list)
    spectrum: Spectrum = Field(default_factory=Spectrum)
    bias_check: Optional[BiasCheck] = None
    reply_script: str = Field(default="", description="一键理性回复话术")
    critic: Critic = Field(default_factory=Critic)
    safety: Safety = Field(default_factory=Safety)
    rag_citations: list[dict[str, Any]] = Field(default_factory=list, description="RAG 知识库引用")
    engine: Literal["llm", "rule"] = Field(default="rule", description="最终口播由 LLM 还是规则生成")