"""生产级意图识别子系统（契约 / 注册表 / 多层分类 / 能力执行 / 分发 / 指标）。"""

from backend.services.intent.abilities import ABILITIES, run_ability
from backend.services.intent.classifier import classify
from backend.services.intent.dispatcher import dispatch
from backend.services.intent.metrics import metrics
from backend.services.intent.registry import IntentSpec, registry
from backend.services.intent.schema import AbilityResult, Intent, IntentResult

__all__ = [
    "Intent",
    "IntentResult",
    "AbilityResult",
    "IntentSpec",
    "registry",
    "metrics",
    "classify",
    "dispatch",
    "run_ability",
    "ABILITIES",
]