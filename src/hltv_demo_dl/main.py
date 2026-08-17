"""HLTV Demo 下载器——程序入口。

运行方式：
    uv run hltv-demo-dl        # 通过 uv 安装的脚本入口
    python -m hltv_demo_dl     # 模块方式
"""

from __future__ import annotations

import sys


def main() -> int:
    """启动 PySide6 应用并进入事件循环。"""
    # 延迟导入：避免在没有 PySide6 的环境里 import 报错
    from PySide6.QtWidgets import QApplication

    from .config import AppConfig
    from .ui.main_window import MainWindow

    app = QApplication(sys.argv)
    app.setApplicationName("HLTV Demo 下载器")
    app.setOrganizationName("hltv-demo-dl")

    config = AppConfig.load()
    window = MainWindow(config)
    window.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
