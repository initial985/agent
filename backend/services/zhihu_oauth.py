from __future__ import annotations

import hashlib
from typing import Any
from urllib.parse import urlencode

import requests

from backend import config


def authorize_url(state: str) -> str:
    params = {
        "client_id": config.ZHIHU_OAUTH_CLIENT_ID,
        "redirect_uri": config.ZHIHU_OAUTH_REDIRECT_URI,
        "response_type": "code",
        "state": state,
    }
    if config.ZHIHU_OAUTH_SCOPE:
        params["scope"] = config.ZHIHU_OAUTH_SCOPE
    sep = "&" if "?" in config.ZHIHU_OAUTH_AUTHORIZE_URL else "?"
    return config.ZHIHU_OAUTH_AUTHORIZE_URL + sep + urlencode(params)


def _pick(data: Any, keys: tuple[str, ...]) -> str:
    if isinstance(data, dict):
        for key in keys:
            value = data.get(key)
            if isinstance(value, (str, int)) and str(value).strip():
                return str(value).strip()
        for value in data.values():
            found = _pick(value, keys)
            if found:
                return found
    elif isinstance(data, list):
        for value in data:
            found = _pick(value, keys)
            if found:
                return found
    return ""


def _exchange_code(code: str) -> str:
    payload = {
        "grant_type": "authorization_code",
        "client_id": config.ZHIHU_OAUTH_CLIENT_ID,
        "client_secret": config.ZHIHU_OAUTH_CLIENT_SECRET,
        "code": code,
        "redirect_uri": config.ZHIHU_OAUTH_REDIRECT_URI,
    }
    resp = requests.post(
        config.ZHIHU_OAUTH_TOKEN_URL,
        data=payload,
        headers={"Accept": "application/json"},
        timeout=20,
    )
    if not resp.ok:
        raise RuntimeError(f"token endpoint HTTP {resp.status_code}: {resp.text[:200]}")
    data = resp.json()
    token = _pick(data, ("access_token", "accessToken", "token"))
    if not token:
        raise RuntimeError(f"token response missing access_token: {str(data)[:200]}")
    return token


def _fetch_userinfo(token: str) -> dict[str, Any]:
    resp = requests.get(
        config.ZHIHU_OAUTH_USERINFO_URL,
        headers={"Authorization": f"Bearer {token}", "Accept": "application/json"},
        timeout=20,
    )
    if not resp.ok:
        raise RuntimeError(f"userinfo endpoint HTTP {resp.status_code}: {resp.text[:200]}")
    data = resp.json()
    uid = _pick(data, ("uid", "id", "user_id", "userId", "url_token"))
    nickname = _pick(data, ("name", "nickname", "user_name", "userName", "title"))
    avatar = _pick(data, ("avatar_url", "avatarUrl", "avatar", "head_image"))
    profile_url = _pick(data, ("url", "profile_url", "profileUrl"))
    if not uid:
        uid = hashlib.sha256((nickname or token).encode("utf-8")).hexdigest()[:16]
    return {
        "user_id": f"zhihu:{uid}",
        "nickname": nickname or "知乎用户",
        "avatar_url": avatar,
        "profile_url": profile_url,
        "provider": "zhihu",
    }


def login_with_code(code: str) -> dict[str, Any]:
    return _fetch_userinfo(_exchange_code(code))