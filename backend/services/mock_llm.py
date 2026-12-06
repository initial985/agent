"""Mock LLM 流式输出。

骨架阶段用预设剧本模拟大模型逐字生成，前端即可看到打字机效果。
接入真实模型时，把 `stream_text` 换成真实 SDK 的流式调用即可。
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator


async def stream_text(text: str, delay: float = 0.018) -> AsyncIterator[str]:
    """把整段文字逐字"吐"出来，模拟 LLM token 流。

    Args:
        text: 待输出的完整文本（可含换行）。
        delay: 每字之间的停顿秒数。
    """
    for ch in text or "":
        yield ch
        # 标点处稍微停顿，更像真人思考
        wait = delay * (3 if ch in "。！？，、…\n" else 1)
        await asyncio.sleep(wait)