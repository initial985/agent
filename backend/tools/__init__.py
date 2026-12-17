"""工具子系统入口：注册表 + 统一执行器 + 对外列表。"""

from backend.tools.executor import AUDIT_LOG, execute
from backend.tools.registry import registry
from backend.tools.schema import ToolSpec

__all__ = ["registry", "execute", "list_tools", "openai_tools", "ToolSpec", "AUDIT_LOG"]


def list_tools() -> list[dict]:
    return registry.public()


def openai_tools() -> list[dict]:
    return registry.openai_schemas()