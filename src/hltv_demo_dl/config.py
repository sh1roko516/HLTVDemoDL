"""应用配置：下载目录、代理、并发数、User-Agent 等。

配置以 JSON 形式持久化到用户目录：
  Windows: %APPDATA%\\HLTVDemoDL\\config.json
其他系统: ~/.config/HLTVDemoDL/config.json
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

# 默认浏览器 User-Agent（HLTV 对无 UA 或脚本 UA 的请求较敏感）
DEFAULT_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/125.0.0.0 Safari/537.36"
)


def _default_config_dir() -> Path:
    """返回平台相关的配置目录。"""
    if sys.platform == "win32":
        base = Path(os.environ.get("APPDATA", Path.home()))
    elif sys.platform == "darwin":
        base = Path.home() / "Library" / "Application Support"
    else:
        base = Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config"))
    return base / "HLTVDemoDL"


class AppConfig:
    """应用配置对象。

    用法：
        cfg = AppConfig.load()      # 从磁盘加载（不存在则用默认值）
        cfg.save_dir = "..."
        cfg.save()                  # 写回磁盘
    """

    # 各字段的默认值
    DEFAULTS: dict = {
        "save_dir": "",             # 下载保存根目录；空 = 用户下载目录
        "proxy": "",                # 代理地址；空 = 不使用代理
        "concurrent": 3,            # 同时下载的对局数
        "timeout": 30.0,            # HTTP 请求超时（秒）
        "user_agent": DEFAULT_USER_AGENT,
        "auto_start": True,         # 添加下载任务后是否自动开始
        "http_backend": "auto",     # 网络引擎：auto / curl_cffi / httpx
        "browser_fallback": True,   # 页面被 Cloudflare 拦截时用真实浏览器兜底
        "auto_extract": True,       # 下载完成后自动解压归档文件
        "theme": "auto",            # 界面主题：auto / light / dark
    }

    def __init__(self, path: Path | None = None) -> None:
        self.path: Path = path or (_default_config_dir() / "config.json")
        self._data: dict = dict(self.DEFAULTS)

    # ------------------------------------------------------------------
    # 磁盘读写
    # ------------------------------------------------------------------
    @classmethod
    def load(cls, path: Path | None = None) -> "AppConfig":
        """从磁盘加载配置；文件不存在或损坏时回退默认值。"""
        cfg = cls(path)
        if cfg.path.exists():
            try:
                with cfg.path.open("r", encoding="utf-8") as f:
                    loaded = json.load(f)
                if isinstance(loaded, dict):
                    # 仅合并已知键，未知键忽略（向前兼容）
                    for key in cfg.DEFAULTS:
                        if key in loaded:
                            cfg._data[key] = loaded[key]
            except (OSError, ValueError):
                pass  # 损坏的配置文件忽略，使用默认值
        return cfg

    def save(self) -> None:
        """把配置写回磁盘（自动创建目录）。"""
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with self.path.open("w", encoding="utf-8") as f:
                json.dump(self._data, f, ensure_ascii=False, indent=2)
        except OSError as exc:  # 保存失败不应导致程序崩溃
            print(f"[config] 保存配置失败: {exc}", file=sys.stderr)

    # ------------------------------------------------------------------
    # 各配置项的便捷访问
    # ------------------------------------------------------------------
    @property
    def save_dir(self) -> Path:
        """下载保存根目录（保证返回有效 Path）。"""
        raw = self._data.get("save_dir") or ""
        if raw:
            return Path(raw)
        # 默认：用户下载目录
        home = Path.home()
        for cand in (home / "Downloads", home / "下载", home):
            if cand.exists():
                return cand
        return home

    @save_dir.setter
    def save_dir(self, value: str | Path) -> None:
        self._data["save_dir"] = str(value) if value else ""

    @property
    def proxy(self) -> str:
        """代理地址，如 http://127.0.0.1:7890 或 socks5://127.0.0.1:1080。"""
        return str(self._data.get("proxy") or "").strip()

    @proxy.setter
    def proxy(self, value: str) -> None:
        self._data["proxy"] = (value or "").strip()

    @property
    def concurrent(self) -> int:
        return max(1, int(self._data.get("concurrent", 3)))

    @concurrent.setter
    def concurrent(self, value: int) -> None:
        self._data["concurrent"] = max(1, int(value))

    @property
    def timeout(self) -> float:
        return float(self._data.get("timeout", 30.0))

    @timeout.setter
    def timeout(self, value: float) -> None:
        self._data["timeout"] = max(5.0, float(value))

    @property
    def user_agent(self) -> str:
        return str(self._data.get("user_agent") or DEFAULT_USER_AGENT)

    @user_agent.setter
    def user_agent(self, value: str) -> None:
        self._data["user_agent"] = value.strip() or DEFAULT_USER_AGENT

    @property
    def auto_start(self) -> bool:
        return bool(self._data.get("auto_start", True))

    @auto_start.setter
    def auto_start(self, value: bool) -> None:
        self._data["auto_start"] = bool(value)

    @property
    def http_backend(self) -> str:
        """网络引擎：auto（默认，优先 curl_cffi）/ curl_cffi / httpx。"""
        value = str(self._data.get("http_backend", "auto"))
        return value if value in ("auto", "curl_cffi", "httpx") else "auto"

    @http_backend.setter
    def http_backend(self, value: str) -> None:
        self._data["http_backend"] = (
            value if value in ("auto", "curl_cffi", "httpx") else "auto"
        )

    @property
    def browser_fallback(self) -> bool:
        """页面被 Cloudflare 拦截时，是否用真实浏览器（Playwright）兜底。"""
        return bool(self._data.get("browser_fallback", True))

    @browser_fallback.setter
    def browser_fallback(self, value: bool) -> None:
        self._data["browser_fallback"] = bool(value)

    @property
    def auto_extract(self) -> bool:
        """下载完成后是否自动解压归档文件（.rar/.zip/.gz/.bz2 等）。"""
        return bool(self._data.get("auto_extract", True))

    @auto_extract.setter
    def auto_extract(self, value: bool) -> None:
        self._data["auto_extract"] = bool(value)

    @property
    def theme(self) -> str:
        """界面主题：auto / light / dark。"""
        value = str(self._data.get("theme", "auto"))
        return value if value in ("auto", "light", "dark") else "auto"

    @theme.setter
    def theme(self, value: str) -> None:
        self._data["theme"] = (
            value if value in ("auto", "light", "dark") else "auto"
        )

    def as_dict(self) -> dict:
        """返回全部配置（供 UI 读取/展示）。"""
        return dict(self._data)
