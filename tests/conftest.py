"""pytest 公共配置：提供离屏 Qt 应用实例供 UI 测试使用。"""

from __future__ import annotations

import os

# 必须在导入 PySide6 之前设置离屏平台，避免测试环境弹出真实窗口
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtWidgets import QApplication


@pytest.fixture(scope="session")
def qapp():
    """会话级 QApplication（离屏），供 UI 测试构造控件。"""
    app = QApplication.instance() or QApplication([])
    yield app
