# 🦊 刘看山调解员

> 争议话题 · 理性拆解 · 情绪降温
>
> 为「黑客松 · 湾区共创季」打造的知乎风格 AI 调解 Agent（骨架版）。

刘看山是知乎的吉祥物：理性、温和、带点冷幽默。这个项目把那些吵得不可开交的争议话题
交给它，帮用户拆正反观点、指出逻辑谬误、给情绪降温，最后给一句灵魂反问。

---

## 核心能力

**多 Agent 编排（LangGraph）**

```
Router ──(话题过宽)──> 反问澄清
   │
   └──(明确)──> Researcher → Analyst → Critic → Writer → 报告
```

- **Router**：判断话题是否明确；模糊时主动追问；检测辱骂/极端言论并温和降温
- **Researcher**：正反双向检索知乎讨论（当前 mock）
- **Analyst**：提取正方/反方论点、逻辑谬误、情绪温度、立场光谱、偏见体检
- **Critic**：自我反思，校验防幻觉一致性与谬误数量
- **Writer**：按刘看山人设输出口播 + 结构化报告 + 一键理性回复话术

**看山工作台前端**

- 知乎蓝白配色、左右分栏、呼吸头像、打字机流式
- 假登录（昵称 + 本地记忆，显示「你好，XXX」）
- 立场选择器（中立 / 正方 / 反方）→ 偏见体检
- 澄清式多轮对话：话题太宽时看山先追问
- 情绪温度计、立场光谱、观点天平、谬误标签云
- 一键理性回复话术（可复制）
- 引用溯源：点开看知乎原文摘录
- 历史调解记录（本地保存，可回看）
- 一键生成长图（html2canvas，带刘看山水印）

---

## 当前状态（骨架 + Mock）

- ✅ 前后端已打通，`POST /api/chat` 是真正的 SSE 流式接口
- ✅ Router / Researcher / Analyst / Critic / Writer 五节点已编排并跑通
- ✅ 知乎数据层用 `mock_data.json`（接口层已预留真实 API 位置）
- ✅ Mock LLM 用预设剧本模拟逐字流式输出
- ⏳ 节点内部目前是规则 + 剧本的 mock 逻辑，后续替换为真实 LLM 即可

---

## 目录结构

```
observeragent/
├── backend/
│   ├── main.py                 # FastAPI 入口 + SSE 流式接口 + 静态托管
│   ├── schemas.py              # 接口契约（Pydantic 模型）
│   ├── requirements.txt
│   ├── graph/
│   │   ├── state.py            # LangGraph 全局 State
│   │   ├── nodes.py            # Router/Researcher/Analyst/Critic/Writer
│   │   └── build.py            # 组装 StateGraph（含澄清条件边）
│   ├── services/
│   │   ├── zhihu_client.py     # 知乎数据层（mock，预留真实接口）
│   │   └── mock_llm.py         # Mock LLM 流式输出
│   └── data/
│       └── mock_data.json      # 模拟知乎搜索结果
├── frontend/
│   ├── index.html              # 看山工作台
│   └── app.js                  # 交互 + SSE + 报告渲染 + 历史 + 分享图
├── docs/
│   └── API.md                  # 接口契约文档
└── scripts/
    ├── start.bat               # Windows 一键启动
    └── start.sh                # macOS / Linux 一键启动
```

---

## 快速开始

环境要求：Python 3.10+（本机已用 `uv` 装好 `.venv`）。

直接启动：

```powershell
.venv\Scripts\python.exe -m uvicorn backend.main:app --reload --port 8000
```

或一键脚本：

```bat
scripts\start.bat
```

浏览器打开 **http://127.0.0.1:8000**。

> 从零重建：`uv venv --python 3.13 .venv` + `uv pip install --python .venv\Scripts\python.exe -r backend\requirements.txt`

---

## 使用说明

1. 载入界面点「知乎账号授权登录」（或右上角「知乎登录」），完成知乎 OAuth 授权；未配置 OAuth 时仍可用昵称体验登录。
2. 选择「你的立场」（中立/正方/反方），会被用于偏见体检。
3. 左侧输入争议话题或点快捷话题。
4. 若话题过宽（如只输入「该不该」），看山会先追问，回答后继续出报告。
5. 报告包含：情绪温度、立场光谱、双方底牌、逻辑解剖（标签云）、偏见体检、看山反问、一键理性回复、引用溯源。
6. 辱骂/极端言论会被温和降温，而不是硬拦。
7. 「🕘 历史」可回看既往调解。
8. 「生成看山观察卡片」下载带水印长图。

> 内置 5 个 mock 话题（躺平 / AI / 买房 / 读研 / 内卷）。
> 输入其它话题会触发防幻觉分支：「看山没找到知友们的深度讨论」。

---

## 防幻觉设计

- `zhihu_client.search()` 未命中 → 空列表，`Researcher` 置 `no_data=true`。
- `Critic` 二次校验：`no_data` 时作废任何论点、谬误、来源。
- `Writer` 只输出「看山没找到知友们的深度讨论」，不编造。
- 未来接真实接口失败时，同样 `return []` 走该兜底分支。

---

## 接入真实服务（后续步骤）

**接真实 LLM**：替换 `backend/services/mock_llm.py` 与各节点函数体，`Report` 结构不变，前端无需改动。

**接真实知乎**：实现 `zhihu_client._real_search()`，失败自动降级 mock。

> ⚠️ 知乎没有对外的公开「话题搜索」API，比赛现场默认使用 mock 最稳。

---

## 接口文档

见 [`docs/API.md`](docs/API.md)。