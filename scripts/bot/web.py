"""抓取投稿的产品页面（只读）。跳过内网地址，避免被投稿链接带去访问内部服务。"""
import ipaddress
import re
import socket
import ssl
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from typing import Callable, Optional

USER_AGENT = "Mozilla/5.0 (compatible; indie-list-bot/1.0; +https://github.com/DevEloLin/chinese-indie-vibe-coding)"
TIMEOUT_SECONDS = 15
MAX_BYTES = 400_000
ANTI_BOT_CODES = (401, 403, 429)  # 反爬不等于链接失效
DEFAULT_ATTEMPTS = 3
RETRY_DELAY_SECONDS = 3
BLOCKED_NOTES = ("内网或无效地址", "重定向到内网")  # 这类失败重试没有意义


@dataclass(frozen=True)
class FetchResult:
    ok: bool
    code: Optional[int]
    text: str
    note: str


def is_public_host(host: str) -> bool:
    """只放行全局可路由地址：私网、回环、链路本地、CGNAT、组播、保留地址一律拒绝。"""
    if not host:
        return False
    try:
        infos = socket.getaddrinfo(host, None)
    except socket.gaierror:
        return True  # 解析失败交给后续请求报错
    except (UnicodeError, ValueError):
        return False  # 畸形主机名
    addresses = [ipaddress.ip_address(info[4][0]) for info in infos]
    return all(ip.is_global and not ip.is_multicast for ip in addresses)


def html_to_text(html: str) -> str:
    html = re.sub(r"<(script|style)[^>]*>.*?</\1>", " ", html, flags=re.S | re.I)
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", html)).strip()


class _SafeRedirect(urllib.request.HTTPRedirectHandler):
    """每一跳重定向前都检查目标主机，避免被带去访问内网。"""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        host = urllib.parse.urlsplit(newurl).hostname or ""
        if not is_public_host(host):
            raise urllib.error.URLError("重定向到内网地址")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _fetch_once(url: str) -> FetchResult:
    try:
        host = urllib.parse.urlsplit(url).hostname or ""
        if not is_public_host(host):
            return FetchResult(False, None, "", "内网或无效地址，已跳过")
        opener = urllib.request.build_opener(
            _SafeRedirect, urllib.request.HTTPSHandler(context=ssl.create_default_context()))
        request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
        with opener.open(request, timeout=TIMEOUT_SECONDS) as response:
            body = response.read(MAX_BYTES).decode("utf-8", errors="replace")
            return FetchResult(True, response.status, html_to_text(body), "")
    except urllib.error.HTTPError as error:
        return FetchResult(error.code in ANTI_BOT_CODES, error.code, "", "HTTPError")
    except urllib.error.URLError as error:
        blocked = "内网" in str(error.reason)
        return FetchResult(False, None, "", "重定向到内网地址，已丢弃" if blocked else "URLError")
    except (TimeoutError, ssl.SSLError, OSError, ValueError, UnicodeError) as error:
        return FetchResult(False, None, "", f"{type(error).__name__}"[:60])


def fetch(url: str, attempts: int = DEFAULT_ATTEMPTS,
          sleep: Callable[[float], None] = time.sleep) -> FetchResult:
    """失败时重试，避免把偶发超时当成死链。"""
    result = _fetch_once(url)
    for _ in range(attempts - 1):
        if result.ok or result.note.startswith(BLOCKED_NOTES):
            break
        sleep(RETRY_DELAY_SECONDS)
        result = _fetch_once(url)
    return result
