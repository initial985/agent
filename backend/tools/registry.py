"""工具注册表：注册、查询、导出 OpenAI function schema。"""

from __future__ import annotations

from backend.tools.builtins import build_specs
from backend.tools.schema import ToolSpec


class ToolRegistry:
    def __init__(self) -> None:
        self._specs: dict[str, ToolSpec] = {}

    def register(self, spec: ToolSpec) -> None:
        self._specs[spec.name] = spec

    def get(self, name: str) -> ToolSpec | None:
        return self._specs.get(name)

    def all(self) -> list[ToolSpec]:
        return list(self._specs.values())

    def public(self) -> list[dict]:
        return [spec.public() for spec in self._specs.values()]

    def openai_schemas(self) -> list[dict]:
        return [spec.to_openai() for spec in self._specs.values()]

    def _register_defaults(self) -> None:
        for spec in build_specs():
            self.register(spec)
        # 联网工具（web_search / web_fetch）独立模块，避免循环导入
        from backend.tools.web_tools import build_web_specs

        for spec in build_web_specs():
            self.register(spec)


registry = ToolRegistry()
registry._register_defaults()