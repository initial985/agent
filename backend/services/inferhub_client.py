"""CodeArts / inferhub（OpenAI 兼容）模型网关客户端。

支持两种鉴权：
- Bearer：INFERHUB_API_KEY 直接作为 Authorization: Bearer <key>
- 华为云 AK/SK 签名：SDK-HMAC-SHA256（需 INFERHUB_USE_SIGNATURE 显式开启）

请求体/响应体均为 OpenAI Chat Completions 格式，便于与 DeepSeek 通道共用。
"""

from __future__ import annotations

import datetime
import hashlib
import hmac
import json
from urllib.parse import quote, unquote, urlparse

import requests

from backend import config


def _sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _canonical_uri(path: str) -> str:
    """按华为云 APIG 规范对各路径段做百分号编码（保留 / 与 ~）。"""
    segments = unquote(path).split("/")
    return "/".join(quote(seg, safe="~") for seg in segments)


def sign_headers(
    method: str,
    url: str,
    headers: dict,
    body: bytes,
    access_key: str,
    secret_key: str,
) -> dict:
    """生成华为云 APIG AK/SK 签名所需的请求头。"""
    parsed = urlparse(url)
    canonical_uri = _canonical_uri(parsed.path or "/")
    timestamp = datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%dT%H%M%SZ")

    lower_headers = {k.lower(): v for k, v in headers.items()}
    lower_headers["host"] = parsed.hostname
    lower_headers["x-sdk-date"] = timestamp
    signed_headers = ";".join(sorted(lower_headers))
    canonical_headers = "".join(
        f"{k}:{lower_headers[k]}\n" for k in sorted(lower_headers)
    )

    canonical_request = "\n".join(
        [method, canonical_uri, parsed.query, canonical_headers, signed_headers, _sha256_hex(body)]
    )
    string_to_sign = (
        "SDK-HMAC-SHA256\n" + timestamp + "\n" + _sha256_hex(canonical_request.encode("utf-8"))
    )
    signature = hmac.new(
        secret_key.encode("utf-8"), string_to_sign.encode("utf-8"), hashlib.sha256
    ).hexdigest()

    signed = dict(headers)
    signed["Host"] = parsed.hostname
    signed["X-Sdk-Date"] = timestamp
    signed["Authorization"] = (
        f"SDK-HMAC-SHA256 Access={access_key}, "
        f"SignedHeaders={signed_headers}, Signature={signature}"
    )
    return signed


def build_url() -> str:
    base = config.inferhub_base_url().rstrip("/")
    path = config.INFERHUB_CHAT_PATH.lstrip("/")
    return f"{base}/{path}" if base else ""


def _timeout() -> float:
    try:
        return float(config.INFERHUB_TIMEOUT)
    except (TypeError, ValueError):
        return 60.0


def chat_completions(payload: dict) -> dict:
    """调用 inferhub 的 /chat/completions，返回解析后的 JSON（OpenAI 格式）。"""
    url = build_url()
    if not url.startswith("http"):
        raise RuntimeError("inferhub 网关地址未配置（INFERHUB_BASE_URL）")

    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    headers = {"Content-Type": "application/json"}

    auth_mode = config.inferhub_auth_mode()
    if auth_mode == "bearer":
        headers["Authorization"] = "Bearer " + config.INFERHUB_API_KEY
    elif auth_mode == "signature":
        headers = sign_headers(
            "POST",
            url,
            headers,
            body,
            config.INFERHUB_ACCESS_KEY,
            config.INFERHUB_SECRET_KEY,
        )
    else:
        raise RuntimeError("inferhub 凭证未配置（INFERHUB_API_KEY 或 AK/SK）")

    resp = requests.post(url, headers=headers, data=body, timeout=_timeout())
    if resp.status_code != 200:
        raise RuntimeError(f"inferhub HTTP {resp.status_code}: {resp.text[:300]}")
    return resp.json()