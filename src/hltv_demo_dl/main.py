"""HLTV Demo 下载器——程序入口。

运行方式：
    uv run hltv-demo-dl        # 通过 uv 安装的脚本入口
    python -m hltv_demo_dl     # 模块方式
"""

from __future__ import annotations

import sys
from pathlib import Path


def _load_app_icon() -> "QIcon":
    """加载应用图标（assets/hltv.ico，回退 hltv.png）。"""
    from PySide6.QtGui import QIcon

    assets = Path(__file__).resolve().parent / "assets"
    for name in ("hltv.ico", "hltv.png"):
        path = assets / name
        if path.exists():
            icon = QIcon(str(path))
            if not icon.isNull():
                return icon
    return QIcon()


def main() -> int:
    """启动 PySide6 应用并进入事件循环。"""
    # 延迟导入：避免在没有 PySide6 的环境里 import 报错
    from PySide6.QtWidgets import QApplication

    from .config import AppConfig
    from .ui.main_window import MainWindow

    app = QApplication(sys.argv)
    app.setApplicationName("HLTV Demo 下载器")
    app.setOrganizationName("hltv-demo-dl")
    app.setWindowIcon(_load_app_icon())  # 应用图标（HLTV logo）

    config = AppConfig.load()
    window = MainWindow(config)
    window.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
