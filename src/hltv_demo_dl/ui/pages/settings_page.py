"""④ 设置页：下载目录、代理、网络引擎、并发、主题、自动解压等。"""

from __future__ import annotations

from typing import TYPE_CHECKING

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QFileDialog,
    QHBoxLayout,
    QVBoxLayout,
    QWidget,
)
from qfluentwidgets import (
    BodyLabel,
    CardWidget,
    CheckBox,
    ComboBox,
    FluentIcon,
    LineEdit,
    MessageBox,
    PrimaryPushButton,
    PushButton,
    SpinBox,
    SubtitleLabel,
)

if TYPE_CHECKING:
    from ..main_window import MainWindow


class SettingsPage(QWidget):
    """设置页（替代原来的设置对话框）。"""

    def __init__(self, win: "MainWindow", parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.win = win
        self.setObjectName("settingsPage")
        self._build_ui()
        self.load_from_config()

    # ------------------------------------------------------------------
    # 界面构建
    # ------------------------------------------------------------------
    def _build_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 16, 24, 24)
        layout.setSpacing(12)

        layout.addWidget(SubtitleLabel("设置"))

        card = CardWidget(self)
        form = QVBoxLayout(card)
        form.setSpacing(14)
        form.setContentsMargins(16, 16, 16, 16)

        # 下载保存目录
        form.addWidget(BodyLabel("下载保存目录"))
        dir_row = QHBoxLayout()
        self.save_dir_edit = LineEdit()
        self.save_dir_edit.setPlaceholderText("留空则使用系统下载目录")
        browse_btn = PushButton(FluentIcon.FOLDER, "浏览…")
        browse_btn.clicked.connect(self._pick_save_dir)
        dir_row.addWidget(self.save_dir_edit, 1)
        dir_row.addWidget(browse_btn)
        form.addLayout(dir_row)

        # 代理
        form.addWidget(BodyLabel("代理服务器"))
        self.proxy_edit = LineEdit()
        self.proxy_edit.setPlaceholderText(
            "留空则不使用代理，例如 http://127.0.0.1:7890 或 socks5://127.0.0.1:1080"
        )
        form.addWidget(self.proxy_edit)

        # 网络引擎
        form.addWidget(BodyLabel("网络引擎"))
        self.backend_combo = ComboBox()
        self.backend_combo.addItem("自动（推荐：curl_cffi 浏览器指纹模拟）", "auto")
        self.backend_combo.addItem("curl_cffi（浏览器指纹模拟）", "curl_cffi")
        self.backend_combo.addItem("httpx（标准请求）", "httpx")
        self.backend_combo.setToolTip(
            "curl_cffi 会模拟 Chrome 的 TLS 指纹与请求特征，被 Cloudflare 拦截时优先选择它"
        )
        form.addWidget(self.backend_combo)

        # 主题
        form.addWidget(BodyLabel("界面主题"))
        self.theme_combo = ComboBox()
        self.theme_combo.addItem("跟随系统", "auto")
        self.theme_combo.addItem("浅色", "light")
        self.theme_combo.addItem("深色", "dark")
        self.theme_combo.currentIndexChanged.connect(self._on_theme_changed)
        form.addWidget(self.theme_combo)

        # 并发与超时
        nums_row = QHBoxLayout()
        nums_row.addWidget(BodyLabel("同时下载数"))
        self.concurrent_spin = SpinBox()
        self.concurrent_spin.setRange(1, 16)
        nums_row.addWidget(self.concurrent_spin)
        nums_row.addSpacing(24)
        nums_row.addWidget(BodyLabel("请求超时"))
        self.timeout_spin = SpinBox()
        self.timeout_spin.setRange(10, 300)
        self.timeout_spin.setSuffix(" 秒")
        nums_row.addWidget(self.timeout_spin)
        nums_row.addStretch(1)
        form.addLayout(nums_row)

        # User-Agent
        form.addWidget(BodyLabel("User-Agent"))
        self.ua_edit = LineEdit()
        form.addWidget(self.ua_edit)

        # 开关项
        self.auto_start_check = CheckBox("添加下载任务后自动开始下载")
        self.auto_extract_check = CheckBox(
            "下载完成后自动解压（.rar/.zip/.gz/.bz2 等）"
        )
        self.auto_extract_check.setToolTip(
            "解压到下载文件所在目录；.rar 需要系统装有 7-Zip / WinRAR，或使用 Windows 11 自带的 tar"
        )
        self.browser_check = CheckBox(
            "页面被 Cloudflare 拦截时用真实浏览器兜底（需安装 Playwright）"
        )
        self.browser_check.setToolTip(
            "未安装时可在项目目录执行：uv sync --extra browser（会额外下载 Chromium）"
        )
        form.addWidget(self.auto_start_check)
        form.addWidget(self.auto_extract_check)
        form.addWidget(self.browser_check)

        layout.addWidget(card)

        # 操作按钮
        btn_row = QHBoxLayout()
        save_btn = PrimaryPushButton(FluentIcon.SAVE, "保存设置")
        save_btn.clicked.connect(lambda: self._on_save())
        about_btn = PushButton(FluentIcon.INFO, "关于")
        about_btn.clicked.connect(lambda: self._on_about())
        btn_row.addWidget(save_btn)
        btn_row.addWidget(about_btn)
        btn_row.addStretch(1)
        layout.addLayout(btn_row)
        layout.addStretch(1)

    # ------------------------------------------------------------------
    # 配置读写
    # ------------------------------------------------------------------
    def load_from_config(self) -> None:
        """把当前配置填充到控件。"""
        cfg = self.win.config
        self.save_dir_edit.setText(str(cfg.save_dir))
        self.proxy_edit.setText(cfg.proxy)
        idx = self.backend_combo.findData(cfg.http_backend)
        self.backend_combo.setCurrentIndex(idx if idx >= 0 else 0)
        idx = self.theme_combo.findData(cfg.theme)
        self.theme_combo.setCurrentIndex(idx if idx >= 0 else 0)
        self.concurrent_spin.setValue(cfg.concurrent)
        self.timeout_spin.setValue(int(cfg.timeout))
        self.ua_edit.setText(cfg.user_agent)
        self.auto_start_check.setChecked(cfg.auto_start)
        self.auto_extract_check.setChecked(cfg.auto_extract)
        self.browser_check.setChecked(cfg.browser_fallback)

    def _on_save(self) -> None:
        """校验并保存设置。"""
        cfg = self.win.config
        save_dir = self.save_dir_edit.text().strip()
        if not save_dir:
            self.win.show_warning("请选择下载保存目录。")
            return
        proxy = self.proxy_edit.text().strip()
        if proxy and not (
            proxy.startswith("http://")
            or proxy.startswith("https://")
            or proxy.startswith("socks4://")
            or proxy.startswith("socks5://")
        ):
            self.win.show_warning(
                "代理地址格式不正确。\n示例：http://127.0.0.1:7890、socks5://127.0.0.1:1080"
            )
            return

        cfg.save_dir = save_dir
        cfg.proxy = proxy
        cfg.http_backend = self.backend_combo.currentData()
        cfg.theme = self.theme_combo.currentData()
        cfg.concurrent = self.concurrent_spin.value()
        cfg.timeout = self.timeout_spin.value()
        cfg.user_agent = self.ua_edit.text()
        cfg.auto_start = self.auto_start_check.isChecked()
        cfg.auto_extract = self.auto_extract_check.isChecked()
        cfg.browser_fallback = self.browser_check.isChecked()
        cfg.save()

        # 立即生效
        self.win.client.rebuild()
        self.win.manager.set_concurrency(cfg.concurrent)
        self.win.manager.set_auto_extract(cfg.auto_extract)
        self.win.apply_theme(cfg.theme)
        self.win.matches_page.refresh_local_status()
        self.win.show_success(f"设置已保存（网络引擎：{self.win.client.backend_label}）。")

    # ------------------------------------------------------------------
    # 交互
    # ------------------------------------------------------------------
    def _pick_save_dir(self) -> None:
        chosen = QFileDialog.getExistingDirectory(
            self, "选择下载保存目录", self.save_dir_edit.text().strip()
        )
        if chosen:
            self.save_dir_edit.setText(chosen)

    def _on_theme_changed(self, index: int) -> None:
        """主题切换即时生效（未保存也生效）。"""
        self.win.apply_theme(self.theme_combo.itemData(index))

    def _on_about(self) -> None:
        box = MessageBox("关于 HLTV Demo 下载器", _ABOUT_TEXT, self.win)
        box.yesButton.setText("确定")
        box.cancelButton.hide()
        box.exec()


_ABOUT_TEXT = (
    "从 hltv.org 解析活动与比赛，批量下载 CS2 整场 demo 文件。\n\n"
    "用法：\n"
    "1. 「比赛下载」粘贴活动链接 → 解析活动；\n"
    "2. 双击比赛（或选中后点「查看选中比赛」）→ 「对局详情」查看各对局；\n"
    "3. 点「下载整场 Demo」→ 「下载队列」管理进度。\n\n"
    "支持代理、断点续传、并发下载、暂停/继续、自动解压。\n"
    "请遵守 hltv.org 服务条款，demo 仅供学习研究使用。"
)
