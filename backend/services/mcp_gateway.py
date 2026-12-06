from __future__ import annotations

import json
from typing import Any

from backend.services import rag_store
from backend.services.skill_registry import registry

PROTOCOL_VERSION = "2024-11-05"
SERVER_INFO = {"name": "kanshan-capability-server", "version": "1.0.0"}


def _ok(request_id: Any, result: dict[str, Any]) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": request_id, "result": result}


def _error(request_id: Any, code: int, message: str) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": request_id, "error": {"code": code, "message": message}}


def info() -> dict[str, Any]:
    return {
        "server": SERVER_INFO,
        "protocol_version": PROTOCOL_VERSION,
        "transport": "http-jsonrpc",
        "endpoint": "/api/mcp",
        "tools": registry.mcp_tools(),
        "resources": rag_store.list_docs(),
        "capabilities": {"tools": {}, "resources": {}},
    }


def handle(payload: Any) -> dict[str, Any] | None:
    if not isinstance(payload, dict):
        return _error(None, -32600, "Invalid Request")
    request_id = payload.get("id")
    method = str(payload.get("method", ""))
    params = payload.get("params") if isinstance(payload.get("params"), dict) else {}

    if not method:
        return _error(request_id, -32600, "Missing method")

    if method == "initialize":
        return _ok(
            request_id,
            {
                "protocolVersion": PROTOCOL_VERSION,
                "serverInfo": SERVER_INFO,
                "capabilities": {"tools": {}, "resources": {}},
            },
        )
    if method == "notifications/initialized":
        return None
    if method == "ping":
        return _ok(request_id, {})
    if method == "tools/list":
        return _ok(request_id, {"tools": registry.mcp_tools()})
    if method == "tools/call":
        name = str(params.get("name", "")).strip()
        arguments = params.get("arguments") if isinstance(params.get("arguments"), dict) else {}
        result = registry.run(name, arguments)
        text = json.dumps(result.to_dict(), ensure_ascii=False)
        return _ok(
            request_id,
            {
                "content": [{"type": "text", "text": text}],
                "isError": not result.ok,
                "structuredContent": result.to_dict(),
            },
        )
    if method == "resources/list":
        resources = [
            {
                "uri": f"kanshan://rag/{doc.get('id')}",
                "name": doc.get("title", ""),
                "description": f"{doc.get('category', '')} · {'、'.join(doc.get('tags') or [])}",
                "mimeType": "application/json",
            }
            for doc in rag_store.list_docs()
        ]
        return _ok(request_id, {"resources": resources})
    if method == "resources/read":
        uri = str(params.get("uri", ""))
        doc_id = uri.rsplit("/", 1)[-1] if "/" in uri else uri
        doc = rag_store.get_doc(doc_id)
        if not doc:
            return _error(request_id, -32002, f"Resource not found: {uri}")
        return _ok(
            request_id,
            {
                "contents": [
                    {
                        "uri": uri,
                        "mimeType": "application/json",
                        "text": json.dumps(doc, ensure_ascii=False),
                    }
                ]
            },
        )
    return _error(request_id, -32601, f"Method not found: {method}")