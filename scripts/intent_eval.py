"""意图识别离线评测：准确率 + 混淆矩阵 + 每类 P/R/F1。

用法：python scripts/intent_eval.py           # 当前配置（有可用 LLM 时走 LLM，否则规则/启发式）
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from backend.services.intent.classifier import classify  # noqa: E402

GOLD: list[tuple[str, str]] = [
    ("根据我上传的论文，实验用的是什么方法", "rag_qa"),
    ("手册里退款是怎么规定的", "rag_qa"),
    ("知识库有没有讲确认偏误", "rag_qa"),
    ("知乎上大家怎么看这个政策", "zhihu_search"),
    ("这个话题的高赞回答有哪些", "zhihu_search"),
    ("网友对这件事怎么评价", "zhihu_search"),
    ("该不该为了上岸放弃兴趣", "mediate"),
    ("躺平到底是好是坏", "mediate"),
    ("这件事谁对谁错", "mediate"),
    ("某某塌房是怎么回事", "gossip"),
    ("帮我梳理这个反转事件", "gossip"),
    ("读取 main.py 并说明结构", "tool"),
    ("运行 pytest 看结果", "tool"),
    ("把配置写入 .env", "tool"),
    ("你好呀", "chat"),
    ("今天有点累", "chat"),
    ("谢谢你", "chat"),
    ("那个东西", "clarify"),
    ("帮我看看", "clarify"),
]


def evaluate() -> None:
    labels = sorted({label for _, label in GOLD})
    confusion = {gold: {pred: 0 for pred in labels} for gold in labels}
    correct = 0
    for text, gold in GOLD:
        pred = classify(text).intent
        if pred not in confusion[gold]:
            confusion[gold][pred] = 0
        confusion[gold][pred] += 1
        correct += 1 if pred == gold else 0

    total = len(GOLD)
    print(f"样本数: {total}  准确率: {correct / total:.4f}")
    print("\n混淆矩阵（行=真实, 列=预测）:")
    header = "真实\\预测".ljust(12) + "".join(label.ljust(12) for label in labels)
    print(header)
    for gold in labels:
        row = gold.ljust(12) + "".join(str(confusion[gold][p]).ljust(12) for p in labels)
        print(row)

    print("\n每类指标:")
    for label in labels:
        tp = confusion[label][label]
        fp = sum(confusion[g][label] for g in labels if g != label)
        fn = sum(confusion[label][p] for p in labels if p != label)
        precision = tp / (tp + fp) if (tp + fp) else 0.0
        recall = tp / (tp + fn) if (tp + fn) else 0.0
        f1 = 2 * precision * recall / (precision + recall) if (precision + recall) else 0.0
        print(f"  {label:<12} P={precision:.2f} R={recall:.2f} F1={f1:.2f}")


if __name__ == "__main__":
    evaluate()