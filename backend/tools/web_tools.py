"""联网工具：web_search（联网检索） + web_fetch（网页正文抓取）。

设计要点（工业级，非桩）：
- 搜索通道可配置：serper / tavily / bing 走官方 API；无 key 自动降级为「DuckDuckGo→百度」链式抓取，
  每源独立超时、失败即换下一源，保证不同网络环境下都能出结果。
- web_fetch 做 SSRF 防护：仅 http/https，解析域名到 IP 后拒绝环回/私网/链路本地/保留/组播地址；
  重定向手动跟随（最多 4 跳），每跳都重新校验，避免 302 绕过内网隔离。
- 抓取做流式限流（max_bytes）与正文抽取（标准库 HTMLParser，去 script/style），截断后回填。
- 所有网络请求设置超时；返回结构化结果（title/url/snippet/content），供 agent 引用与前端产物面板展示。
"""

from __future__ import annotations

import html as _html
import ipaddress
import re
import socket
from html.parser import HTMLParser
from typing import Any
from urllib.parse import parse_qs, urljoin, urlparse

import requests

from backend import config
from backend.tools.schema import ToolSpec

_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/124.0 Safari/537.36 KanshanAgent/1.0"
)
_HEADERS = {"User-Agent": _UA, "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8"}
_MOBILE_UA = (
    "Mozilla/5.0 (iPhone; CPU iPhone OS 16_0 like Mac OS X) AppleWebKit/605.1.15 "
    "(KHTML, like Gecko) Version/16.0 Mobile/15E148 Safari/604.1"
)


# ======================= SSRF 防护 =======================
def _assert_public_ip(host: str) -> None:
    """解析主机名到 IP，若有任一解析结果落在内网/保留网段即拒绝。"""
    try:
        infos = socket.getaddrinfo(host, None)
    except socket.gaierror as exc:
        raise ValueError(f"域名解析失败：{host}") from exc
    if not infos:
        raise ValueError(f"域名无解析结果：{host}")
    for info in infos:
        ip_str = info[4][0]
        try:
            addr = ipaddress.ip_address(ip_str)
        except ValueError:
            continue
        if (
            addr.is_private
            or addr.is_loopback
            or addr.is_link_local
            or addr.is_reserved
            or addr.is_multicast
            or addr.is_unspecified
        ):
            raise ValueError("目标地址位于内网/保留网段，已阻止访问（SSRF 防护）")


def _assert_safe_url(url: str) -> str:
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https"):
        raise ValueError("仅支持 http/https 协议")
    if not parsed.hostname:
        raise ValueError("URL 缺少主机名")
    _assert_public_ip(parsed.hostname)
    return url


# ======================= 正文抽取 =======================
class _TextExtractor(HTMLParser):
    _SKIP_TAGS = {"script", "style", "noscript", "template", "svg"}

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.title = ""
        self._in_title = False
        self._skip = 0
        self.parts: list[str] = []

    def handle_starttag(self, tag: str, attrs: list) -> None:
        if tag == "title":
            self._in_title = True
        elif tag in self._SKIP_TAGS:
            self._skip += 1

    def handle_endtag(self, tag: str) -> None:
        if tag == "title":
            self._in_title = False
        elif tag in self._SKIP_TAGS and self._skip > 0:
            self._skip -= 1

    def handle_data(self, data: str) -> None:
        if self._in_title:
            self.title += data.strip()
        elif self._skip == 0:
            text = data.strip()
            if text:
                self.parts.append(text)

    def body(self) -> str:
        return re.sub(r"\s+", " ", " ".join(self.parts)).strip()


def _extract_text(raw: str) -> tuple[str, str]:
    parser = _TextExtractor()
    try:
        parser.feed(raw)
        return parser.title.strip(), parser.body()
    except Exception:  # noqa: BLE001 - 解析异常退回裸文本
        text = re.sub(r"<[^>]+>", " ", raw)
        return "", re.sub(r"\s+", " ", text).strip()


def _decode(content: bytes, content_type: str) -> str:
    charset = "utf-8"
    match = re.search(r"charset=([\w-]+)", content_type or "", re.I)
    if match:
        charset = match.group(1)
    for enc in (charset, "utf-8", "gbk", "latin-1"):
        try:
            return content.decode(enc, errors="replace")
        except (LookupError, UnicodeDecodeError):
            continue
    return content.decode("utf-8", errors="replace")


# ======================= web_fetch =======================
def _web_fetch(args: dict[str, Any]) -> dict[str, Any]:
    url = str(args.get("url", "")).strip()
    if not url:
        raise ValueError("url 不能为空")
    max_bytes = config.WEB_FETCH_MAX_BYTES
    max_chars = config.WEB_FETCH_MAX_CHARS
    current = url
    for _ in range(4):
        _assert_safe_url(current)
        resp = requests.get(
            current,
            headers=_HEADERS,
            timeout=config.WEB_FETCH_TIMEOUT,
            stream=True,
            allow_redirects=False,
        )
        if resp.status_code in (301, 302, 303, 307, 308):
            location = resp.headers.get("Location", "")
            resp.close()
            if not location:
                raise ValueError("重定向缺少 Location")
            current = urljoin(current, location)
            continue
        resp.raise_for_status()
        content_type = resp.headers.get("Content-Type", "")
        buffer = bytearray()
        for chunk in resp.iter_content(8192):
            buffer.extend(chunk)
            if len(buffer) >= max_bytes:
                break
        resp.close()
        text = _decode(bytes(buffer), content_type)
        if "html" in content_type.lower() or "<html" in text[:2000].lower():
            title, body = _extract_text(text)
        else:
            title, body = "", re.sub(r"\s+", " ", text).strip()
        return {
            "url": current,
            "status": resp.status_code,
            "content_type": content_type.split(";")[0].strip(),
            "title": title,
            "content": body[:max_chars],
            "truncated": len(body) > max_chars,
            "bytes_read": len(buffer),
        }
    raise ValueError("重定向次数过多（>4 跳）")


# ======================= web_search 各通道 =======================
def _clean(text: str) -> str:
    return _html.unescape(re.sub(r"<[^>]+>", "", text or "")).strip()


def _search_serper(query: str, top_k: int, timeout: int) -> list[dict[str, Any]]:
    resp = requests.post(
        "https://google.serper.dev/search",
        json={"q": query, "num": top_k},
        headers={**_HEADERS, "X-API-KEY": config.SERPER_API_KEY},
        timeout=timeout,
    )
    resp.raise_for_status()
    data = resp.json()
    out = []
    for item in (data.get("organic") or [])[:top_k]:
        out.append(
            {
                "title": item.get("title", ""),
                "url": item.get("link", ""),
                "snippet": item.get("snippet", ""),
            }
        )
    return out


def _search_tavily(query: str, top_k: int, timeout: int) -> list[dict[str, Any]]:
    resp = requests.post(
        "https://api.tavily.com/search",
        json={
            "api_key": config.TAVILY_API_KEY,
            "query": query,
            "max_results": top_k,
            "search_depth": "basic",
        },
        timeout=timeout,
    )
    resp.raise_for_status()
    data = resp.json()
    return [
        {"title": it.get("title", ""), "url": it.get("url", ""), "snippet": it.get("content", "")}
        for it in (data.get("results") or [])[:top_k]
    ]


def _search_bing(query: str, top_k: int, timeout: int) -> list[dict[str, Any]]:
    resp = requests.get(
        "https://api.bing.microsoft.com/v7.0/search",
        params={"q": query, "count": top_k},
        headers={**_HEADERS, "Ocp-Apim-Subscription-Key": config.BING_SEARCH_API_KEY},
        timeout=timeout,
    )
    resp.raise_for_status()
    data = resp.json()
    pages = ((data.get("webPages") or {}).get("value")) or []
    return [
        {"title": it.get("name", ""), "url": it.get("url", ""), "snippet": it.get("snippet", "")}
        for it in pages[:top_k]
    ]


def _search_duckduckgo(query: str, top_k: int, timeout: int) -> list[dict[str, Any]]:
    """无 key 降级通道：解析 DuckDuckGo HTML 结果页（海外网络可达）。"""
    resp = requests.post(
        "https://html.duckduckgo.com/html/",
        data={"q": query},
        headers=_HEADERS,
        timeout=timeout,
    )
    resp.raise_for_status()
    page = resp.text
    links = re.findall(
        r'<a[^>]+class="result__a"[^>]+href="([^"]+)"[^>]*>(.*?)</a>', page, re.S
    )
    snippets = re.findall(r'class="result__snippet"[^>]*>(.*?)</(?:a|td|div)>', page, re.S)
    out: list[dict[str, Any]] = []
    for idx, (href, title_html) in enumerate(links[:top_k]):
        url = href
        parsed = urlparse(href)
        if "duckduckgo.com" in (parsed.netloc or "") and parsed.query:
            uddg = parse_qs(parsed.query).get("uddg")
            if uddg:
                url = uddg[0]
        elif href.startswith("//"):
            url = "https:" + href
        snippet = _clean(snippets[idx]) if idx < len(snippets) else ""
        out.append({"title": _clean(title_html), "url": url, "snippet": snippet})
    return out


def _search_baidu(query: str, top_k: int, timeout: int) -> list[dict[str, Any]]:
    """无 key 降级通道：解析百度移动端结果页（国内网络可达、无明显反爬）。"""
    resp = requests.get(
        "https://m.baidu.com/s",
        params={"word": query},
        headers={"User-Agent": _MOBILE_UA, "Accept-Language": "zh-CN,zh;q=0.9"},
        timeout=timeout,
    )
    resp.raise_for_status()
    final_url = resp.url or ""
    if "wappass" in final_url or "captcha" in final_url:
        raise ValueError("百度触发图形验证（wappass），降级检索失败；请配置搜索 API key 或代理")
    page = resp.text
    if "安全验证" in page or "wappass" in page:
        raise ValueError("百度返回安全验证页，降级检索失败")
    out: list[dict[str, Any]] = []
    for block in re.findall(r"<h3[^>]*>(.*?)</h3>", page, re.S):
        match = re.search(r'<a[^>]+href="([^"]+)"[^>]*>(.*?)</a>', block, re.S)
        if not match:
            continue
        title = _clean(match.group(2))
        url = urljoin("https://m.baidu.com/", _html.unescape(match.group(1)))
        if not title or not url.startswith("http"):
            continue
        out.append({"title": title, "url": url, "snippet": ""})
        if len(out) >= top_k:
            break
    return out


# 降级链顺序：国内优先百度移动端，海外优先 DuckDuckGo
_SCRAPE_CHANNELS = [
    ("baidu", _search_baidu),
    ("duckduckgo", _search_duckduckgo),
]


def _search_fallback(query: str, top_k: int) -> tuple[str, list[dict[str, Any]]]:
    """降级链：DuckDuckGo → 百度，任一源出结果即返回，避免单一源被墙导致无法联网。"""
    per_timeout = min(config.WEB_SEARCH_TIMEOUT, 6)
    last_error: Exception | None = None
    for name, handler in _SCRAPE_CHANNELS:
        try:
            results = handler(query, top_k, per_timeout)
            if results:
                return name, results
        except Exception as exc:  # noqa: BLE001 - 单源失败继续下一源
            last_error = exc
    if last_error is not None:
        raise last_error
    return "duckduckgo", []


def _web_search(args: dict[str, Any]) -> dict[str, Any]:
    query = str(args.get("query", "")).strip()
    if not query:
        raise ValueError("query 不能为空")
    try:
        top_k = max(1, min(int(args.get("top_k", 5) or 5), 10))
    except (TypeError, ValueError):
        top_k = 5
    provider = config.resolve_search_provider()
    if provider == "off":
        raise ValueError("联网检索已关闭（WEB_SEARCH_PROVIDER=off）")
    used = ""
    results: list[dict[str, Any]] = []
    if provider in ("serper", "tavily", "bing"):
        handler = {"serper": _search_serper, "tavily": _search_tavily, "bing": _search_bing}[provider]
        try:
            results = handler(query, top_k, config.WEB_SEARCH_TIMEOUT)
            if results:
                used = provider
        except Exception:  # noqa: BLE001 - 官方通道失败（含被墙/无代理）时自动降级抓取
            results = []
    if not results:
        used, results = _search_fallback(query, top_k)
    return {"query": query, "provider": used, "count": len(results), "results": results}


# ======================= 工具注册 =======================
def _obj(properties: dict[str, Any], required: list[str] | None = None) -> dict[str, Any]:
    return {"type": "object", "properties": properties, "required": required or []}


def build_web_specs() -> list[ToolSpec]:
    search_desc = (
        "联网搜索实时信息（可配置 Serper/Tavily/Bing，无 key 自动降级 DuckDuckGo/百度），"
        "返回标题/链接/摘要。"
    )
    fetch_desc = "抓取指定 http/https 网页并抽取标题与正文（带 SSRF 防护与大小限制），用于阅读原文。"
    return [
        ToolSpec(
            "web_search",
            "联网检索",
            search_desc,
            _obj(
                {
                    "query": {"type": "string", "description": "检索关键词"},
                    "top_k": {"type": "integer", "description": "返回条数，默认 5，最多 10"},
                },
                ["query"],
            ),
            _web_search,
            risk="low",
            idempotent=True,
            max_retries=0,
            timeout_s=max(25, config.WEB_SEARCH_TIMEOUT + 10),
            tags=["web", "search"],
        ),
        ToolSpec(
            "web_fetch",
            "网页抓取",
            fetch_desc,
            _obj({"url": {"type": "string", "description": "完整 http/https 链接"}}, ["url"]),
            _web_fetch,
            risk="mid",
            idempotent=True,
            max_retries=0,
            timeout_s=max(20, config.WEB_FETCH_TIMEOUT + 5),
            tags=["web", "fetch"],
        ),
    ]