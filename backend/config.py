"""运行配置：从 .env 读取模型提供者（DeepSeek / CodeArts-inferhub）与知乎开放平台配置。"""

from __future__ import annotations

import os
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent
load_dotenv(ROOT / ".env")
# RAG 配置单独放 .env.rag，与主 .env 隔离，避免误改；override=True 允许其覆盖同名项
load_dotenv(ROOT / ".env.rag", override=True)


def _env_int(name: str, default: int) -> int:
    try:
        return int(os.getenv(name, str(default)).strip() or default)
    except ValueError:
        return default


def _env_float(name: str, default: float) -> float:
    try:
        return float(os.getenv(name, str(default)).strip() or default)
    except ValueError:
        return default

# ===== DeepSeek（OpenAI 兼容，作为默认/兜底通道）=====
DEEPSEEK_API_KEY = os.getenv("DEEPSEEK_API_KEY", "").strip()
DEEPSEEK_BASE_URL = os.getenv("DEEPSEEK_BASE_URL", "https://api.deepseek.com").strip()
DEEPSEEK_MODEL = os.getenv("DEEPSEEK_MODEL", "deepseek-chat").strip()
LLM_MODE = os.getenv("ENABLE_LLM", "auto").strip().lower()

# ===== 模型提供者切换：deepseek | inferhub | auto =====
# auto：配置了可用的 inferhub 凭证则走 CodeArts 额度，否则回退 DeepSeek
LLM_PROVIDER = os.getenv("LLM_PROVIDER", "auto").strip().lower()

# ===== CodeArts / inferhub（OpenAI 兼容）模型网关 =====
# INFERHUB_BASE_URL 由 CodeArts 环境注入（可能是逗号分隔的多个镜像地址，取第一个）
INFERHUB_BASE_URL = os.getenv("INFERHUB_BASE_URL", "").strip()
INFERHUB_MODEL = os.getenv("INFERHUB_MODEL", "speed").strip()
INFERHUB_CHAT_PATH = os.getenv("INFERHUB_CHAT_PATH", "chat/completions").strip()
# 方式一：Bearer API Key
INFERHUB_API_KEY = os.getenv("INFERHUB_API_KEY", "").strip()
# 方式二：华为云 AK/SK 签名（需显式开启，避免误用环境内注入的内部凭证）
INFERHUB_USE_SIGNATURE = os.getenv("INFERHUB_USE_SIGNATURE", "").strip().lower() in (
    "1",
    "true",
    "on",
    "yes",
)
INFERHUB_ACCESS_KEY = os.getenv("INFERHUB_ACCESS_KEY", "").strip()
INFERHUB_SECRET_KEY = os.getenv("INFERHUB_SECRET_KEY", "").strip()
INFERHUB_TIMEOUT = os.getenv("INFERHUB_TIMEOUT", "60").strip() or "60"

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

# ===== 沙箱执行（容器级优先，进程级自动降级）=====
# SANDBOX_ENGINE: auto=有可用 Docker daemon 用容器级、否则降级进程级；docker=强制容器级（不可用即报错）；process=强制进程级
SANDBOX_ENGINE = os.getenv("SANDBOX_ENGINE", "auto").strip().lower()
SANDBOX_IMAGE = os.getenv("SANDBOX_IMAGE", "python:3.11-slim").strip()
# 容器默认断网；确需联网（如装依赖）才设 SANDBOX_NETWORK=bridge
SANDBOX_NETWORK = os.getenv("SANDBOX_NETWORK", "none").strip() or "none"
SANDBOX_MEMORY = os.getenv("SANDBOX_MEMORY", "256m").strip() or "256m"
SANDBOX_CPUS = _env_float("SANDBOX_CPUS", 1.0)
SANDBOX_PIDS_LIMIT = _env_int("SANDBOX_PIDS_LIMIT", 128)
SANDBOX_TIMEOUT = _env_int("SANDBOX_TIMEOUT", 30)
SANDBOX_OUTPUT_LIMIT = _env_int("SANDBOX_OUTPUT_LIMIT", 65536)
# 容器内以非 root 运行（nobody）；置空则沿用镜像默认用户
SANDBOX_RUN_AS = os.getenv("SANDBOX_RUN_AS", "65534:65534").strip()
# 唯一可写目录（相对工作目录），fs_write 与容器内写入都限制在此
SANDBOX_WRITABLE_SUBDIR = os.getenv("SANDBOX_WRITABLE_SUBDIR", "output").strip() or "output"

# ===== Token 经济性（上下文裁剪 / 输出上限 / 结果缓存）=====
TOKEN_BUDGET_ENABLED = os.getenv("TOKEN_BUDGET_ENABLED", "1").strip().lower() in ("1", "true", "on", "yes")
# 送入 analyze/review 的证据精选条数与每条摘要字符上限（均衡档）
TOKEN_EVIDENCE_TOP_K = _env_int("TOKEN_EVIDENCE_TOP_K", 8)
TOKEN_EXCERPT_CHARS = _env_int("TOKEN_EXCERPT_CHARS", 140)
# 历史对话保留最近轮数（更早的走 memory_store 摘要）
TOKEN_HISTORY_TURNS = _env_int("TOKEN_HISTORY_TURNS", 6)
# 单条工具结果写回上下文的字符上限（防止多步 think 上下文滚雪球）
TOKEN_TOOL_RESULT_CHARS = _env_int("TOKEN_TOOL_RESULT_CHARS", 1500)
# 结果缓存 TTL（秒），用于意图/查询改写/检索等 temperature=0 的重复请求
TOKEN_CACHE_TTL = _env_int("TOKEN_CACHE_TTL", 600)
# 结构化输出：稳健解析失败时的纠正重试次数（0-2，仅在无法解析时触发）
TOKEN_STRUCTURED_RETRIES = _env_int("TOKEN_STRUCTURED_RETRIES", 1)
# 是否开启模型 JSON 输出的宽松修复（剥代码块/夹带文字/尾逗号/中文引号等）
LLM_JSON_REPAIR = os.getenv("LLM_JSON_REPAIR", "1").strip().lower() in ("1", "true", "on", "yes")

# ===== 上下文压缩（局部 + 全局双层）=====
CONTEXT_COMPRESS_ENABLED = os.getenv("CONTEXT_COMPRESS_ENABLED", "1").strip().lower() in ("1", "true", "on", "yes")
# 模型上下文窗口（按实际模型设）与触发压缩的输入预算比例
LLM_MAX_CONTEXT = _env_int("LLM_MAX_CONTEXT", 131072)
CONTEXT_TRIGGER_RATIO = _env_float("CONTEXT_TRIGGER_RATIO", 0.6)
# 局部压缩：保留最近若干轮原文，更早的按类型提炼进结构化摘要
CONTEXT_KEEP_RECENT_TURNS = _env_int("CONTEXT_KEEP_RECENT_TURNS", 6)
CONTEXT_SUMMARY_MAX_TOKENS = _env_int("CONTEXT_SUMMARY_MAX_TOKENS", 400)
# 长工具结果压缩后的字符上限与关键行保留
CONTEXT_TOOL_SUMMARY_CHARS = _env_int("CONTEXT_TOOL_SUMMARY_CHARS", 600)
# 是否用模型生成结构化摘要（默认关：纯规则零成本；开启则走结构化 JSON 输出）
CONTEXT_LLM_SUMMARY = os.getenv("CONTEXT_LLM_SUMMARY", "0").strip().lower() in ("1", "true", "on", "yes")
# 全局压缩：长期记忆保留上限；优先淘汰纯闲聊、保留含话题/立场/报告的关键轮次
GLOBAL_MAX_TURNS = _env_int("GLOBAL_MAX_TURNS", 40)

# ===== 短期记忆：TTL 持久会话缓冲（滚动摘要 + 最近轮原文）=====
SESSION_BUFFER_TTL = _env_int("SESSION_BUFFER_TTL", 21600)        # 过期秒数，默认 6 小时
SESSION_BUFFER_MAX = _env_int("SESSION_BUFFER_MAX", 1000)         # 会话缓冲数量上限
SESSION_BUFFER_KEEP_TURNS = _env_int("SESSION_BUFFER_KEEP_TURNS", 6)   # 保留最近轮原文
SESSION_BUFFER_MAX_TURNS = _env_int("SESSION_BUFFER_MAX_TURNS", 12)    # 超过则压缩旧轮进摘要

# ===== 执行检查点（持久化 state 快照，支持重启续跑/回放）=====
CHECKPOINT_TTL = _env_int("CHECKPOINT_TTL", 86400)      # 过期秒数，默认 1 天
CHECKPOINT_MAX = _env_int("CHECKPOINT_MAX", 500)        # 检查点数量上限
# 存储后端：file=本地 JSON；redis=共享存储（多实例）；auto=有 Redis 用 Redis 否则 file
CHECKPOINT_BACKEND = os.getenv("CHECKPOINT_BACKEND", "file").strip().lower()
CHECKPOINT_REDIS_URL = os.getenv("CHECKPOINT_REDIS_URL", "").strip()
CHECKPOINT_REDIS_PREFIX = os.getenv("CHECKPOINT_REDIS_PREFIX", "kas:ckpt:").strip() or "kas:ckpt:"

# ===== 配置化拦截策略（Hook 规则引擎）=====
POLICY_ENABLED = os.getenv("POLICY_ENABLED", "1").strip().lower() in ("1", "true", "on", "yes")
POLICY_RULES_PATH = os.getenv("POLICY_RULES_PATH", "backend/data/policy_rules.json").strip()

# ===== 联网检索 / 网页抓取（web_search / web_fetch）=====
# 搜索通道：auto=有官方 key 走官方 API，否则自动降级 DuckDuckGo 抓取；
# serper/tavily/bing 强制走对应官方 API（无 key 时降级）；duckduckgo 强制抓取；off=禁用
WEB_SEARCH_PROVIDER = os.getenv("WEB_SEARCH_PROVIDER", "auto").strip().lower()
SERPER_API_KEY = os.getenv("SERPER_API_KEY", "").strip()
TAVILY_API_KEY = os.getenv("TAVILY_API_KEY", "").strip()
BING_SEARCH_API_KEY = os.getenv("BING_SEARCH_API_KEY", "").strip()
WEB_SEARCH_TIMEOUT = _env_int("WEB_SEARCH_TIMEOUT", 12)
WEB_FETCH_TIMEOUT = _env_int("WEB_FETCH_TIMEOUT", 15)
WEB_FETCH_MAX_BYTES = _env_int("WEB_FETCH_MAX_BYTES", 1000000)   # 单页最多读取 1MB
WEB_FETCH_MAX_CHARS = _env_int("WEB_FETCH_MAX_CHARS", 6000)      # 抽取正文后回填字符上限

_SEARCH_KEYS = {
    "serper": SERPER_API_KEY,
    "tavily": TAVILY_API_KEY,
    "bing": BING_SEARCH_API_KEY,
}


def resolve_search_provider() -> str:
    """解析实际使用的搜索通道：serper/tavily/bing/duckduckgo/off。"""
    if WEB_SEARCH_PROVIDER == "off":
        return "off"
    if WEB_SEARCH_PROVIDER in _SEARCH_KEYS:
        return WEB_SEARCH_PROVIDER if _SEARCH_KEYS[WEB_SEARCH_PROVIDER] else "duckduckgo"
    if WEB_SEARCH_PROVIDER == "duckduckgo":
        return "duckduckgo"
    # auto：优先有 key 的官方通道，否则降级抓取
    for provider in ("serper", "tavily", "bing"):
        if _SEARCH_KEYS[provider]:
            return provider
    return "duckduckgo"


def web_status() -> dict:
    provider = resolve_search_provider()
    return {
        "provider": provider,
        "enabled": provider != "off",
        "has_key": bool(_SEARCH_KEYS.get(provider)),
    }


def _first_url(raw: str) -> str:
    """CodeArts 注入的 INFERHUB_BASE_URL 可能是逗号分隔的多个镜像，取第一个。"""
    return raw.split(",")[0].strip() if raw else ""


def inferhub_base_url() -> str:
    return _first_url(INFERHUB_BASE_URL)


def inferhub_auth_mode() -> str:
    """返回 inferhub 鉴权方式：bearer / signature / 空（未配置）。"""
    if INFERHUB_API_KEY:
        return "bearer"
    if INFERHUB_USE_SIGNATURE and INFERHUB_ACCESS_KEY and INFERHUB_SECRET_KEY:
        return "signature"
    return ""


def inferhub_configured() -> bool:
    return bool(inferhub_base_url()) and bool(inferhub_auth_mode())


def deepseek_configured() -> bool:
    return bool(DEEPSEEK_API_KEY)


def resolve_provider() -> str:
    """解析当前实际使用的模型提供者：deepseek / inferhub / none。"""
    if LLM_PROVIDER == "deepseek":
        return "deepseek"
    if LLM_PROVIDER == "inferhub":
        return "inferhub"
    # auto：优先 inferhub（有可用凭证时），否则 DeepSeek
    if inferhub_configured():
        return "inferhub"
    if deepseek_configured():
        return "deepseek"
    return "none"


def llm_enabled() -> bool:
    if LLM_MODE == "off":
        return False
    if LLM_MODE == "on":
        return True
    return resolve_provider() != "none"


def llm_status() -> dict:
    provider = resolve_provider()
    if provider == "inferhub":
        base_url = inferhub_base_url()
        model = INFERHUB_MODEL
        has_key = bool(INFERHUB_API_KEY) or bool(
            INFERHUB_USE_SIGNATURE and INFERHUB_ACCESS_KEY
        )
    else:
        base_url = DEEPSEEK_BASE_URL
        model = DEEPSEEK_MODEL
        has_key = bool(DEEPSEEK_API_KEY)
    return {
        "mode": LLM_MODE,
        "provider": provider,
        "enabled": llm_enabled(),
        "base_url": base_url,
        "model": model,
        "has_key": has_key,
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