"""HLTV 网络客户端：负责所有 HTTP 请求。

- 使用 httpx.Client（线程安全），登录态 cookie、UA 等自动保持；
  下载线程与解析线程可共享同一个实例。
- 支持代理（http/https/socks5，socks5 需 httpx[socks] 额外依赖）。
- 页面请求带重试；demo 下载返回流式响应，由 downloader 管理进度。
"""

from __future__ import annotations

import time
from typing import Iterator

import httpx

from .config import AppConfig
from .models import DemoLink, Event, Match, MatchDetail
from .parser import parse_event_page, parse_match_page, parse_results_page


class HLTVError(Exception):
    """HLTV 请求/解析失败的统一异常，携带对用户友好的中文提示。"""


class HLTVClient:
    """HLTV 客户端。"""

    BASE_URL = "https://www.hltv.org"
    MAX_RETRIES = 3          # 页面请求最大重试次数
    MAX_RESULTS_PAGES = 20   # 结果页最大翻页数（防止意外死循环）
    RETRYABLE_STATUS = {429, 500, 502, 503, 504}

    def __init__(self, config: AppConfig) -> None:
        self._config = config
        self._client = self._build_client()

    # ------------------------------------------------------------------
    # 客户端构建
    # ------------------------------------------------------------------
    def _build_client(self) -> httpx.Client:
        """按当前配置创建 httpx 客户端（代理/超时/UA）。"""
        proxy = self._config.proxy or None
        return httpx.Client(
            base_url=self.BASE_URL,
            headers={
                "User-Agent": self._config.user_agent,
                "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
                "Accept-Language": "en-US,en;q=0.9",
            },
            follow_redirects=True,
            timeout=httpx.Timeout(self._config.timeout, read=self._config.timeout * 2),
            proxy=proxy,
            trust_env=False,  # 只使用界面里显式配置的代理，避免环境变量干扰
        )

    def rebuild(self) -> None:
        """配置（代理/UA 等）变化后重建底层客户端。"""
        old = self._client
        self._client = self._build_client()
        try:
            old.close()
        except Exception:
            pass

    def close(self) -> None:
        """关闭底层连接池。"""
        try:
            self._client.close()
        except Exception:
            pass

    # ------------------------------------------------------------------
    # 底层请求（带重试）
    # ------------------------------------------------------------------
    def _request_html(self, url: str) -> str:
        """GET 一个 HTML 页面并返回文本；带重试与错误包装。"""
        last_exc: Exception | None = None
        for attempt in range(self.MAX_RETRIES):
            try:
                resp = self._client.get(url)
                if resp.status_code in self.RETRYABLE_STATUS:
                    time.sleep(2**attempt)
                    continue
                resp.raise_for_status()
                return resp.text
            except (httpx.HTTPError, httpx.TimeoutException) as exc:
                last_exc = exc
                time.sleep(2**attempt)
        raise HLTVError(
            f"请求失败：{url}\n{self._friendly_error(last_exc)}"
        )

    @staticmethod
    def _friendly_error(exc: Exception | None) -> str:
        """把底层异常转成更友好的提示。"""
        if isinstance(exc, httpx.HTTPStatusError):
            code = exc.response.status_code
            if code == 403:
                return (
                    "服务器返回 403（被 Cloudflare 拦截）。"
                    "可尝试：换用浏览器 UA、开启代理，或稍后再试。"
                )
            if code == 404:
                return "服务器返回 404：链接可能已失效或不存在。"
            return f"服务器返回 HTTP {code}。"
        if isinstance(exc, (httpx.ConnectError, httpx.ConnectTimeout)):
            return "无法连接服务器：请检查网络或代理设置。"
        if isinstance(exc, httpx.TimeoutException):
            return "请求超时：请检查网络/代理，或调大超时时间。"
        if isinstance(exc, (httpx.ProxyError, httpx.ProxyTimeout)):
            return "代理连接失败：请检查代理地址是否可用。"
        return f"{type(exc).__name__}: {exc}"

    # ------------------------------------------------------------------
    # 业务方法
    # ------------------------------------------------------------------
    def get_event(self, event_url: str) -> Event:
        """获取活动信息（名称/ID）。"""
        html = self._request_html(event_url)
        return parse_event_page(html, event_url)

    def list_matches(self, event: Event) -> list[Match]:
        """获取活动下的全部比赛（自动翻页）。"""
        matches: list[Match] = []
        seen: set[int] = set()
        url = f"/results?event={event.id}"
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

    def open_demo_stream(
        self, demo: DemoLink, range_start: int | None = None
    ) -> tuple[httpx.Response, int, bool]:
        """打开一个 demo 的下载流。

        返回 (响应, 总字节数, 是否从断点续传)。
        - range_start 为 None 或 0：从头下载，总字节数取 Content-Length；
        - range_start > 0：发送 Range 请求；服务器支持则返回 206，
          总字节数 = range_start + 本次 Content-Length；
          服务器忽略 Range 时返回 200，需要重新从头下载（调用方处理）。
        调用方负责关闭响应（resp.close()）。
        """
        headers = {}
        resumed = False
        if range_start:
            headers["Range"] = f"bytes={range_start}-"
            resumed = True
        if demo.referer:
            # 部分下载接口会校验 Referer
            headers["Referer"] = demo.referer

        try:
            req = self._client.build_request("GET", demo.url, headers=headers)
            resp = self._client.send(req, stream=True)
        except httpx.HTTPError as exc:
            raise HLTVError(self._friendly_error(exc)) from exc

        if resp.status_code == 416:
            # Range 越界：说明文件其实已经下载完整
            resp.close()
            raise HLTVError("文件已下载完整（416 Range 越界）。")
        if resp.status_code == 206:
            content_length = resp.headers.get("Content-Length")
            length = int(content_length) if content_length else 0
            total = range_start + length
            return resp, total, True
        if resp.status_code == 200:
            # 服务器不支持 Range，从头下载
            content_length = resp.headers.get("Content-Length")
            total = int(content_length) if content_length else 0
            return resp, total, False
        # 其他状态码
        code = resp.status_code
        resp.close()
        raise HLTVError(f"下载失败：HTTP {code}（{demo.url}）")
