"""运行配置：从 .env 读取 DeepSeek 与知乎开放平台配置。"""

from __future__ import annotations

import os
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent
load_dotenv(ROOT / ".env")

DEEPSEEK_API_KEY = os.getenv("DEEPSEEK_API_KEY", "").strip()
DEEPSEEK_BASE_URL = os.getenv("DEEPSEEK_BASE_URL", "https://api.deepseek.com").strip()
DEEPSEEK_MODEL = os.getenv("DEEPSEEK_MODEL", "deepseek-chat").strip()
LLM_MODE = os.getenv("ENABLE_LLM", "auto").strip().lower()

ZHIHU_ACCESS_SECRET = os.getenv("ZHIHU_ACCESS_SECRET", "").strip()
ZHIHU_BASE_URL = os.getenv("ZHIHU_BASE_URL", "https://developer.zhihu.com").strip()
ZHIHU_MODE = os.getenv("ENABLE_ZHIHU", "auto").strip().lower()

APP_SESSION_SECRET = os.getenv("APP_SESSION_SECRET", "kanshan-local-dev-secret-change-me").strip()
APP_ACCESS_TOKEN = os.getenv("APP_ACCESS_TOKEN", "").strip()
SESSION_COOKIE = "lk_session"
OAUTH_STATE_COOKIE = "lk_oauth_state"

ZHIHU_OAUTH_CLIENT_ID = os.getenv("ZHIHU_OAUTH_CLIENT_ID", "").strip()
ZHIHU_OAUTH_CLIENT_SECRET = os.getenv("ZHIHU_OAUTH_CLIENT_SECRET", "").strip()
ZHIHU_OAUTH_REDIRECT_URI = os.getenv(
    "ZHIHU_OAUTH_REDIRECT_URI", "http://127.0.0.1:8000/api/auth/zhihu/callback"
).strip()
ZHIHU_OAUTH_AUTHORIZE_URL = os.getenv(
    "ZHIHU_OAUTH_AUTHORIZE_URL", "https://www.zhihu.com/oauth/authorize"
).strip()
ZHIHU_OAUTH_TOKEN_URL = os.getenv(
    "ZHIHU_OAUTH_TOKEN_URL", "https://www.zhihu.com/oauth/token"
).strip()
ZHIHU_OAUTH_USERINFO_URL = os.getenv(
    "ZHIHU_OAUTH_USERINFO_URL", "https://api.zhihu.com/people/me"
).strip()
ZHIHU_OAUTH_SCOPE = os.getenv("ZHIHU_OAUTH_SCOPE", "").strip()
ZHIHU_OAUTH_MODE = os.getenv("ENABLE_ZHIHU_OAUTH", "auto").strip().lower()


def llm_enabled() -> bool:
    if LLM_MODE == "off":
        return False
    if LLM_MODE == "on":
        return True
    return bool(DEEPSEEK_API_KEY)


def llm_status() -> dict:
    return {
        "mode": LLM_MODE,
        "enabled": llm_enabled(),
        "base_url": DEEPSEEK_BASE_URL,
        "model": DEEPSEEK_MODEL,
        "has_key": bool(DEEPSEEK_API_KEY),
    }


def zhihu_enabled() -> bool:
    if ZHIHU_MODE == "off":
        return False
    if ZHIHU_MODE == "on":
        return True
    return bool(ZHIHU_ACCESS_SECRET)


def zhihu_status() -> dict:
    return {
        "mode": ZHIHU_MODE,
        "enabled": zhihu_enabled(),
        "base_url": ZHIHU_BASE_URL,
        "has_secret": bool(ZHIHU_ACCESS_SECRET),
    }

def zhihu_oauth_enabled() -> bool:
    if ZHIHU_OAUTH_MODE == "off":
        return False
    if ZHIHU_OAUTH_MODE == "on":
        return bool(ZHIHU_OAUTH_CLIENT_ID and ZHIHU_OAUTH_CLIENT_SECRET)
    return bool(ZHIHU_OAUTH_CLIENT_ID and ZHIHU_OAUTH_CLIENT_SECRET)


def zhihu_oauth_status() -> dict:
    return {
        "mode": ZHIHU_OAUTH_MODE,
        "enabled": zhihu_oauth_enabled(),
        "provider": "zhihu",
        "redirect_uri": ZHIHU_OAUTH_REDIRECT_URI,
        "authorize_url": ZHIHU_OAUTH_AUTHORIZE_URL,
        "token_url": ZHIHU_OAUTH_TOKEN_URL,
        "userinfo_url": ZHIHU_OAUTH_USERINFO_URL,
        "has_client_id": bool(ZHIHU_OAUTH_CLIENT_ID),
        "has_client_secret": bool(ZHIHU_OAUTH_CLIENT_SECRET),
    }