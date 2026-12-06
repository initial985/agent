# 接口契约

后端默认地址：`http://127.0.0.1:8000`，前端由后端静态托管。

---

## 1. 健康检查

```
GET /api/health
```

```json
{ "status": "ok", "service": "刘看山调解员" }
```

---

## 2. 调解对话（SSE 流式）

```
POST /api/chat
Content-Type: application/json
Accept: text/event-stream
```

### 请求体

```json
{
  "message": "该不该躺平",
  "nickname": "张三",
  "history": [],
  "user_stance": "pro",
  "clarify_context": ""
}
```

| 字段 | 类型 | 说明 |
|---|---|---|
| `message` | string | 争议话题（或首轮原始话题） |
| `nickname` | string | 昵称 |
| `history` | array | 预留字段 |
| `user_stance` | `pro`/`con`/`neutral`/null | 用户自报立场，用于偏见体检 |
| `clarify_context` | string | 对上一轮澄清追问的回答（首轮为空） |

### 事件类型

| event | data | 说明 |
|---|---|---|
| `stage` | `{"stage":"router","text":"..."}` | 阶段提示。`stage` 取值：`router`/`researcher`/`analyst`/`critic`/`writer`/`safety` |
| `token` | `{"text":"看"}` | 打字机逐字片段（左栏口播或澄清追问） |
| `clarify` | `{"question":"..."}` | **需要澄清**：追问已流式输出完，前端应进入"等待回答"状态 |
| `report` | `Report` | 右侧面板结构化数据（一次性下发） |
| `done` | `{"ok":true}` | 正常结束；澄清时为 `{"ok":true,"clarified":true}` |
| `error` | `{"message":"..."}` | 异常 |

### 澄清式多轮流程

1. 首次请求：`message="该不该"`, `clarify_context=""`
2. 后端 Router 判定话题过于宽泛 → 流式输出追问 → 发 `clarify` + `done(clarified=true)`，**不产生 report**
3. 用户回答后再次请求：`message="该不该"`（原话题不变）, `clarify_context="躺平"`
4. Router 合并为「该不该躺平」并继续 → 最终产生 `report`

> 明确话题（如「该不该躺平」）不会触发澄清，直接出报告。

---

## 3. Report 数据结构

```json
{
  "topic": "该不该躺平",
  "no_data": false,
  "pro": ["正方论点1"],
  "con": ["反方论点1"],
  "fallacies": [
    { "name": "稻草人谬误", "side": "both", "detail": "把对方观点极端化后再反驳" }
  ],
  "emotion": {
    "score": 66,
    "label": "略有火气",
    "level": "mid",
    "dimensions": { "攻击性": 54, "对立感": 85, "理性度": 46 }
  },
  "reflection": "看山想问你：……",
  "sources": [
    { "id": "zh-001", "title": "...", "author": "深夜的猫", "votes": 12840, "stance": "pro", "excerpt": "...", "url": "..." }
  ],
  "spectrum": { "pro": 2, "con": 2, "neutral": 1 },
  "bias_check": { "stance": "pro", "title": "你站在正方", "detail": "正方容易把……" },
  "reply_script": "我理解你担心的点……",
  "critic": { "passed": true, "note": "看山自查完成：4 条观点均来自知友原文……" },
  "safety": { "flagged": false, "note": "" }
}
```

| 字段 | 说明 |
|---|---|
| `spectrum` | 立场光谱：正/反/中立讨论条数 |
| `bias_check` | 偏见体检：针对用户立场的盲点提醒 |
| `reply_script` | 一键理性回复话术 |
| `critic` | Critic 节点自我反思说明 |
| `safety` | 安全护栏：辱骂/极端言论触发时 `flagged=true`，`note` 为降温话术 |

### 防幻觉约定

- `Researcher` 检索为空 → `no_data=true`，`writer` 只输出「看山没找到知友们的深度讨论」，论点/谬误/来源全空。
- `Critic` 节点会校验 `no_data` 一致性，无原文时作废任何论点。
- 任何情况下都不得编造知乎数据。

### 安全护栏约定

- 命中辱骂/极端用语时，`safety.flagged=true`，左栏口播前置降温语，但仍用清洗后的话题继续分析（温和降温，而非硬拦）。