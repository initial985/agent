# 架构设计说明

## 分层
| 模块 | 职责 | 关键实现 |
| --- | --- | --- |
| `loaders` | 多格式解析 | JSON/MD/TXT/PDF/HTML/DOCX → 统一 doc 结构 |
| `chunking` | 切分 | LangChain 递归切分；Parent-Child 小块索引/大块回填 |
| `embeddings` | 向量化 | ApiEmbedding(bge-m3) / HashEmbedding(本地兜底) |
| `store` | 存储检索底座 | Qdrant 本地嵌入式 + rank_bm25；upsert 幂等、rev 版本号 |
| `retrieve` | 检索主链路 | 改写+HyDE → dense+BM25 → RRF → rerank → 多样/MMR → 缓存 |
| `generate` | 可信生成 | 带 `[编号]` 引用、无依据拒答、无 LLM 抽取式兜底 |
| `eval` | 离线评测 | Recall@k/HitRate/MRR/nDCG/多样性/延迟 + Markdown/JSON 报告 |
| `api` / `cli` | 对外服务 | FastAPI + argparse |

## 关键设计决策
1. **混合召回 + RRF**：Dense 抓语义、BM25 抓专有名词/精确词；RRF 无需分数归一即可稳健融合。
2. **两段式排序**：先融合粗排，再 reranker 精排，兼顾召回与精度。
3. **多样性与 MMR**：避免同一文档多 chunk 刷屏，并降低结果间语义冗余。
4. **可插拔与兜底**：向量/重排/LLM 均"有配置则用、无配置则降级"，保证离线可运行。
5. **可量化**：评测集驱动，指标可复现，便于 A/B 与简历量化。