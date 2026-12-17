"""FastAPI 入口：人在回路的两阶段接口 + 一次性接口 + 前端静态托管。

人在回路：
    POST /api/prepare  -> 检索 + 自评，返回证据摘要（暂停，不生成报告）
    POST /api/confirm  -> 用户确认/补充后，分析 + 自查 + 生成报告（SSE 流式）
兼容接口：
    POST /api/chat     -> 一次性跑完（保留给测试/降级）
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import hmac
import json
import re
import secrets
import urllib.parse
import uuid
from collections.abc import AsyncIterator
from pathlib import Path

from fastapi import FastAPI, File, Request, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, RedirectResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from backend import config
from backend import rag as rag_engine
from backend.graph.build import app_graph, confirm_graph, prepare_graph
from backend.services import intent_router
from backend import tools as agent_tools
from backend.schemas import ChatRequest
from backend.services import (
    checkpoint_store,
    llm,
    llm_tasks,
    mcp_gateway,
    memory_store,
    rag_store,
    session_buffer,
    session_store,
    skill_registry,
    think_agent,
    zhihu_client,
    zhihu_oauth,
)
from backend.services.mock_llm import stream_text

app = FastAPI(title="看山调解员Agent", version="0.5.0")

try:  # 安装配置化拦截策略（Hook 规则引擎）；失败不影响启动
    from backend.services import policy_engine

    policy_engine.install()
except Exception:  # noqa: BLE001
    pass

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)

print("[看山] LLM 状态:", config.llm_status(), flush=True)
print("[看山] 知乎数据状态:", config.zhihu_status(), flush=True)
try:
    print("[看山] RAG 状态:", rag_store.stats(), flush=True)
except Exception as _rag_exc:  # noqa: BLE001 - RAG 初始化失败不影响主服务
    print("[看山] RAG 初始化跳过:", _rag_exc, flush=True)

SESSIONS: dict[str, dict] = {}
MAX_SESSIONS = 50


class PrepareRequest(BaseModel):
    message: str
    nickname: str = "知友"
    user_id: str = ""
    user_stance: str | None = None
    clarify_context: str = ""
    hot_summary: str = ""


class ConfirmRequest(BaseModel):
    session_id: str
    nickname: str = "知友"
    user_id: str = ""
    user_stance: str | None = None
    supplement: str = ""


class ThinkChatRequest(BaseModel):
    message: str
    nickname: str = "知友"
    user_id: str = ""
    session_id: str = ""
    messages: list[dict] = []


class ThinkToolRequest(BaseModel):
    name: str
    arguments: dict = {}
    approved: bool = False


class ThinkApproveRequest(BaseModel):
    session_id: str
    tool_call_id: str
    approved: bool = False


class DevLoginRequest(BaseModel):
    nickname: str


class SkillRunRequest(BaseModel):
    arguments: dict = {}


class RagSearchRequest(BaseModel):
    query: str
    top_k: int = 3


class RagAskRequest(BaseModel):
    query: str
    top_k: int = 5


class AgentTextRequest(BaseModel):
    text: str
    context: str = ""


class ToolExecRequest(BaseModel):
    name: str
    args: dict = {}
    approved: bool = False


@app.middleware("http")
async def _access_guard(request: Request, call_next):
    """公网上线时的访问守卫：设置 APP_ACCESS_TOKEN 后，需凭令牌访问（query/header/cookie）。"""
    token = config.APP_ACCESS_TOKEN
    if not token or request.method == "OPTIONS":
        return await call_next(request)
    path = request.url.path
    if path == "/api/health":
        return await call_next(request)
    supplied = (
        request.query_params.get("token")
        or request.headers.get("x-access-token", "")
        or request.cookies.get("lk_access", "")
    )
    if supplied != token:
        return JSONResponse({"detail": "unauthorized: append ?token=..."}, status_code=401)
    response = await call_next(request)
    if request.query_params.get("token"):
        response.set_cookie("lk_access", token, max_age=12 * 3600, httponly=True, samesite="lax")
    return response


def _sse(event: str, data: dict) -> str:
    return f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"


def _resolve_user_id(user_id: str, nickname: str) -> str:
    raw = (user_id or "").strip()
    if raw:
        return raw
    source = (nickname or "知友").strip()
    return "dev:" + hashlib.sha256(source.encode("utf-8")).hexdigest()[:16]


def _strip_new_topic_prefix(message: str) -> str:
    text = (message or "").strip()
    text = re.sub(r"^(换个话题|换一个话题|新话题|聊聊别的|聊点别的)\s*[：:，,\s]*", "", text)
    return text.strip() or message.strip()


def _b64encode(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def _b64decode(raw: str) -> bytes:
    padding = "=" * (-len(raw) % 4)
    return base64.urlsafe_b64decode((raw + padding).encode("ascii"))


def _sign_session(user: dict) -> str:
    payload = _b64encode(json.dumps(user, ensure_ascii=False).encode("utf-8"))
    sig = hmac.new(config.APP_SESSION_SECRET.encode("utf-8"), payload.encode("ascii"), hashlib.sha256)
    return payload + "." + _b64encode(sig.digest())


def _read_session(request: Request) -> dict | None:
    token = request.cookies.get(config.SESSION_COOKIE, "")
    if "." not in token:
        return None
    payload, signature = token.rsplit(".", 1)
    expected = hmac.new(
        config.APP_SESSION_SECRET.encode("utf-8"), payload.encode("ascii"), hashlib.sha256
    )
    try:
        if not hmac.compare_digest(_b64encode(expected.digest()), signature):
            return None
        data = json.loads(_b64decode(payload).decode("utf-8"))
    except Exception:
        return None
    return data if isinstance(data, dict) and data.get("user_id") else None


def _set_session(response, user: dict) -> None:
    response.set_cookie(
        config.SESSION_COOKIE,
        _sign_session(user),
        max_age=7 * 24 * 3600,
        httponly=True,
        samesite="lax",
    )


def _spectrum(evidence: list[dict]) -> dict:
    return {
        "pro": sum(1 for e in evidence if e.get("stance") == "pro"),
        "con": sum(1 for e in evidence if e.get("stance") == "con"),
        "neutral": sum(1 for e in evidence if e.get("stance") == "neutral"),
    }


def _preview(evidence: list[dict]) -> list[dict]:
    return [
        {
            "id": e.get("id"),
            "title": e.get("title"),
            "author": e.get("author"),
            "stance": e.get("stance"),
            "votes": e.get("votes", 0),
            "comments": e.get("comments", 0),
            "top_comments": e.get("top_comments", []),
            "excerpt": e.get("excerpt", ""),
            "url": e.get("url", ""),
            "source": e.get("source", ""),
        }
        for e in evidence
    ]


def _remember(state: dict) -> str:
    session_id = uuid.uuid4().hex
    SESSIONS[session_id] = {"state": state}
    while len(SESSIONS) > MAX_SESSIONS:
        SESSIONS.pop(next(iter(SESSIONS)))
    return session_id


@app.get("/api/health")
async def health() -> dict:
    return {
        "status": "ok",
        "service": "看山调解员Agent",
        "llm": config.llm_status(),
        "zhihu": config.zhihu_status(),
        "zhihu_oauth": config.zhihu_oauth_status(),
        "capabilities": {
            "skills": len(skill_registry.registry.specs()),
            "rag_documents": rag_store.stats().get("documents", 0),
            "mcp_tools": len(skill_registry.registry.mcp_tools()),
        },
    }


@app.get("/api/metrics/tokens")
async def metrics_tokens() -> dict:
    from backend.rag import retriever as rag_retriever
    from backend.services import context_manager, json_utils, llm_cache, token_budget
    from backend.tools import executor

    return {
        "tokens": token_budget.snapshot(),
        "cache": llm_cache.stats(),
        "json": json_utils.stats(),
        "tools": executor.stats(),
        "context": context_manager.stats(),
        "rag": rag_retriever.stats(),
    }


@app.get("/api/capabilities/overview")
async def capabilities_overview() -> dict:
    return {
        "agent": "看山调解员",
        "skills": skill_registry.registry.specs(),
        "rag": rag_store.stats(),
        "mcp": mcp_gateway.info(),
        "memory": {"engine": "json", "scope": "user_id"},
        "sessions": {"engine": "in-memory", "persistent_memory": True},
    }


@app.get("/api/skills")
async def list_skills() -> dict:
    return {"items": skill_registry.registry.specs(), "count": len(skill_registry.registry.specs())}


@app.post("/api/skills/{name}/run")
async def run_skill(name: str, req: SkillRunRequest) -> dict:
    result = skill_registry.registry.run(name, req.arguments)
    return result.to_dict()


@app.get("/api/rag/stats")
async def rag_stats() -> dict:
    return rag_store.stats()


@app.get("/api/rag/docs")
async def rag_docs() -> dict:
    docs = rag_store.list_docs()
    return {"items": docs, "count": len(docs)}


@app.get("/api/rag/search")
async def rag_search_get(q: str, top_k: int = 3) -> dict:
    hits = rag_store.search(q, top_k=top_k)
    return {"query": q, "hits": hits, "count": len(hits)}


@app.post("/api/rag/search")
async def rag_search_post(req: RagSearchRequest) -> dict:
    hits = rag_store.search(req.query, top_k=req.top_k)
    return {"query": req.query, "hits": hits, "count": len(hits)}


@app.post("/api/rag/ask")
async def rag_ask(req: RagAskRequest) -> dict:
    return rag_engine.answer(req.query, top_k=req.top_k)


@app.post("/api/rag/ingest")
async def rag_ingest(file: UploadFile = File(...), category: str = "上传文档") -> dict:
    data = await file.read()
    added = rag_engine.ingest_upload(file.filename or "upload.txt", data, category=category)
    return {
        "filename": file.filename,
        "added_chunks": added,
        "stats": rag_store.stats(),
    }


@app.post("/api/rag/reload")
async def rag_reload() -> dict:
    return rag_store.reload()


@app.get("/api/rag/health")
async def rag_health() -> dict:
    return {"status": "ok", "rag": rag_store.stats()}


@app.get("/api/rag/doc")
async def rag_doc(doc_id: str) -> dict:
    doc = rag_engine.get_store().get_document(doc_id)
    if not doc:
        return {"error": "not_found", "doc_id": doc_id}
    return doc


@app.post("/api/agent/classify")
async def agent_classify(req: AgentTextRequest) -> dict:
    return intent_router.classify(req.text, req.context)


@app.post("/api/agent/dispatch")
async def agent_dispatch(req: AgentTextRequest) -> dict:
    return intent_router.dispatch(req.text, req.context)


@app.get("/api/agent/intents")
async def agent_intents() -> dict:
    return {"items": intent_router.list_intents()}


@app.get("/api/agent/metrics")
async def agent_metrics() -> dict:
    return intent_router.metrics_snapshot()


@app.get("/api/tools")
async def list_tools() -> dict:
    return {"items": agent_tools.list_tools()}


@app.post("/api/tools/execute")
async def execute_tool(req: ToolExecRequest) -> dict:
    return agent_tools.execute(req.name, req.args, approved=req.approved)


@app.get("/api/mcp/info")
async def mcp_info() -> dict:
    return mcp_gateway.info()


@app.post("/api/mcp")
async def mcp_endpoint(req: Request) -> JSONResponse:
    try:
        payload = await req.json()
    except Exception:
        return JSONResponse(
            {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "Parse error"}},
            status_code=400,
        )
    if isinstance(payload, list):
        return JSONResponse([mcp_gateway.handle(item) for item in payload])
    return JSONResponse(mcp_gateway.handle(payload))


@app.get("/api/workspace/tree")
async def workspace_tree(path: str = ".", depth: int = 2) -> dict:
    """返回项目工作目录的目录树（限制深度，屏蔽敏感目录），供思考模式右栏「结构目录」使用。"""
    depth = max(1, min(depth, 4))

    def walk(rel: str, level: int) -> dict:
        data = think_agent._fs_list({"path": rel})
        node = {"name": Path(data["path"]).name or ".", "path": data["path"], "type": "dir", "children": []}
        for entry in data["entries"]:
            child = entry["name"] if data["path"] in (".", "") else data["path"].rstrip("/") + "/" + entry["name"]
            if entry["type"] == "dir":
                sub = {"name": entry["name"], "path": child, "type": "dir", "children": []}
                if level < depth:
                    try:
                        sub = walk(child, level + 1)
                    except Exception:  # noqa: BLE001 - 子目录无权限/异常时降级为空
                        pass
                node["children"].append(sub)
            else:
                node["children"].append(
                    {"name": entry["name"], "path": child, "type": "file", "size": entry.get("size", 0)}
                )
        return node

    try:
        return walk((path or ".").strip() or ".", 1)
    except Exception as exc:  # noqa: BLE001
        return JSONResponse(status_code=400, content={"error": str(exc)})


@app.get("/api/workspace/file")
async def workspace_file(path: str) -> dict:
    """读取工作目录内文本文件内容（复用思考模式的安全边界与敏感文件屏蔽）。"""
    try:
        return think_agent._fs_read({"path": path})
    except Exception as exc:  # noqa: BLE001
        return JSONResponse(status_code=400, content={"error": str(exc)})


@app.get("/api/session/{session_id}")
async def get_session(session_id: str) -> dict:
    return session_store.public_view(session_store.get(session_id))


@app.get("/api/auth/config")
async def auth_config() -> dict:
    return {
        "provider": "zhihu",
        "oauth_enabled": config.zhihu_oauth_enabled(),
        "demo_login": True,
        "redirect_uri": config.ZHIHU_OAUTH_REDIRECT_URI,
        "authorize_url": config.ZHIHU_OAUTH_AUTHORIZE_URL,
    }


@app.get("/api/auth/zhihu/login")
async def zhihu_login() -> RedirectResponse:
    if not config.zhihu_oauth_enabled():
        return RedirectResponse("/?auth=unconfigured", status_code=302)
    state = secrets.token_urlsafe(24)
    response = RedirectResponse(zhihu_oauth.authorize_url(state), status_code=302)
    response.set_cookie(
        config.OAUTH_STATE_COOKIE,
        state,
        max_age=600,
        httponly=True,
        samesite="lax",
    )
    return response


@app.get("/api/auth/zhihu/callback")
async def zhihu_callback(request: Request) -> RedirectResponse:
    error = request.query_params.get("error", "")
    if error:
        reason = urllib.parse.quote(request.query_params.get("error_description", error))
        return RedirectResponse(f"/?auth=error&reason={reason}", status_code=302)
    code = request.query_params.get("code", "")
    state = request.query_params.get("state", "")
    expected_state = request.cookies.get(config.OAUTH_STATE_COOKIE, "")
    if not code or not state or not expected_state or not hmac.compare_digest(state, expected_state):
        return RedirectResponse("/?auth=error&reason=invalid_state", status_code=302)
    try:
        user = zhihu_oauth.login_with_code(code)
    except Exception as exc:  # noqa: BLE001
        reason = urllib.parse.quote(str(exc)[:160])
        return RedirectResponse(f"/?auth=error&reason={reason}", status_code=302)
    response = RedirectResponse("/?auth=ok", status_code=302)
    _set_session(response, user)
    response.delete_cookie(config.OAUTH_STATE_COOKIE)
    return response


@app.get("/api/auth/zhihu/me")
async def zhihu_me(request: Request) -> dict:
    user = _read_session(request)
    if not user:
        return {"logged_in": False}
    return {"logged_in": True, **user}


@app.post("/api/auth/zhihu/logout")
async def zhihu_logout() -> JSONResponse:
    response = JSONResponse({"ok": True})
    response.delete_cookie(config.SESSION_COOKIE)
    return response


@app.post("/api/auth/dev-login")
async def dev_login(req: DevLoginRequest) -> JSONResponse:
    nickname = (req.nickname or "").strip() or "知友"
    user = {
        "user_id": "dev:" + hashlib.sha256(nickname.encode("utf-8")).hexdigest()[:16],
        "nickname": nickname,
        "avatar_url": "",
        "provider": "demo",
    }
    response = JSONResponse({"logged_in": True, **user})
    _set_session(response, user)
    return response


@app.get("/api/memory")
async def get_memory(user_id: str = "", nickname: str = "知友") -> dict:
    resolved = _resolve_user_id(user_id, nickname)
    return memory_store.public_view(resolved)


@app.delete("/api/memory")
async def delete_memory(user_id: str = "", nickname: str = "知友") -> dict:
    resolved = _resolve_user_id(user_id, nickname)
    memory_store.clear(resolved)
    return {"ok": True}


@app.get("/api/hot")
async def hot(limit: int = 10) -> dict:
    return {"enabled": config.zhihu_enabled(), "items": zhihu_client.hot_list(limit)}


@app.post("/api/prepare")
async def prepare(req: PrepareRequest):
    user_id = _resolve_user_id(req.user_id, req.nickname)
    memory_context = memory_store.context_for_prompt(user_id)
    original_message = req.message.strip()
    effective_message = memory_store.resolve_reference(user_id, original_message)
    state = {
        "topic": effective_message,
        "raw_topic": effective_message,
        "nickname": req.nickname,
        "user_id": user_id,
        "memory_context": memory_context,
        "user_stance": req.user_stance or "neutral",
        "clarify_context": req.clarify_context.strip(),
        "hot_summary": req.hot_summary.strip(),
    }
    thoughts: list[dict] = []

    async for update in prepare_graph.astream(state, stream_mode="updates"):
        for node, payload in update.items():
            payload = payload or {}
            if payload.get("thought"):
                thoughts.append({"node": node, "text": payload["thought"]})
            state.update(payload)
            if node == "router" and payload.get("need_clarify"):
                question = payload.get("clarify_question", "")
                memory_store.record_turn(
                    user_id,
                    req.nickname,
                    original_message,
                    question,
                    topic=effective_message,
                    stance=req.user_stance or "neutral",
                )
                return {
                    "type": "clarify",
                    "question": question,
                    "thoughts": thoughts,
                    "safety": payload.get("safety_note", ""),
                }

    intent = state.get("intent", "debate")
    if intent in ("qa", "chat", "gossip"):
        answer = state.get("answer", "")
        memory_store.record_turn(
            user_id,
            req.nickname,
            original_message,
            answer,
            topic=effective_message,
            stance=req.user_stance or "neutral",
        )
        return {
            "type": intent,
            "answer": answer,
            "thoughts": thoughts,
            "safety": state.get("safety_note", ""),
        }

    evidence = state.get("evidence", [])

    sources = {e.get("source") for e in evidence}
    data_source = "real" if "search" in sources else ("hot" if sources == {"hot"} else "mock")

    if state.get("no_data") or not evidence:
        message = "看山没找到知友们的深度讨论"
        memory_store.record_turn(
            user_id,
            req.nickname,
            original_message,
            message,
            topic=effective_message,
            stance=req.user_stance or "neutral",
        )
        return {
            "type": "no_data",
            "message": message,
            "thoughts": thoughts,
            "safety": state.get("safety_note", ""),
        }

    memory_store.record_turn(
        user_id,
        req.nickname,
        original_message,
        f"看山找到 {len(evidence)} 条相关讨论，等待你确认后生成报告。",
        topic=state.get("topic") or effective_message,
        stance=req.user_stance or "neutral",
    )
    session_id = _remember(state)
    return {
        "type": "evidence",
        "session_id": session_id,
        "topic": state.get("topic", ""),
        "plan": state.get("plan", []),
        "rounds": state.get("research_round", 1),
        "spectrum": _spectrum(evidence),
        "evidence": _preview(evidence),
        "thoughts": thoughts,
        "safety": {"flagged": state.get("safety_flag", False), "note": state.get("safety_note", "")},
        "data_source": data_source,
        "zhihu_error": zhihu_client.get_last_error(),
    }


@app.post("/api/confirm")
async def confirm(req: ConfirmRequest) -> StreamingResponse:
    session = SESSIONS.get(req.session_id)
    if not session:
        return JSONResponse({"error": "会话已过期，请重新提问"}, status_code=404)

    state = dict(session["state"])
    state["evidence"] = list(state.get("evidence", []))
    user_id = _resolve_user_id(req.user_id or state.get("user_id", ""), req.nickname)
    state["user_id"] = user_id
    if req.user_stance:
        state["user_stance"] = req.user_stance
    supplement = (req.supplement or "").strip()
    if supplement:
        seen = {e.get("id") for e in state["evidence"]}
        for e in zhihu_client.search(supplement):
            if e.get("id") not in seen:
                state["evidence"].append(e)
                seen.add(e.get("id"))

    async def event_stream() -> AsyncIterator[str]:
        yield _sse("stage", {"stage": "analyst", "text": "看山开始分析已确认的证据…"})
        report: dict | None = None
        narration = ""
        pending_rework = False
        try:
            async for update in confirm_graph.astream(state, stream_mode="updates"):
                for node, payload in update.items():
                    payload = payload or {}
                    thought = payload.get("thought")
                    if thought:
                        yield _sse("thought", {"node": node, "text": thought})

                    if node == "analyst":
                        if pending_rework:
                            yield _sse("stage", {"stage": "analyst", "text": "看山根据自查意见，正在返工重写…"})
                            pending_rework = False
                        else:
                            yield _sse("stage", {"stage": "analyst", "text": "看山正在解剖逻辑、给情绪降温…"})
                    elif node == "critic":
                        note = (payload.get("critic") or {}).get("note")
                        if note:
                            yield _sse("stage", {"stage": "critic", "text": note})
                        if payload.get("needs_rework"):
                            pending_rework = True
                            yield _sse("rework", {"reason": payload.get("feedback", "")})
                    elif node == "writer":
                        narration = payload.get("narration", "")
                        report = payload.get("report")

            yield _sse("stage", {"stage": "writer", "text": "看山正在组织语言…"})
            async for token in stream_text(narration):
                yield _sse("token", {"text": token})
            if report is not None:
                memory_store.attach_report(user_id, state.get("topic", ""), report)
                yield _sse("report", report)
            yield _sse("done", {"ok": True})
        except Exception as exc:  # noqa: BLE001
            yield _sse("error", {"message": str(exc)})
        finally:
            SESSIONS.pop(req.session_id, None)

    return StreamingResponse(
        event_stream(),
        media_type="text/event-stream; charset=utf-8",
        headers={"Cache-Control": "no-cache", "Connection": "keep-alive", "X-Accel-Buffering": "no"},
    )


def _rag_text_from_hits(hits: list[dict]) -> str:
    if not hits:
        return ""
    lines = ["以下是内部调解知识库检索结果，仅作为分析框架，不可当作知乎事实证据："]
    for hit in hits:
        lines.append(f"[{hit.get('id')}] {hit.get('title')}（{hit.get('category')}）：{hit.get('content')}")
    return "\n".join(lines)


def _rag_citations(hits: list[dict]) -> list[dict]:
    return [
        {
            "id": hit.get("id"),
            "title": hit.get("title"),
            "category": hit.get("category"),
            "score": hit.get("score"),
        }
        for hit in hits
    ]


def _report_summary(report: dict | None) -> dict:
    report = report or {}
    return {
        "topic": report.get("topic"),
        "pro": report.get("pro") or [],
        "con": report.get("con") or [],
        "fallacies": report.get("fallacies") or [],
        "emotion": report.get("emotion") or {},
        "reflection": report.get("reflection", ""),
        "reply_script": report.get("reply_script", ""),
        "rag_citations": report.get("rag_citations") or [],
    }


def _evidence_summary(evidence: list[dict], limit: int = 8) -> list[dict]:
    return [
        {
            "title": item.get("title", ""),
            "author": item.get("author", ""),
            "stance": item.get("stance", "neutral"),
            "votes": item.get("votes", 0),
            "excerpt": item.get("excerpt", "")[:320],
            "url": item.get("url", ""),
        }
        for item in evidence[:limit]
    ]


async def _stream_graph(graph, init_state: dict):
    state = dict(init_state)
    pending_rework = False
    async for update in graph.astream(init_state, stream_mode="updates"):
        for node, payload in update.items():
            payload = payload or {}
            state.update(payload)
            thought = payload.get("thought")
            if thought:
                yield ("event", "thought", {"node": node, "text": thought})
            for trace in payload.get("skill_traces") or []:
                yield ("event", "skill", trace)
            if node == "router":
                if payload.get("safety_flag") and payload.get("safety_note"):
                    yield ("event", "stage", {"stage": "safety", "text": payload["safety_note"]})
                if not payload.get("need_clarify"):
                    yield ("event", "stage", {"stage": "router", "text": "看山正在拆解任务…"})
            elif node in ("answer", "chat", "gossip"):
                yield ("event", "stage", {"stage": node, "text": "看山正在整理回答…"})
            elif node == "planner":
                yield ("event", "plan", {"steps": payload.get("plan", [])})
                yield ("event", "stage", {"stage": "planner", "text": "看山已列出行动计划，开始执行"})
            elif node == "researcher":
                rnd = payload.get("research_round", 1)
                total = len(payload.get("evidence", []))
                notes = payload.get("research_notes") or []
                yield ("event", "round", {"round": rnd, "total": total, "note": notes[-1] if notes else ""})
                if payload.get("no_data"):
                    yield ("event", "stage", {"stage": "researcher", "text": "知乎里没找到相关讨论…"})
                else:
                    yield ("event", "stage", {"stage": "researcher", "text": f"第 {rnd} 轮检索完成，累计 {total} 条讨论"})
            elif node == "assess":
                if payload.get("next_action") == "continue":
                    yield ("event", "stage", {"stage": "assess", "text": "证据还不够均衡，看山自动补搜…"})
                else:
                    yield ("event", "stage", {"stage": "assess", "text": "证据足够了，看山开始分析…"})
            elif node == "analyst":
                if pending_rework:
                    yield ("event", "stage", {"stage": "analyst", "text": "看山根据自查意见，正在返工重写…"})
                    pending_rework = False
                else:
                    yield ("event", "stage", {"stage": "analyst", "text": "看山正在解剖逻辑、给情绪降温…"})
            elif node == "critic":
                note = (payload.get("critic") or {}).get("note")
                if note:
                    yield ("event", "stage", {"stage": "critic", "text": note})
                if payload.get("needs_rework"):
                    pending_rework = True
                    yield ("event", "rework", {"reason": payload.get("feedback", "")})
            elif node == "writer":
                yield ("event", "stage", {"stage": "writer", "text": "看山正在组织语言…"})
    yield ("final", "", state)


async def _stream_text(text: str):
    async for token in stream_text(text or ""):
        yield ("event", "token", {"text": token})


THINK_SYSTEM = (
    "你是「看山」的思考模式 agent，可以和用户进行长对话并记住多轮上下文。"
    "当任务需要了解项目文件或运行环境时，你可以调用受控工具：fs_list、fs_read、fs_write、shell_run。"
    "fs_list / fs_read 会自动执行；fs_write / shell_run 属于敏感操作，必须先向用户说明并等待批准，不能假设已执行。"
    "所有工具仅能作用于项目工作目录。回答用简体中文，简洁、分点、可执行。"
)


def _think_memory_id(user_id: str) -> str:
    return (user_id or "guest") + "#think"


@app.post("/api/think/chat_legacy")
async def think_chat_legacy(req: ThinkChatRequest) -> StreamingResponse:
    async def event_stream() -> AsyncIterator[str]:
        yield _sse("mode", {"mode": "thinking"})
        user_id = _resolve_user_id(req.user_id, req.nickname)
        mem_id = _think_memory_id(user_id)
        message = (req.message or "").strip()
        if not message:
            yield _sse("done", {"ok": True})
            return
        history = req.messages if isinstance(req.messages, list) else []
        mem_ctx = memory_store.context_for_prompt(mem_id, limit=6, query=message)
        system = THINK_SYSTEM + (("\n\n" + mem_ctx) if mem_ctx else "")
        messages: list[dict] = [{"role": "system", "content": system}]
        for item in history[-20:]:
            if (
                isinstance(item, dict)
                and item.get("role") in ("user", "assistant")
                and isinstance(item.get("content"), str)
            ):
                messages.append({"role": item["role"], "content": item["content"]})
        messages.append({"role": "user", "content": message})

        if not llm.enabled():
            async for kind, event, data in _stream_text(
                "思考模式需要启用大模型（DEEPSEEK_API_KEY）。当前为演示降级回复。"
            ):
                yield _sse(event, data)
            yield _sse("done", {"ok": True, "degraded": True})
            return

        yield _sse("stage", {"stage": "thinking", "text": "看山正在思考…"})
        final_text = ""
        for _ in range(3):
            try:
                resp = await asyncio.to_thread(
                    llm.chat, messages, temperature=0.5, tools=think_agent.TOOLS, tool_choice="auto"
                )
            except Exception as exc:  # noqa: BLE001 - 需要把错误反馈给前端
                yield _sse("error", {"message": str(exc)})
                yield _sse("done", {"ok": False})
                return
            msg = resp.choices[0].message
            calls = list(msg.tool_calls or [])
            assistant_entry: dict = {"role": "assistant", "content": msg.content or ""}
            if calls:
                assistant_entry["tool_calls"] = [
                    {
                        "id": tc.id,
                        "type": "function",
                        "function": {"name": tc.function.name, "arguments": tc.function.arguments or "{}"},
                    }
                    for tc in calls
                ]
            messages.append(assistant_entry)
            if not calls:
                final_text = (msg.content or "").strip()
                break
            for tc in calls:
                name = tc.function.name
                try:
                    args = json.loads(tc.function.arguments or "{}")
                except Exception:  # noqa: BLE001 - 参数非法时按空处理
                    args = {}
                if think_agent.is_sensitive(name):
                    yield _sse(
                        "approval",
                        {
                            "tool_call_id": tc.id,
                            "name": name,
                            "title": think_agent.title(name),
                            "arguments": args,
                        },
                    )
                    messages.append(
                        {
                            "role": "tool",
                            "tool_call_id": tc.id,
                            "content": json.dumps(
                                {"status": "pending_approval", "message": "该操作需要用户批准，尚未执行"},
                                ensure_ascii=False,
                            ),
                        }
                    )
                else:
                    result = think_agent.run_tool(name, args)
                    yield _sse(
                        "tool",
                        {
                            "tool_call_id": tc.id,
                            "name": name,
                            "title": think_agent.title(name),
                            "arguments": args,
                            "ok": result["ok"],
                            "summary": result["summary"],
                            "data": result.get("data", {}),
                        },
                    )
                    messages.append(
                        {
                            "role": "tool",
                            "tool_call_id": tc.id,
                            "content": json.dumps(result, ensure_ascii=False)[:6000],
                        }
                    )
        if not final_text:
            try:
                resp = await asyncio.to_thread(llm.chat, messages, temperature=0.4)
                final_text = (resp.choices[0].message.content or "").strip()
            except Exception:  # noqa: BLE001 - 兜底文案
                final_text = "已完成工具调用，详见右侧轨迹。"
        async for kind, event, data in _stream_text(final_text):
            yield _sse(event, data)
        memory_store.record_turn(mem_id, req.nickname, message, final_text)
        yield _sse("done", {"ok": True, "mode": "thinking"})

    return StreamingResponse(event_stream(), media_type="text/event-stream")


THINK_SESSIONS: dict[str, dict] = {}
THINK_MAX_SESSIONS = 60


def _think_save(state: dict) -> None:
    THINK_SESSIONS[state["session_id"]] = state
    while len(THINK_SESSIONS) > THINK_MAX_SESSIONS:
        THINK_SESSIONS.pop(next(iter(THINK_SESSIONS)))


@app.post("/api/think/chat")
async def think_chat(req: ThinkChatRequest) -> StreamingResponse:
    async def event_stream() -> AsyncIterator[str]:
        yield _sse("mode", {"mode": "thinking"})
        user_id = _resolve_user_id(req.user_id, req.nickname)
        mem_id = _think_memory_id(user_id)
        message = (req.message or "").strip()
        if not message:
            yield _sse("done", {"ok": True})
            return
        history = req.messages if isinstance(req.messages, list) else []
        used_buffer = False
        if not history:
            stored_history = session_buffer.history_for(mem_id)
            if stored_history:
                history = stored_history
                used_buffer = True
        mem_ctx = memory_store.context_for_prompt(mem_id, limit=6, query=message)
        if used_buffer:
            buffered_summary = session_buffer.summary_for(mem_id)
            if buffered_summary:
                mem_ctx = (buffered_summary + "\n\n" + mem_ctx).strip()
        intent = await asyncio.to_thread(think_agent.classify_intent, message, mem_ctx)
        yield _sse("intent", intent)
        if not llm.enabled():
            async for kind, event, data in _stream_text("思考模式需要启用大模型（DEEPSEEK_API_KEY）。"):
                yield _sse(event, data)
            yield _sse("done", {"ok": True, "degraded": True})
            return
        session_id = uuid.uuid4().hex
        state = think_agent.build_state(session_id, user_id, req.nickname, message, history, mem_ctx, intent)
        _think_save(state)
        yield _sse("session", {"session_id": session_id, "status": "running"})
        async for event, data in think_agent.think_loop(state):
            yield _sse(event, data)
        if state.get("pending"):
            yield _sse("session", {"session_id": session_id, "status": "need_approval"})
            yield _sse("done", {"ok": True, "paused": True})
            return
        final = state.get("final", "")
        async for kind, event, data in _stream_text(final):
            yield _sse(event, data)
        memory_store.record_turn(mem_id, req.nickname, message, final)
        session_buffer.append(mem_id, message, final, meta={"user_id": user_id})
        yield _sse("done", {"ok": True, "mode": "thinking"})

    return StreamingResponse(event_stream(), media_type="text/event-stream")


@app.post("/api/think/approve")
async def think_approve(req: ThinkApproveRequest) -> StreamingResponse:
    session_id = (req.session_id or "").strip()

    async def event_stream() -> AsyncIterator[str]:
        yield _sse("mode", {"mode": "thinking"})
        state = THINK_SESSIONS.get(session_id) or checkpoint_store.load(session_id)
        if not state:
            yield _sse("error", {"message": "会话已过期，请重新发起"})
            yield _sse("done", {"ok": False})
            return
        pending = state.get("pending")
        if not pending or pending.get("tool_call_id") != req.tool_call_id:
            yield _sse("error", {"message": "待批准的操作不存在或已处理"})
            yield _sse("done", {"ok": False})
            return
        if req.approved:
            state["approved_calls"][req.tool_call_id] = True
            result = think_agent.run_tool(pending["name"], pending["arguments"])
            for log in think_agent.run_hooks(
                "after_tool",
                {"name": pending["name"], "ok": result["ok"], "summary": result["summary"]},
            ):
                yield _sse("hook", log)
            yield _sse(
                "tool",
                {
                    "tool_call_id": req.tool_call_id,
                    "name": pending["name"],
                    "title": pending["title"],
                    "arguments": pending["arguments"],
                    "ok": result["ok"],
                    "summary": result["summary"],
                    "data": result.get("data", {}),
                },
            )
            state["messages"].append(
                {
                    "role": "tool",
                    "tool_call_id": req.tool_call_id,
                    "content": json.dumps(result, ensure_ascii=False)[:6000],
                }
            )
        else:
            state["messages"].append(
                {
                    "role": "tool",
                    "tool_call_id": req.tool_call_id,
                    "content": json.dumps({"status": "rejected_by_user"}, ensure_ascii=False),
                }
            )
            yield _sse(
                "hook",
                {"phase": "before_tool", "hook": "user_rejected", "result": {"name": pending["name"]}},
            )
        state["pending"] = None
        async for event, data in think_agent.think_loop(state):
            yield _sse(event, data)
        if state.get("pending"):
            yield _sse("session", {"session_id": session_id, "status": "need_approval"})
            yield _sse("done", {"ok": True, "paused": True})
            return
        final = state.get("final", "")
        async for kind, event, data in _stream_text(final):
            yield _sse(event, data)
        memory_store.record_turn(
            _think_memory_id(state.get("user_id", "")),
            state.get("nickname", "知友"),
            state.get("message", ""),
            final,
        )
        session_buffer.append(
            _think_memory_id(state.get("user_id", "")),
            state.get("message", ""),
            final,
            meta={"user_id": state.get("user_id", "")},
        )
        yield _sse("done", {"ok": True, "mode": "thinking"})

    return StreamingResponse(event_stream(), media_type="text/event-stream")


@app.post("/api/think/tool")
async def think_tool(req: ThinkToolRequest) -> dict:
    name = (req.name or "").strip()
    arguments = req.arguments if isinstance(req.arguments, dict) else {}
    if think_agent.is_sensitive(name) and not req.approved:
        return {"ok": False, "requires_approval": True, "name": name, "summary": "该操作需要用户批准"}
    return think_agent.run_tool(name, arguments)


@app.post("/api/chat")
async def chat(req: ChatRequest) -> StreamingResponse:
    async def event_stream() -> AsyncIterator[str]:
        yield _sse("mode", {"mode": req.mode})
        if req.mode == "thinking":
            yield _sse("stage", {"stage": "thinking", "text": "思考模式 · 推理链路正在搭建"})
            placeholder = (
                "思考模式界面已就绪，推理能力正在补充中。"
                "你可以先切换到「检索模式」，输入话题查看看山的检索报告。"
            )
            async for kind, event, data in _stream_text(placeholder):
                yield _sse(event, data)
            yield _sse("done", {"ok": True, "mode": "thinking"})
            return
        yield _sse("stage", {"stage": "router", "text": "看山正在理解你的问题…"})
        user_id = _resolve_user_id(req.user_id, req.nickname)
        original_message = req.message.strip()
        session = session_store.get(req.session_id) if req.session_id else None
        try:
            if not session:
                effective_message = memory_store.resolve_reference(user_id, original_message)
                init_state = {
                    "topic": effective_message,
                    "raw_topic": effective_message,
                    "nickname": req.nickname,
                    "user_id": user_id,
                    "memory_context": memory_store.context_for_prompt(user_id),
                    "user_stance": req.user_stance or "neutral",
                    "clarify_context": req.clarify_context.strip(),
                }
                final_state: dict = {}
                async for kind, event, data in _stream_graph(app_graph, init_state):
                    if kind == "event":
                        yield _sse(event, data)
                    else:
                        final_state = data

                if final_state.get("need_clarify"):
                    question = final_state.get("clarify_question", "")
                    async for kind, event, data in _stream_text(question):
                        yield _sse(event, data)
                    memory_store.record_turn(
                        user_id, req.nickname, original_message, question,
                        topic=effective_message, stance=req.user_stance or "neutral",
                    )
                    yield _sse("clarify", {"question": question})
                    yield _sse("done", {"ok": True, "clarified": True})
                    return

                intent = final_state.get("intent", "debate")
                report = final_state.get("report")
                narration = final_state.get("narration", "")
                answer = final_state.get("answer", "")

                if report is None:
                    answer = answer or "看山在呢。你想继续聊这个话题，还是换一个？"
                    spoken = ""
                    async for kind, event, data in _stream_text(answer):
                        spoken += data.get("text", "")
                        yield _sse(event, data)
                    session = session_store.create(
                        user_id, req.nickname, effective_message, req.user_stance or "neutral"
                    )
                    session_store.update(
                        session["id"],
                        state=final_state,
                        evidence=final_state.get("evidence", []),
                        report=None,
                    )
                    session_store.append_message(session["id"], "user", original_message)
                    session_store.append_message(session["id"], "assistant", spoken)
                    memory_store.record_turn(
                        user_id, req.nickname, original_message, spoken,
                        topic=effective_message, stance=req.user_stance or "neutral",
                    )
                    yield _sse("session", {"session_id": session["id"], "topic": effective_message})
                    yield _sse("done", {"ok": True})
                    return

                session = session_store.create(
                    user_id, req.nickname, final_state.get("topic") or effective_message, req.user_stance or "neutral"
                )
                session_store.update(
                    session["id"],
                    state=final_state,
                    evidence=final_state.get("evidence", []),
                    report=report,
                )
                session_store.append_message(session["id"], "user", original_message)
                session_store.append_message(session["id"], "assistant", narration)
                memory_store.attach_report(user_id, final_state.get("topic") or effective_message, report)
                yield _sse("session", {"session_id": session["id"], "topic": final_state.get("topic")})
                async for kind, event, data in _stream_text(narration):
                    yield _sse(event, data)
                yield _sse("report", report)
                yield _sse("done", {"ok": True})
                return

            session_id = session["id"]
            conversation = session_store.conversation_context(session_id)
            memory_context = memory_store.context_for_prompt(user_id)
            intent = "question"
            if llm.enabled():
                try:
                    intent = llm_tasks.classify_turn(original_message, session.get("topic", ""), conversation)
                except Exception:
                    intent = "question"
            else:
                if any(word in original_message for word in ("再搜", "补充证据", "找点证据", "反方证据", "正方证据")):
                    intent = "deeper"
                elif any(word in original_message for word in ("换个话题", "新话题", "聊聊别的")):
                    intent = "new_topic"

            yield _sse("stage", {"stage": "explore", "text": "看山在理解你这轮追问，并调用能力层…"})
            rag_res = skill_registry.registry.run(
                "rag_search", {"query": f"{session.get('topic', '')} {original_message}", "top_k": 3}
            )
            yield _sse("skill", rag_res.to_dict(False))
            rag_hits = (rag_res.data or {}).get("hits", []) if rag_res.ok else []
            rag_context = _rag_text_from_hits(rag_hits)
            rag_citations = _rag_citations(rag_hits)

            if intent == "new_topic":
                effective_message = memory_store.resolve_reference(
                    user_id, _strip_new_topic_prefix(original_message)
                )
                init_state = {
                    "topic": effective_message,
                    "raw_topic": effective_message,
                    "nickname": req.nickname,
                    "user_id": user_id,
                    "memory_context": memory_context,
                    "user_stance": req.user_stance or "neutral",
                    "clarify_context": "",
                    "rag_context": rag_context,
                    "rag_citations": rag_citations,
                }
                final_state: dict = {}
                async for kind, event, data in _stream_graph(app_graph, init_state):
                    if kind == "event":
                        yield _sse(event, data)
                    else:
                        final_state = data
                report = final_state.get("report")
                narration = final_state.get("narration", "")
                if report is not None:
                    session_store.update(
                        session_id,
                        topic=final_state.get("topic") or effective_message,
                        state=final_state,
                        evidence=final_state.get("evidence", []),
                        report=report,
                    )
                    session_store.append_message(session_id, "user", original_message)
                    session_store.append_message(session_id, "assistant", narration)
                    memory_store.attach_report(user_id, final_state.get("topic") or effective_message, report)
                    yield _sse("session", {"session_id": session_id, "topic": final_state.get("topic")})
                    async for kind, event, data in _stream_text(narration):
                        yield _sse(event, data)
                    yield _sse("report", report)
                else:
                    answer = final_state.get("answer", "") or "看山没找到足够信息，换个说法再试试？"
                    session_store.append_message(session_id, "user", original_message)
                    session_store.append_message(session_id, "assistant", answer)
                    memory_store.record_turn(
                        user_id, req.nickname, original_message, answer,
                        topic=effective_message, stance=req.user_stance or "neutral",
                    )
                    async for kind, event, data in _stream_text(answer):
                        yield _sse(event, data)
                yield _sse("done", {"ok": True})
                return

            if intent == "deeper":
                yield _sse("stage", {"stage": "deeper", "text": "看山在补充检索证据，并准备更新右侧报告…"})
                search_query = f"{session.get('topic', '')} {original_message}"
                search_res = skill_registry.registry.run(
                    "zhihu_search", {"query": search_query, "top_k": 12}
                )
                yield _sse("skill", search_res.to_dict(False))
                extra_items = (search_res.data or {}).get("items", []) if search_res.ok else []
                state = dict(session.get("state") or {})
                existing = list(session.get("evidence") or [])
                seen = {item.get("id") for item in existing}
                for item in extra_items:
                    if item.get("id") not in seen:
                        existing.append(item)
                        seen.add(item.get("id"))
                state["evidence"] = existing
                state["no_data"] = len(existing) == 0
                state["needs_rework"] = False
                state["feedback"] = ""
                state["rework_count"] = 0
                state["rag_context"] = rag_context
                state["rag_citations"] = rag_citations
                final_state: dict = {}
                async for kind, event, data in _stream_graph(confirm_graph, state):
                    if kind == "event":
                        yield _sse(event, data)
                    else:
                        final_state = data
                report = final_state.get("report") or session.get("report")
                narration = final_state.get("narration", "")
                if report is not None:
                    session_store.update(
                        session_id,
                        state=final_state,
                        evidence=existing,
                        report=report,
                    )
                    memory_store.attach_report(user_id, session.get("topic", ""), report)
                    yield _sse("report", report)
                session_store.append_message(session_id, "user", original_message)
                session_store.append_message(session_id, "assistant", narration)
                async for kind, event, data in _stream_text(narration):
                    yield _sse(event, data)
                yield _sse("done", {"ok": True})
                return

            mem_res = skill_registry.registry.run("memory_lookup", {"user_id": user_id, "limit": 6})
            yield _sse("skill", mem_res.to_dict(False))
            context = {
                "topic": session.get("topic", ""),
                "stance": session.get("stance", "neutral"),
                "report": _report_summary(session.get("report")),
                "evidence": _evidence_summary(session.get("evidence") or []),
                "rag": rag_hits,
                "memory": memory_context,
                "conversation": conversation,
            }
            if llm.enabled():
                try:
                    answer = llm_tasks.answer_explore(original_message, context)
                except Exception as exc:
                    answer = f"看山刚才走神了：{exc}。不过关于「{session.get('topic', '')}」，你可以继续问我报告里的观点、谬误或证据。"
            else:
                answer = (
                    f"关于「{session.get('topic', '')}」，看山现在看到正方 {len((session.get('report') or {}).get('pro') or [])} 条、"
                    f"反方 {len((session.get('report') or {}).get('con') or [])} 条。你可以继续追问我某一条观点，或让我补充证据。"
                )
            spoken = ""
            async for kind, event, data in _stream_text(answer):
                spoken += data.get("text", "")
                yield _sse(event, data)
            session_store.append_message(session_id, "user", original_message)
            session_store.append_message(session_id, "assistant", spoken)
            memory_store.record_turn(
                user_id, req.nickname, original_message, spoken,
                topic=session.get("topic", ""), stance=req.user_stance or session.get("stance", "neutral"),
            )
            yield _sse("done", {"ok": True})
        except Exception as exc:  # noqa: BLE001
            yield _sse("error", {"message": str(exc)})

    return StreamingResponse(
        event_stream(),
        media_type="text/event-stream; charset=utf-8",
        headers={"Cache-Control": "no-cache", "Connection": "keep-alive", "X-Accel-Buffering": "no"},
    )


_FRONTEND_DIR = Path(__file__).resolve().parent.parent / "frontend"
if _FRONTEND_DIR.is_dir():
    app.mount("/", StaticFiles(directory=_FRONTEND_DIR, html=True), name="frontend")