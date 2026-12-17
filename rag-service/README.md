# RAG Service · 生产级混合检索增强生成服务

一个**独立、可部署**的 RAG 服务：多格式文档入库 → 智能切分 → 混合召回 → 重排 → 带引用生成 → 离线评测，提供 HTTP API 与 CLI。

## 核心特性
- **混合检索**：Dense(bge-m3) + BM25 关键词，**RRF** 融合，兼顾语义与精确匹配。
- **查询增强**：Query Rewriting（LLM 多查询改写）+ **HyDE**（假设文档嵌入）。
- **结果精排**：bge-reranker 重排 → 来源多样化（每文档限流）→ **MMR** 去冗余。
- **可信生成**：带 `[编号]` 引用、无依据拒答；无 LLM 时退化为抽取式摘要。
- **切分策略**：递归字符切分（中文标点适配）+ 可选 **Parent-Child**（小块检索、大块回填）。
- **评测闭环**：Recall@k / HitRate / MRR / nDCG@k / 多样性 / 延迟，导出 Markdown 报告。
- **工程化**：本地嵌入式 Qdrant（零外部依赖）、检索缓存、增量 upsert、多格式（JSON/MD/TXT/PDF/HTML/DOCX）。

## 架构
```
文档 → loaders → chunking → embeddings → Qdrant(向量) + BM25(关键词)
                                              │
Query → rewrite / HyDE ──────────────► 多路召回 → RRF 融合 → rerank → 多样/MMR → 缓存
                                              │
                                         citations → generate(带引用) → API / CLI
                                              │
                                         eval → Recall/MRR/nDCG 报告
```

## 快速开始
```bash
cd rag-service
pip install -r requirements.txt
cp .env.example .env              # 填入 EMBEDDING_* / RERANK_* / LLM_*（可留空走本地 hash 兜底）

python cli.py ingest data/rag_knowledge.json --reset
python cli.py search "怎么识别以偏概全"
python cli.py ask "如何回应情绪化指责"
python cli.py eval data/golden.sample.jsonl --top-k 5 --out docs
```

## HTTP API
```bash
uvicorn rag_service.api:app --host 127.0.0.1 --port 8100
```
| 方法 | 路径 | 说明 |
| --- | --- | --- |
| GET | `/health` | 健康 + 统计 |
| GET | `/stats` | 索引/缓存统计 |
| GET | `/docs/list` | 文档清单 |
| POST | `/search` | 检索 `{query, top_k, filters}` |
| POST | `/ask` | 带引用问答 |
| POST | `/ingest` | 上传文件入库 |
| POST | `/eval` | 运行离线评测 |

## 配置（环境变量，见 `.env.example`）
- 向量：`EMBEDDING_BASE_URL/API_KEY/MODEL`（不填自动降级为本地 hash 向量）
- 重排：`RAG_RERANK_ENABLED / RERANK_*`
- 检索：`RAGSVC_MMR_ENABLED / RAGSVC_MMR_LAMBDA / RAGSVC_HYDE_ENABLED / RAGSVC_RRF_K / RAGSVC_TOP_K ...`

## 评测集格式
`data/golden.sample.jsonl`，每行一条：
```json
{"query": "如何识别以偏概全", "relevant_doc_ids": ["doc-id-1", "doc-id-2"]}
```

## 目录
```
rag_service/  config cache llm embeddings rerank loaders chunking store retrieve generate eval api
cli.py  requirements.txt  .env.example  tests/  docs/  data/
```