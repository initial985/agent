"""DeepSeek 连通性自检。

用法（项目根目录，先在 .env 填好 DEEPSEEK_API_KEY）：
    .venv\\Scripts\\python.exe scripts\\check_llm.py
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from backend import config
from backend.services import llm


def main() -> int:
    print("LLM status:", config.llm_status())
    if not llm.enabled():
        print("未启用：请在 .env 填入 DEEPSEEK_API_KEY，或把 ENABLE_LLM 设为 on。")
        return 1
    try:
        text = llm.chat_text(
            [
                {"role": "system", "content": "你是刘看山，理性、温和、冷幽默。"},
                {"role": "user", "content": "用一句话介绍你自己。"},
            ]
        )
        print("连接成功 ->", text[:160])
        return 0
    except Exception as exc:  # noqa: BLE001
        print("调用失败：", type(exc).__name__, exc)
        return 2


if __name__ == "__main__":
    sys.exit(main())