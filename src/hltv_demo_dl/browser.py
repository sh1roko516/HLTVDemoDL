"""真实浏览器兜底抓取：当 curl_cffi 被 Cloudflare 挑战时，
用 Playwright 驱动 Chromium 打开页面，等挑战自动通过后取回 HTML。

设计：
- playwright 是可选依赖（`uv sync --extra browser`），未安装时自动禁用；
- 每次调用独立创建/关闭浏览器，天然线程安全；用信号量限制并发，
  避免批量解析比赛时同时拉起多个 Chromium 实例；
- 注意：Cloudflare 的 __cf_bm cookie 与浏览器 TLS 指纹/UA 强绑定，
  curl 无法复用，因此浏览器只用于抓取被挑战的页面，不参与下载。
"""

from __future__ import annotations

import threading
import time

from .config import DEFAULT_USER_AGENT

# 最多同时运行 2 个浏览器实例（批量解析比赛时防止内存爆炸）
_BROWSER_SLOTS = threading.BoundedSemaphore(2)

_browser_missing_warned = False


def browser_available() -> bool:
    """Playwright 是否已安装。"""
    try:
        import playwright  # noqa: F401

        return True
    except ImportError:
        return False


class BrowserFetchError(Exception):
    """浏览器抓取失败。"""


class BrowserFetcher:
    """用真实浏览器抓取被 Cloudflare 挑战的页面。"""

    # 挑战等待上限（秒）
    CHALLENGE_TIMEOUT = 45.0

    def __init__(self, user_agent: str = DEFAULT_USER_AGENT) -> None:
        self.user_agent = user_agent

    def fetch_html(self, url: str) -> tuple[str, dict[str, str]]:
        """抓取页面，返回 (HTML 文本, cookie字典)。

        阻塞等待 Cloudflare 挑战通过（标题不再是 “Just a moment”）。
        cookie 仅作参考，不会注入网络会话（与浏览器指纹绑定，无法复用）。
        """
        from playwright.sync_api import sync_playwright  # 延迟导入

        with _BROWSER_SLOTS:  # 限制并发浏览器数量
            with sync_playwright() as p:
                browser = p.chromium.launch(
                    headless=True,
                    args=["--disable-blink-features=AutomationControlled"],
                )
                try:
                    context = browser.new_context(
                        user_agent=self.user_agent,
                        locale="en-US",
                        viewport={"width": 1366, "height": 900},
                    )
                    page = context.new_page()
                    page.goto(url, wait_until="domcontentloaded", timeout=30_000)

                    # 轮询等待挑战通过（标题从 “Just a moment” 变为真实标题）
                    deadline = time.monotonic() + self.CHALLENGE_TIMEOUT
                    while time.monotonic() < deadline:
                        try:
                            title = (page.title() or "").lower()
                        except Exception:
                            title = ""
                        if "just a moment" not in title:
                            break
                        time.sleep(0.5)
                    else:
                        raise BrowserFetchError(
                            f"浏览器等待 Cloudflare 挑战超时（{url}）"
                        )

                    page.wait_for_load_state("load", timeout=30_000)
                    html = page.content()
                    cookies = {
                        c["name"]: c["value"] for c in context.cookies()
                    }
                    return html, cookies
                except BrowserFetchError:
                    raise
                except Exception as exc:  # 浏览器侧任何异常
                    raise BrowserFetchError(f"浏览器抓取失败：{exc}") from exc
                finally:
                    try:
                        browser.close()
                    except Exception:
                        pass


def warn_browser_missing() -> None:
    """首次发现未安装 playwright 时打印一次安装提示。"""
    global _browser_missing_warned
    if _browser_missing_warned:
        return
    _browser_missing_warned = True
    print(
        "[提示] 比赛页被 Cloudflare 拦截，但未安装浏览器兜底组件。\n"
        "  如需自动绕过，请执行：uv sync --extra browser 后重试（需下载 Chromium）。",
        flush=True,
    )


def close_browser() -> None:
    """关闭所有浏览器实例（应用退出时调用；未安装时无操作）。"""
    # 每个 fetch 调用都会自行关闭浏览器，这里仅作为兜底清理
    import gc

    gc.collect()

