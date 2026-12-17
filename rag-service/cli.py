"""RAG Service 命令行：建库 / 检索 / 问答 / 评测 / 统计。

用法（在 rag-service 目录下）：
  python cli.py ingest data/rag_knowledge.json --reset
  python cli.py search "怎么识别以偏概全" --top-k 5
  python cli.py ask "如何回应情绪化指责" --top-k 5
  python cli.py eval data/golden.sample.jsonl --top-k 5 --out docs
  python cli.py stats
  python cli.py reset
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import rag_service as rag  # noqa: E402
from rag_service import cache  # noqa: E402
from rag_service.eval import evaluate, load_golden, save_report, to_markdown  # noqa: E402
from rag_service.loaders import load_dir_report  # noqa: E402
from rag_service.retrieve import hybrid_search  # noqa: E402


def main() -> None:
    parser = argparse.ArgumentParser(prog="rag", description="RAG Service CLI")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_ingest = sub.add_parser("ingest", help="导入文档库/文件")
    p_ingest.add_argument("path")
    p_ingest.add_argument("--category", default="文件")
    p_ingest.add_argument("--reset", action="store_true", help="导入前清空索引")

    p_search = sub.add_parser("search", help="检索")
    p_search.add_argument("query")
    p_search.add_argument("--top-k", type=int, default=5)

    p_ask = sub.add_parser("ask", help="带引用问答")
    p_ask.add_argument("query")
    p_ask.add_argument("--top-k", type=int, default=5)

    p_eval = sub.add_parser("eval", help="离线评测")
    p_eval.add_argument("golden")
    p_eval.add_argument("--top-k", type=int, default=5)
    p_eval.add_argument("--out", default="docs")

    sub.add_parser("stats", help="查看统计")
    sub.add_parser("reset", help="清空索引")

    args = parser.parse_args()

    if args.cmd == "ingest":
        if args.reset:
            rag.reset()
        target = Path(args.path)
        if target.is_dir():
            docs, report = load_dir_report(target, category=args.category)
            added = rag.ingest_documents(docs)
            empties = [r for r in report if not r["ok"]]
            print(f"扫描文件 {len(report)} 个 | 成功 {len(report) - len(empties)} | 空/失败 {len(empties)} | 写入 chunk {added}")
            for item in report:
                flag = "OK   " if item["ok"] else "EMPTY"
                print(f"  {flag} {item['file']}  docs={item['docs']} chars={item['chars']}")
        else:
            added = rag.ingest_path(args.path, category=args.category)
            print(f"已写入 {added} 个 chunk")
        print(json.dumps(rag.stats(), ensure_ascii=False, indent=2))
    elif args.cmd == "search":
        result = hybrid_search(args.query, args.top_k)
        brief = {
            "queries": result["queries"],
            "hyde": result["hyde"],
            "hits": [
                {"doc_id": h["doc_id"], "title": h["title"], "score": round(h["score"], 4)}
                for h in result["hits"]
            ],
        }
        print(json.dumps(brief, ensure_ascii=False, indent=2))
    elif args.cmd == "ask":
        result = rag.answer(args.query, args.top_k)
        print(result["answer"])
        print("--- citations ---")
        for cite in result["citations"]:
            print(f"[{cite['n']}] {cite['title']}")
    elif args.cmd == "eval":
        golden = load_golden(args.golden)
        report = evaluate(lambda q, k: hybrid_search(q, k)["hits"], golden, top_k=args.top_k)
        paths = save_report(report, args.out, name="eval-report")
        print(to_markdown(report))
        print("saved:", paths)
    elif args.cmd == "stats":
        print(json.dumps({**rag.stats(), "cache": cache.stats()}, ensure_ascii=False, indent=2))
    elif args.cmd == "reset":
        rag.reset()
        print("reset ok")


if __name__ == "__main__":
    main()