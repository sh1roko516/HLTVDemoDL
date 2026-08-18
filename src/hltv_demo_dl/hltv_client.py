"""HLTV 网络客户端：负责所有 HTTP 请求。

Cloudflare 绕过策略（重点）：
- 默认使用 curl_cffi 后端并模拟真实 Chrome 的 TLS 指纹 / HTTP2 /
  请求头顺序（impersonate="chrome"），这是绕开 Cloudflare 机器人
  检测最有效的手段；
- 保留 httpx 作为标准后端，可在设置中切换（auto / curl_cffi / httpx）；
- 支持代理（http/https/socks5），页面请求带重试，demo 下载返回
  流式响应（支持 Range 断点续传），并携带来源页 Referer。

两个后端都复用同一个 Session，cookie 自动保持（部分下载接口依赖
访问比赛页后种下的 cookie）。
"""

from __future__ import annotations

import time
from typing import Callable, Iterator

from .config import AppConfig
from .models import Champion, DemoLink, Event, Match, MatchDetail
from .parser import (
    parse_event_champion,
    parse_event_page,
    parse_match_page,
    parse_results_page,
    parse_team_players,
)


class HLTVError(Exception):
    """HLTV 请求/解析失败的统一异常，携带对用户友好的中文提示。"""


# ---------------------------------------------------------------------------
# 后端抽象
# ---------------------------------------------------------------------------
class PageResponse:
    """统一页面响应（避免后端类型泄漏到上层）。"""

    def __init__(self, status_code: int, text: str) -> None:
        self.status_code = status_code
        self.text = text


class StreamResponse:
    """统一的流式响应封装：屏蔽 curl_cffi / httpx 的差异。"""

    def __init__(
        self,
        status_code: int,
        headers: dict,
        iter_fn: Callable[[int], Iterator[bytes]],
        close_fn: Callable[[], None],
        final_url: str = "",
    ) -> None:
        self.status_code = status_code
        self.headers = headers
        self._iter_fn = iter_fn
        self._close_fn = close_fn
        self.final_url = final_url  # 重定向后的最终地址（可用于识别文件扩展名）

    def get_header(self, name: str, default: str | None = None) -> str | None:
        """大小写不敏感地读取响应头。"""
        target = name.lower()
        for key, value in self.headers.items():
            if key.lower() == target:
                return value
        return default

    def iter_bytes(self, chunk_size: int) -> Iterator[bytes]:
        yield from self._iter_fn(chunk_size)

    def close(self) -> None:
        self._close_fn()


class _BaseBackend:
    """后端基类：提供页面请求与流式下载两个能力。"""

    name = "base"

    def get_page(self, url: str, headers: dict, timeout: float) -> PageResponse:
        raise NotImplementedError

    def open_stream(
        self, url: str, headers: dict, timeout: float
    ) -> StreamResponse:
        raise NotImplementedError

    def get_bytes(self, url: str, headers: dict, timeout: float) -> bytes:
        """下载原始字节（如队伍徽标图片）；非 2xx 抛异常。"""
        raise NotImplementedError

    def close(self) -> None:
        pass


class CurlCffiBackend(_BaseBackend):
    """curl_cffi 后端：模拟 Chrome 浏览器指纹，绕过 Cloudflare 检测。"""

    name = "curl_cffi"

    def __init__(self, config: AppConfig) -> None:
        from curl_cffi import requests as cr  # 延迟导入，避免影响其他后端

        self._cr = cr
        proxies = (
            {"http": config.proxy, "https": config.proxy} if config.proxy else None
        )
        common = dict(
            impersonate="chrome",  # 模拟 Chrome 的 TLS/HTTP2/头顺序
            timeout=config.timeout,
            proxies=proxies,
        )
        self._session = cr.Session(**common)
        # 独立的“干净”下载会话：页面请求被 Cloudflare 挑战时会在会话里
        # 种下 cf_chl_*/__cf_bm 等 cookie，若带到 demo 下载会触发 403；
        # demo 路径本身不受挑战，用干净会话即可。
        self._download_session = cr.Session(**common)

    def get_page(self, url: str, headers: dict, timeout: float) -> PageResponse:
        resp = self._session.get(url, headers=headers, timeout=timeout)
        return PageResponse(status_code=resp.status_code, text=resp.text)

    def open_stream(
        self, url: str, headers: dict, timeout: float
    ) -> StreamResponse:
        resp = self._download_session.get(
            url, headers=headers, timeout=timeout, stream=True
        )
        return StreamResponse(
            status_code=resp.status_code,
            headers=dict(resp.headers),
            iter_fn=lambda size: self._iter_content(resp, size),
            close_fn=resp.close,
            final_url=str(resp.url),
        )

    @staticmethod
    def _iter_content(resp, size: int):
        """迭代响应内容；屏蔽 curl_cffi “chunk_size 被忽略”的警告。"""
        import warnings

        with warnings.catch_warnings():
            warnings.filterwarnings("ignore", message="chunk_size is ignored")
            yield from resp.iter_content(chunk_size=size)

    def get_bytes(self, url: str, headers: dict, timeout: float) -> bytes:
        resp = self._session.get(url, headers=headers, timeout=timeout)
        resp.raise_for_status()
        return resp.content

    def close(self) -> None:
        try:
            self._session.close()
        except Exception:
            pass
        try:
            self._download_session.close()
        except Exception:
            pass


class HttpxBackend(_BaseBackend):
    """httpx 后端：标准 HTTP 客户端（备选）。"""

    name = "httpx"

    def __init__(self, config: AppConfig) -> None:
        import httpx  # 延迟导入

        self._httpx = httpx
        common = dict(
            headers={
                "User-Agent": config.user_agent,
                "Accept": (
                    "text/html,application/xhtml+xml,application/xml;q=0.9,"
                    "*/*;q=0.8"
                ),
                "Accept-Language": "en-US,en;q=0.9",
            },
            follow_redirects=True,
            timeout=httpx.Timeout(config.timeout, read=config.timeout * 2),
            proxy=config.proxy or None,
            trust_env=False,  # 只使用界面里显式配置的代理
        )
        self._client = httpx.Client(**common)
        # 独立的干净下载会话（原因见 CurlCffiBackend 注释）
        self._download_client = httpx.Client(**common)

    def get_page(self, url: str, headers: dict, timeout: float) -> PageResponse:
        resp = self._client.get(url, headers=headers)
        return PageResponse(status_code=resp.status_code, text=resp.text)

    def open_stream(
        self, url: str, headers: dict, timeout: float
    ) -> StreamResponse:
        req = self._download_client.build_request("GET", url, headers=headers)
        resp = self._download_client.send(req, stream=True)
        return StreamResponse(
            status_code=resp.status_code,
            headers=dict(resp.headers),
            iter_fn=lambda size: resp.iter_bytes(size),
            close_fn=resp.close,
            final_url=str(resp.url),
        )

    def get_bytes(self, url: str, headers: dict, timeout: float) -> bytes:
        resp = self._client.get(url, headers=headers)
        resp.raise_for_status()
        return resp.content

    def close(self) -> None:
        try:
            self._client.close()
        except Exception:
            pass
        try:
            self._download_client.close()
        except Exception:
            pass


def _pick_backend(name: str) -> type[_BaseBackend]:
    """按配置选择后端类；auto 时优先 curl_cffi（装不上则回退 httpx）。"""
    if name == "httpx":
        return HttpxBackend
    if name == "curl_cffi":
        try:
            import curl_cffi  # noqa: F401

            return CurlCffiBackend
        except ImportError:
            # 未安装 curl_cffi 时静默回退，保证程序可用
            return HttpxBackend
    # auto
    try:
        import curl_cffi  # noqa: F401

        return CurlCffiBackend
    except ImportError:
        return HttpxBackend


# ---------------------------------------------------------------------------
# 客户端
# ---------------------------------------------------------------------------
class HLTVClient:
    """HLTV 客户端。"""

    BASE_URL = "https://www.hltv.org"
    MAX_RETRIES = 3          # 页面请求最大重试次数
    MAX_RESULTS_PAGES = 20   # 结果页最大翻页数（防止意外死循环）
    RETRYABLE_STATUS = {429, 500, 502, 503, 504}

    def __init__(self, config: AppConfig) -> None:
        self._config = config
        self._backend: _BaseBackend = _pick_backend(config.http_backend)(config)

    @property
    def backend_label(self) -> str:
        """当前生效的网络引擎名（供界面展示）。"""
        return self._backend.name

    def _browser_headers(self) -> dict:
        """接近真实浏览器的请求头（curl_cffi 会在此基础上模拟指纹）。"""
        return {
            "User-Agent": self._config.user_agent,
            "Accept": (
                "text/html,application/xhtml+xml,application/xml;q=0.9,"
                "image/avif,image/webp,*/*;q=0.8"
            ),
            "Accept-Language": "en-US,en;q=0.9",
            "Cache-Control": "no-cache",
            "Sec-Fetch-Dest": "document",
            "Sec-Fetch-Mode": "navigate",
            "Sec-Fetch-Site": "none",
            "Sec-Fetch-User": "?1",
            "Upgrade-Insecure-Requests": "1",
        }

    def rebuild(self) -> None:
        """配置（代理/UA/网络引擎等）变化后重建后端。"""
        old = self._backend
        self._backend = _pick_backend(self._config.http_backend)(self._config)
        old.close()

    def close(self) -> None:
        """关闭底层连接池。"""
        self._backend.close()

    # ------------------------------------------------------------------
    # 底层请求（带重试）
    # ------------------------------------------------------------------
    def _request_html(self, url: str) -> str:
        """GET 一个 HTML 页面并返回文本；带重试与错误包装。

        遇到 403（Cloudflare 拦截）时，若开启了浏览器兜底且安装了
        Playwright，则改用真实浏览器抓取并回填 cookie。
        """
        # 兜底：相对路径补全为绝对 URL（curl_cffi/httpx 均无 base_url）
        if not url.startswith(("http://", "https://")):
            url = f"{self.BASE_URL}/{url.lstrip('/')}"
        headers = self._browser_headers()
        last_exc: Exception | None = None
        for attempt in range(self.MAX_RETRIES):
            try:
                resp = self._backend.get_page(url, headers, self._config.timeout)
                if resp.status_code in self.RETRYABLE_STATUS:
                    time.sleep(2**attempt)
                    continue
                if resp.status_code == 403 and self._config.browser_fallback:
                    # 尝试用真实浏览器绕过 Cloudflare 挑战
                    return self._fetch_via_browser(url)
                if resp.status_code >= 400:
                    raise HLTVError(self._friendly_status(resp.status_code, url))
                return resp.text
            except HLTVError:
                raise
            except Exception as exc:
                last_exc = exc
                time.sleep(2**attempt)
        raise HLTVError(f"请求失败：{url}\n{self._friendly_error(last_exc)}")

    def _fetch_via_browser(self, url: str) -> str:
        """用 Playwright 浏览器兜底抓取页面（不注入 cookie）。

        说明：Cloudflare 的 __cf_bm 与浏览器 TLS 指纹/UA 强绑定，
        curl_cffi 无法复用其 cookie，注入反而会导致后续请求 403；
        而 demo 下载路径本身不受挑战，因此这里只取 HTML。
        """
        from .browser import (
            BrowserFetchError,
            BrowserFetcher,
            browser_available,
            warn_browser_missing,
        )

        if not browser_available():
            warn_browser_missing()
            raise HLTVError(
                self._friendly_status(403, url)
                + "\n\n（未安装浏览器兜底组件，可执行 `uv sync --extra browser` 后重试）"
            )
        try:
            fetcher = BrowserFetcher(self._config.user_agent)
            html, _ = fetcher.fetch_html(url)
            return html
        except BrowserFetchError as exc:
            raise HLTVError(
                f"{self._friendly_status(403, url)}\n\n浏览器兜底也失败：{exc}"
            ) from exc

    @staticmethod
    def _friendly_status(code: int, url: str) -> str:
        """把 HTTP 状态码转成可操作的中文提示。"""
        if code == 403:
            return (
                "请求被拦截（HTTP 403，很可能是 Cloudflare 机器人检测）。\n"
                "建议按顺序尝试：\n"
                "1. 确认「设置 → 网络引擎」为「自动（curl_cffi 浏览器指纹模拟）」；\n"
                "2. 在设置中配置可用代理（如 http://127.0.0.1:7890 或 socks5://127.0.0.1:1080）；\n"
                "3. 更换最新的浏览器 User-Agent 后重试。"
            )
        if code == 404:
            return "服务器返回 404：链接可能已失效或不存在。"
        return f"服务器返回 HTTP {code}（{url}）。"

    @staticmethod
    def _friendly_error(exc: Exception | None) -> str:
        """把底层异常转成更友好的提示。"""
        if exc is None:
            return "未知错误"
        text = str(exc)
        lowered = text.lower()
        if "connect" in lowered or "connection" in lowered or "resolve" in lowered:
            return "无法连接服务器：请检查网络或代理设置。"
        if "timeout" in lowered or "timed out" in lowered:
            return "请求超时：请检查网络/代理，或调大超时时间。"
        if "proxy" in lowered:
            return "代理连接失败：请检查代理地址是否可用。"
        return f"{type(exc).__name__}: {text.splitlines()[0] if text else exc}"

    # ------------------------------------------------------------------
    # 业务方法
    # ------------------------------------------------------------------
    def get_event(self, event_url: str) -> Event:
        """获取活动信息（名称/ID）。"""
        html = self._request_html(event_url)
        return parse_event_page(html, event_url)

    def get_event_full(self, event_url: str) -> tuple[Event, Champion | None]:
        """获取活动信息与冠军队伍（一次请求同时解析）。

        冠军解析不到（如活动未结束）时 Champion 为 None。
        """
        html = self._request_html(event_url)
        event = parse_event_page(html, event_url)
        champion = parse_event_champion(html, event_url)
        return event, champion

    def get_team_players(self, team_url: str) -> list[str]:
        """获取战队页的当前阵容选手代号。"""
        html = self._request_html(team_url)
        return parse_team_players(html)

    def fetch_bytes(self, url: str) -> bytes:
        """下载原始字节（如队伍徽标图片），供 UI 展示。"""
        resp = self._backend.get_bytes(
            url, self._browser_headers(), self._config.timeout
        )
        return resp

    def list_matches(self, event: Event) -> list[Match]:
        """获取活动下的全部比赛（自动翻页）。

        注意：必须使用绝对 URL——curl_cffi/httpx 后端都没有 base_url，
        相对路径（如 /results?event=8301）会导致请求失败。
        """
        matches: list[Match] = []
        seen: set[int] = set()
        url = f"{self.BASE_URL}/results?event={event.id}"
        for _ in range(self.MAX_RESULTS_PAGES):
            html = self._request_html(url)
            page_matches, next_url = parse_results_page(html, url, event)
            for m in page_matches:
                if m.id not in seen:
                    seen.add(m.id)
                    matches.append(m)
            if not next_url or not page_matches:
                break
            url = next_url
        return matches

    def get_match_detail(self, match_url: str) -> MatchDetail:
        """获取比赛详情（各对局地图与 demo 链接）。"""
        html = self._request_html(match_url)
        return parse_match_page(html, match_url)

    def fetch_html(self, url: str) -> str:
        """获取页面 HTML 文本（带重试；供脚本等场景使用）。"""
        return self._request_html(url)

    def open_demo_stream(
        self, demo: DemoLink, range_start: int | None = None
    ) -> tuple[StreamResponse, int, bool]:
        """打开一个 demo 的下载流。

        返回 (响应, 总字节数, 是否从断点续传)。

        重要：HLTV 的 demo 端点对“不带 Range 的整文件 GET”会返回 403，
        因此这里**总是**发送 Range 头：
        - range_start 为 None 或 0：Range: bytes=0-，从头下载；
        - range_start > 0：Range: bytes={start}-，断点续传；
        服务器支持 Range 时返回 206（总字节数 = start + Content-Length），
        忽略 Range 时返回 200（需要从头下载，由调用方处理）。
        调用方负责关闭响应（resp.close()）。
        """
        start = range_start or 0
        headers = {"Referer": demo.referer} if demo.referer else {}
        headers["Range"] = f"bytes={start}-"

        try:
            resp = self._backend.open_stream(
                demo.url, headers, self._config.timeout
            )
        except Exception as exc:
            raise HLTVError(self._friendly_error(exc)) from exc

        if resp.status_code == 416:
            # Range 越界：说明文件其实已经下载完整
            resp.close()
            raise HLTVError("文件已下载完整（416 Range 越界）。")
        if resp.status_code == 206:
            length = resp.get_header("Content-Length")
            size = int(length) if length else 0
            return resp, start + size, start > 0
        if resp.status_code == 200:
            # 服务器不支持 Range，从头下载
            length = resp.get_header("Content-Length")
            total = int(length) if length else 0
            return resp, total, False
        code = resp.status_code
        resp.close()
        raise HLTVError(f"下载失败：HTTP {code}（{demo.url}）")
