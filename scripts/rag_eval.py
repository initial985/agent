"""RAG 检索离线评测 + A/B（baseline vs 来源多样化）。

用法：
    python scripts/rag_eval.py

默认使用本地 hash 向量 + 临时索引，保证可复现且不污染生产库。
输出指标：Recall@k / HitRate / MRR / nDCG@k / 来源多样性 / 平均延迟，并对比「每文档限流」前后差异。
"""

from __future__ import annotations

import json
import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
os.environ.setdefault("RAG_EMBEDDING_PROVIDER", "hash")
os.environ.setdefault("RAG_RERANK_ENABLED", "false")
os.environ.setdefault("ENABLE_LLM", "off")
os.environ.setdefault("RAG_QDRANT_PATH", tempfile.mkdtemp(prefix="rag_eval_"))
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from backend.rag import ingest_library, stats  # noqa: E402
from backend.rag import retriever  # noqa: E402
from backend.rag.eval import compare, evaluate  # noqa: E402

TOP_K = 5
_KEYS = ("queries", "top_k", "recall_at_k", "hit_rate", "mrr", "ndcg_at_k", "diversity", "avg_latency_ms")


def _fmt(metrics: dict) -> str:
    return "  ".join(f"{key}={metrics.get(key)}" for key in _KEYS if key in metrics)


def main() -> None:
    library = ROOT / "backend" / "data" / "rag_knowledge.json"
    golden = json.loads((ROOT / "backend" / "data" / "rag_golden.json").read_text(encoding="utf-8"))
    chunks = ingest_library(library)
    print(f"== 建库 == chunks={chunks} stats_chunks={stats()['chunks']} golden_queries={len(golden)}")

    baseline = evaluate(
        lambda q, k: retriever.hybrid_search(q, k, max_per_doc=0, use_cache=False)["hits"], golden, TOP_K
    )
    improved = evaluate(
        lambda q, k: retriever.hybrid_search(q, k, max_per_doc=2, use_cache=False)["hits"], golden, TOP_K
    )

    print("\n== Baseline（不限每文档块数）==\n ", _fmt(baseline))
    print("\n== Improved（每文档最多 2 块，来源多样化）==\n ", _fmt(improved))
    print("\n== Delta (improved - baseline) ==\n ", compare(baseline, improved))

    out = ROOT / "output" / "rag_eval_report.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(
        json.dumps({"baseline": baseline, "improved": improved, "delta": compare(baseline, improved)},
                   ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    print("\nreport ->", out)


if __name__ == "__main__":
    main()