"""工具契约：ToolSpec（JSON Schema + 风险等级 + 审批 + 超时）。"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable


@dataclass
class ToolSpec:
    name: str
    title: str
    description: str
    parameters: dict[str, Any]
    handler: Callable[[dict[str, Any]], dict[str, Any]]
    risk: str = "low"  # low | mid | high
    requires_approval: bool = False
    timeout_s: int = 30
    tags: list[str] = field(default_factory=list)
    # 幂等工具（只读）才允许执行器自动重试；写操作禁止自动重试以防重复副作用
    idempotent: bool = True
    max_retries: int = 2
    retry_backoff_s: float = 0.2

    def public(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "title": self.title,
            "description": self.description,
            "parameters": self.parameters,
            "risk": self.risk,
            "requires_approval": self.requires_approval,
            "idempotent": self.idempotent,
            "tags": self.tags,
        }

    def to_openai(self) -> dict[str, Any]:
        return {
            "type": "function",
            "function": {
                "name": self.name,
                "description": self.description,
                "parameters": self.parameters,
            },
        }