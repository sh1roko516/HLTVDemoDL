"""③ 下载队列页：下载进度、并发控制、开始/暂停/取消。"""

from __future__ import annotations

from typing import TYPE_CHECKING

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QAbstractItemView,
    QHBoxLayout,
    QHeaderView,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)
from qfluentwidgets import (
    BodyLabel,
    FluentIcon,
    PrimaryPushButton,
    ProgressBar,
    PushButton,
    RoundMenu,
    SpinBox,
    SubtitleLabel,
    TableWidget,
)

from ...models import DownloadStatus, DownloadTask

if TYPE_CHECKING:
    from ..main_window import MainWindow

DATA_ROLE = Qt.ItemDataRole.UserRole

# 列顺序
COL_FILE, COL_DIR, COL_SIZE, COL_PROGRESS, COL_STATUS = range(5)


class DownloadsPage(QWidget):
    """下载队列页。"""

    def __init__(self, win: "MainWindow", parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.win = win
        self.setObjectName("downloadsPage")

        self._task_rows: dict[str, int] = {}   # task_id -> 行号

        self._build_ui()

    def _build_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 16, 24, 24)
        layout.setSpacing(12)

        layout.addWidget(SubtitleLabel("下载队列"))

        # 控制行
        ctrl = QHBoxLayout()
        ctrl.addWidget(BodyLabel("同时下载数:"))
        self.concurrent_spin = SpinBox()
        self.concurrent_spin.setRange(1, 16)
        self.concurrent_spin.setValue(self.win.config.concurrent)
        self.concurrent_spin.valueChanged.connect(self.win.on_concurrency_changed)
        ctrl.addWidget(self.concurrent_spin)
        ctrl.addSpacing(20)

        self.start_btn = PrimaryPushButton(FluentIcon.PLAY, "开始/继续")
        self.start_btn.clicked.connect(lambda: self.win.manager.start())
        self.pause_btn = PushButton(FluentIcon.PAUSE, "暂停")
        self.pause_btn.clicked.connect(lambda: self.win.manager.pause())
        self.cancel_btn = PushButton(FluentIcon.CANCEL, "取消选中")
        self.cancel_btn.clicked.connect(lambda: self._on_cancel_selected())
        self.clear_btn = PushButton(FluentIcon.DELETE, "清空已完成")
        self.clear_btn.clicked.connect(lambda: self._on_clear_finished())
        ctrl.addWidget(self.start_btn)
        ctrl.addWidget(self.pause_btn)
        ctrl.addWidget(self.cancel_btn)
        ctrl.addWidget(self.clear_btn)
        ctrl.addStretch(1)
        open_dir_btn = PushButton(FluentIcon.FOLDER, "打开保存目录")
        open_dir_btn.clicked.connect(lambda: self.win.open_save_dir())
        ctrl.addWidget(open_dir_btn)
        layout.addLayout(ctrl)

        # 下载列表（所有列可自由拖动调整宽度）
        self.dl_table = TableWidget(self)
        self.dl_table.setColumnCount(5)
        self.dl_table.setHorizontalHeaderLabels(["文件", "保存位置", "大小", "进度", "状态"])
        header = self.dl_table.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        header.setStretchLastSection(False)
        for col, width in ((COL_FILE, 260), (COL_DIR, 320), (COL_SIZE, 150),
                           (COL_PROGRESS, 220), (COL_STATUS, 170)):
            self.dl_table.setColumnWidth(col, width)
        self.dl_table.setSelectionBehavior(
            QAbstractItemView.SelectionBehavior.SelectRows
        )
        self.dl_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.dl_table.setAlternatingRowColors(True)
        self.dl_table.verticalHeader().setVisible(False)
        self.dl_table.setBorderVisible(False)
        self.dl_table.itemDoubleClicked.connect(self._on_row_double_clicked)
        self.dl_table.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.dl_table.customContextMenuRequested.connect(self._on_context_menu)
        layout.addWidget(self.dl_table, 1)

    # ------------------------------------------------------------------
    # 下载管理器的信号槽
    # ------------------------------------------------------------------
    def on_task_added(self, task: DownloadTask) -> None:
        """新任务入队：插入一行。"""
        row = self.dl_table.rowCount()
        self.dl_table.insertRow(row)

        file_item = QTableWidgetItem(task.filename)
        file_item.setData(DATA_ROLE, task)
        file_item.setToolTip(str(task.dest_path))

        dir_item = QTableWidgetItem(str(task.dest_dir))
        dir_item.setToolTip(str(task.dest_dir))

        size_item = QTableWidgetItem("-")

        bar = ProgressBar()
        bar.setRange(0, 1000)
        bar.setValue(0)
        bar.setFixedHeight(8)  # fluent 细条进度条（默认 4px 太细，这里适当加粗）
        bar.setFormat("0%")

        status_item = QTableWidgetItem(task.status.label_zh)

        self.dl_table.setItem(row, COL_FILE, file_item)
        self.dl_table.setItem(row, COL_DIR, dir_item)
        self.dl_table.setItem(row, COL_SIZE, size_item)
        self.dl_table.setCellWidget(row, COL_PROGRESS, bar)
        self.dl_table.setItem(row, COL_STATUS, status_item)
        self._task_rows[task.task_id] = row

    def on_task_updated(self, task: DownloadTask) -> None:
        """任务进度/状态变化：刷新对应行。"""
        row = self._task_rows.get(task.task_id)
        if row is None or row >= self.dl_table.rowCount():
            return
        snap = task.snapshot()
        status = snap["status"]

        bar = self.dl_table.cellWidget(row, COL_PROGRESS)
        pct = int(task.percent() * 10)
        if isinstance(bar, ProgressBar):
            bar.setValue(pct)
            bar.setFormat(f"{pct / 10:.0f}%")

        if snap["total"] > 0:
            self.dl_table.item(row, COL_SIZE).setText(
                f"{_human(snap['downloaded'])} / {_human(snap['total'])}"
            )
        else:
            self.dl_table.item(row, COL_SIZE).setText(_human(snap["downloaded"]))

        status_text = status.label_zh
        if status == DownloadStatus.DOWNLOADING:
            status_text += f" {pct / 10:.0f}%"
        elif status == DownloadStatus.DONE:
            if snap["extracted"]:
                status_text = "已完成·已解压"
            elif snap["extract_error"]:
                status_text = "已完成·解压失败"
        elif status == DownloadStatus.ERROR and snap["error"]:
            status_text += f"：{snap['error'][:80]}"
        self.dl_table.item(row, COL_STATUS).setText(status_text)
        self.dl_table.item(row, COL_STATUS).setToolTip(
            snap["extract_error"] or snap["error"]
        )

        # 任务完成时刷新比赛页的本地状态
        if status == DownloadStatus.DONE:
            self.win.matches_page.refresh_local_status()

    def on_task_removed(self, task_id: str) -> None:
        """任务移除（清空已完成）：重建表格。"""
        self._task_rows.pop(task_id, None)
        self.rebuild()

    def rebuild(self) -> None:
        """按管理器剩余任务重建表格。"""
        self.dl_table.setRowCount(0)
        self._task_rows.clear()
        for task in self.win.manager.all_tasks():
            self.on_task_added(task)

    # ------------------------------------------------------------------
    # 交互
    # ------------------------------------------------------------------
    def _on_cancel_selected(self) -> None:
        rows = {idx.row() for idx in self.dl_table.selectionModel().selectedRows()}
        canceled = 0
        for task_id, row in list(self._task_rows.items()):
            if row in rows:
                self.win.manager.cancel(task_id)
                canceled += 1
        if canceled:
            self.win.show_success(f"已取消 {canceled} 个任务")
        else:
            self.win.show_warning("请先在下载列表中选中要取消的任务。")

    def _on_clear_finished(self) -> None:
        removed = self.win.manager.remove_finished()
        if removed:
            self.win.show_success(f"已清理 {removed} 个已结束的任务")
        else:
            self.win.show_info("没有可清理的已结束任务")

    def _on_row_double_clicked(self, item) -> None:
        """双击下载行：打开文件所在目录。"""
        row = item.row()
        task = self.dl_table.item(row, COL_FILE).data(DATA_ROLE)
        if isinstance(task, DownloadTask) and task.dest_dir.exists():
            from PySide6.QtCore import QUrl
            from PySide6.QtGui import QDesktopServices

            QDesktopServices.openUrl(QUrl.fromLocalFile(str(task.dest_dir)))

    def _on_context_menu(self, pos) -> None:
        """右键菜单。"""
        row = self.dl_table.indexAt(pos).row()
        if row < 0:
            return
        task = self.dl_table.item(row, COL_FILE).data(DATA_ROLE)
        if not isinstance(task, DownloadTask):
            return
        menu = self._build_context_menu(task)
        menu.exec(self.dl_table.viewport().mapToGlobal(pos))

    def _build_context_menu(self, task: DownloadTask) -> RoundMenu:
        """构建下载队列右键菜单（与弹出分离，便于测试）。"""
        from PySide6.QtCore import QUrl
        from PySide6.QtGui import QDesktopServices
        from qfluentwidgets import Action

        menu = RoundMenu("", self)  # RoundMenu(title, parent)

        def add(text: str, icon, slot, enabled: bool = True):
            act = Action(icon, text, self)
            act.triggered.connect(slot)
            act.setEnabled(enabled)
            menu.addAction(act)
            return act

        add(
            "取消任务",
            FluentIcon.CANCEL,
            lambda: self.win.manager.cancel(task.task_id),
            enabled=task.status
            in (DownloadStatus.QUEUED, DownloadStatus.DOWNLOADING, DownloadStatus.PAUSED),
        )
        add(
            "打开所在目录",
            FluentIcon.FOLDER,
            lambda: (
                task.dest_dir.mkdir(parents=True, exist_ok=True),
                QDesktopServices.openUrl(QUrl.fromLocalFile(str(task.dest_dir))),
            ),
        )
        add(
            "打开文件",
            FluentIcon.VIEW,
            lambda: (
                QDesktopServices.openUrl(QUrl.fromLocalFile(str(task.dest_path)))
                if task.dest_path.exists()
                else None
            ),
        )
        menu.addSeparator()
        add(
            "复制文件路径",
            FluentIcon.COPY,
            lambda: self.win.copy_text(str(task.dest_path)),
        )
        add(
            "复制下载链接",
            FluentIcon.LINK,
            lambda: self.win.copy_text(task.demo.url),
        )
        return menu


def _human(num: int | None) -> str:
    """人类可读大小。"""
    from ...utils import human_size

    return human_size(num)
