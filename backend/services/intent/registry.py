"""意图注册表：新增意图/能力只需注册，无需改分类与分发核心（可扩展）。"""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass
class IntentSpec:
    name: str
    description: str
    examples: list[str] = field(default_factory=list)
    required_slots: list[str] = field(default_factory=list)
    risk: str = "low"  # low | mid | high
    ability: str = ""
    confidence_floor: float = 0.45

    def public(self) -> dict:
        return {
            "name": self.name,
            "description": self.description,
            "examples": self.examples,
            "required_slots": self.required_slots,
            "risk": self.risk,
            "ability": self.ability,
            "confidence_floor": self.confidence_floor,
        }


class IntentRegistry:
    def __init__(self) -> None:
        self._specs: dict[str, IntentSpec] = {}

    def register(self, spec: IntentSpec) -> None:
        self._specs[spec.name] = spec

    def get(self, name: str) -> IntentSpec | None:
        return self._specs.get(name)

    def all(self) -> list[IntentSpec]:
        return list(self._specs.values())

    def names(self) -> list[str]:
        return list(self._specs.keys())

    def build_prompt(self) -> str:
        lines = [
            "你是「看山」生产级意图识别大脑。判断用户输入属于下面哪种意图，"
            "并抽取检索/执行所需的槽位。只输出 JSON：",
            '{"intent":"<意图>","confidence":0.0-1.0,'
            '"slots":{"query":"核心问题(去口语)","top_k":可选整数,"time_range":可选,"doc_name":可选},'
            '"reason":"一句话判断依据"}',
            "",
            "意图清单与示例：",
        ]
        for spec in self._specs.values():
            lines.append(f"- {spec.name}：{spec.description}")
            for example in spec.examples[:3]:
                lines.append(f"    例：{example}")
        lines.append("")
        lines.append("规则：无法判断或信息过少用 clarify；只输出 JSON，不要解释；query 必填。")
        return "\n".join(lines)


registry = IntentRegistry()


def _register_builtins() -> None:
    registry.register(
        IntentSpec(
            name="rag_qa",
            description="查内部知识库/文档/资料/手册/论文/规定（依据已上传或内置文档回答）",
            examples=[
                "根据我上传的论文，实验方法是什么",
                "手册里对退款是怎么规定的",
                "知识库里有没有讲确认偏误",
                "我们的规定里年假怎么算",
            ],
            required_slots=["query"],
            risk="low",
            ability="rag_qa",
            confidence_floor=0.45,
        )
    )
    registry.register(
        IntentSpec(
            name="zhihu_search",
            description="查知乎站内讨论、网友观点、热榜、评论区",
            examples=["知乎上大家怎么看这个政策", "这个话题的高赞回答有哪些", "网友对这件事的评价"],
            required_slots=["query"],
            risk="low",
            ability="zhihu_search",
            confidence_floor=0.5,
        )
    )
    registry.register(
        IntentSpec(
            name="mediate",
            description="争议话题调解（该不该/要不要/利弊/怎么看待/谁对谁错）",
            examples=["该不该为了上岸放弃兴趣", "躺平到底是好是坏，怎么看待"],
            required_slots=["query"],
            risk="low",
            ability="mediate",
            confidence_floor=0.6,
        )
    )
    registry.register(
        IntentSpec(
            name="gossip",
            description="吃瓜、热点事件原委、塌房、反转、爆料",
            examples=["某某塌房是怎么回事", "帮我梳理一下这个反转事件的来龙去脉"],
            required_slots=["query"],
            risk="low",
            ability="gossip",
            confidence_floor=0.6,
        )
    )
    registry.register(
        IntentSpec(
            name="tool",
            description="需要操作电脑的项目内动作（读写文件、运行命令、构建、测试、看代码/日志）",
            examples=["读取一下 main.py 并告诉我结构", "运行 pytest 看结果", "把这段配置写入 .env"],
            required_slots=["query"],
            risk="high",
            ability="tool",
            confidence_floor=0.5,
        )
    )
    registry.register(
        IntentSpec(
            name="chat",
            description="寒暄、情绪表达、与任务无关的闲聊",
            examples=["你好呀", "今天有点累", "谢谢你"],
            required_slots=[],
            risk="low",
            ability="chat",
            confidence_floor=0.4,
        )
    )
    registry.register(
        IntentSpec(
            name="clarify",
            description="信息太少或指向不明，需要追问",
            examples=["帮我看看", "那个东西"],
            required_slots=[],
            risk="low",
            ability="clarify",
            confidence_floor=0.0,
        )
    )


_register_builtins()