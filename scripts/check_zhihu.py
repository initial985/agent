"""知乎开放平台连通性自检。

用法（项目根目录，先在 .env 填好 ZHIHU_ACCESS_SECRET）：
    .venv\\Scripts\\python.exe scripts\\check_zhihu.py
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from backend import config
from backend.services import zhihu_client


def main() -> int:
    print("zhihu status:", config.zhihu_status())
    if not config.zhihu_enabled():
        print("未启用：请在 .env 增加 ZHIHU_ACCESS_SECRET（https://developer.zhihu.com/profile 获取）。")
        return 1

    try:
        items = zhihu_client._real_search("该不该躺平", count=3)
    except Exception as exc:  # noqa: BLE001
        print("真实搜索失败：", type(exc).__name__, exc)
        return 2

    print("真实搜索成功，返回", len(items), "条")
    for item in items[:3]:
        print("  -", item["title"][:40], "|", item["author"], "| 赞", item["votes"])
    return 0


if __name__ == "__main__":
    sys.exit(main())