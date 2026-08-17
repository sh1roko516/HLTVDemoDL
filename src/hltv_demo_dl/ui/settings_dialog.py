"""设置对话框：下载目录、代理、并发数、超时、User-Agent 等。"""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QCheckBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QSpinBox,
    QVBoxLayout,
)

from ..config import AppConfig


class SettingsDialog(QDialog):
    """应用设置对话框；确认后把修改写回 AppConfig 并持久化。"""

    def __init__(self, config: AppConfig, parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle("设置")
        self.setMinimumWidth(460)
        self._config = config

        # ---- 表单控件 ----
        self.save_dir_edit = QLineEdit(str(config.save_dir))
        browse_btn = QPushButton("浏览…")
        browse_btn.clicked.connect(self._pick_save_dir)

        save_row = QHBoxLayout()
        save_row.addWidget(self.save_dir_edit, 1)
        save_row.addWidget(browse_btn)

        self.proxy_edit = QLineEdit(config.proxy)
        self.proxy_edit.setPlaceholderText(
            "留空则不使用代理，例如 http://127.0.0.1:7890 或 socks5://127.0.0.1:1080"
        )

        self.concurrent_spin = QSpinBox()
        self.concurrent_spin.setRange(1, 16)
        self.concurrent_spin.setValue(config.concurrent)
        self.concurrent_spin.setToolTip("同时下载的对局数量")

        self.timeout_spin = QSpinBox()
        self.timeout_spin.setRange(10, 300)
        self.timeout_spin.setSuffix(" 秒")
        self.timeout_spin.setValue(int(config.timeout))

        self.ua_edit = QLineEdit(config.user_agent)

        self.auto_start_check = QCheckBox("添加下载任务后自动开始下载")
        self.auto_start_check.setChecked(config.auto_start)

        # ---- 布局 ----
        form = QFormLayout()
        form.addRow("下载保存目录", save_row)
        form.addRow("代理服务器", self.proxy_edit)
        form.addRow("同时下载数", self.concurrent_spin)
        form.addRow("请求超时", self.timeout_spin)
        form.addRow("User-Agent", self.ua_edit)
        form.addRow("", self.auto_start_check)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.accepted.connect(self._on_accept)
        buttons.rejected.connect(self.reject)

        layout = QVBoxLayout(self)
        layout.addLayout(form)
        layout.addWidget(buttons)

    # ------------------------------------------------------------------
    def _pick_save_dir(self) -> None:
        """弹出目录选择框。"""
        start = self.save_dir_edit.text().strip() or str(self._config.save_dir)
        chosen = QFileDialog.getExistingDirectory(self, "选择下载保存目录", start)
        if chosen:
            self.save_dir_edit.setText(chosen)

    def _on_accept(self) -> None:
        """校验并保存设置。"""
        # 保存目录必须存在或可创建
        save_dir = self.save_dir_edit.text().strip()
        if not save_dir:
            QMessageBox.warning(self, "提示", "请选择下载保存目录。")
            return

        proxy = self.proxy_edit.text().strip()
        if proxy and not (
            proxy.startswith("http://")
            or proxy.startswith("https://")
            or proxy.startswith("socks4://")
            or proxy.startswith("socks5://")
        ):
            QMessageBox.warning(
                self,
                "提示",
                "代理地址格式不正确。\n示例：http://127.0.0.1:7890、socks5://127.0.0.1:1080",
            )
            return

        # 写回配置
        self._config.save_dir = save_dir
        self._config.proxy = proxy
        self._config.concurrent = self.concurrent_spin.value()
        self._config.timeout = self.timeout_spin.value()
        self._config.user_agent = self.ua_edit.text()
        self._config.auto_start = self.auto_start_check.isChecked()
        self._config.save()
        self.accept()
