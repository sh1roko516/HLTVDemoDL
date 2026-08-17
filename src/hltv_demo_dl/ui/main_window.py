"""主窗口：HLTV Demo 下载器的主界面。

界面分三个区域（自上而下）：
  ① 活动与比赛 —— 输入活动链接，解析出比赛列表，可勾选批量下载；
  ② 比赛对局 —— 输入比赛链接（或从列表双击），列出各对局与 demo；
  ③ 下载队列 —— 展示下载进度，控制开始/暂停/取消与并发数。

所有网络解析都在后台线程进行，通过信号回传主线程，UI 不卡顿。
"""

from __future__ import annotations

from PySide6.QtCore import QThreadPool, Qt, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QComboBox,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMenu,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QSpinBox,
    QSplitter,
    QStatusBar,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from ..config import AppConfig
from ..downloader import DownloadManager
from ..hltv_client import HLTVClient
from ..models import DownloadStatus, DownloadTask, Event, MapGame, Match, MatchDetail
from ..parser import parse_event_id
from ..utils import human_size, sanitize_filename, unique_path
from .settings_dialog import SettingsDialog
from .workers import TaskRunner

# 表格里存业务对象的角色
DATA_ROLE = Qt.ItemDataRole.UserRole


class MainWindow(QMainWindow):
    """主窗口。"""

    def __init__(self, config: AppConfig) -> None:
        super().__init__()
        self.config = config
        self.setWindowTitle("HLTV Demo 下载器")
        self.resize(1020, 780)

        # ---- 核心对象 ----
        self.client = HLTVClient(config)
        self.manager = DownloadManager(
            self.client,
            config.concurrent,
            auto_extract=config.auto_extract,
            parent=self,
        )
        self.thread_pool = QThreadPool.globalInstance()

        # ---- 状态数据 ----
        self.current_event: Event | None = None
        self.current_match: MatchDetail | None = None
        self.match_details: dict[int, MatchDetail] = {}   # match_id -> 详情缓存
        self._match_rows: dict[int, int] = {}             # match_id -> 表格行
        self._task_rows: dict[str, int] = {}              # task_id -> 表格行
        self._batch_total = 0
        self._batch_done = 0

        self._build_ui()
        self._connect_manager_signals()
        self.set_status("就绪。粘贴活动链接后点击「解析活动」开始。")

    # ==================================================================
    # 界面构建
    # ==================================================================
    def _build_ui(self) -> None:
        """构建整个界面。"""
        # ---- 菜单栏 ----
        menu = self.menuBar()
        settings_menu = menu.addMenu("设置(&S)")
        settings_menu.addAction("选项…", self.open_settings)
        help_menu = menu.addMenu("帮助(&H)")
        help_menu.addAction("关于", self.show_about)

        # ---- 三个区域 ----
        event_box = self._build_event_group()
        match_box = self._build_match_group()
        download_box = self._build_download_group()

        splitter = QSplitter(Qt.Orientation.Vertical)
        splitter.addWidget(event_box)
        splitter.addWidget(match_box)
        splitter.addWidget(download_box)
        splitter.setSizes([300, 230, 220])
        splitter.setChildrenCollapsible(False)

        central = QWidget()
        layout = QVBoxLayout(central)
        layout.setContentsMargins(6, 6, 6, 6)
        layout.addWidget(splitter)
        self.setCentralWidget(central)

        # ---- 状态栏 ----
        self.status_bar = QStatusBar()
        self.setStatusBar(self.status_bar)

    def _build_event_group(self) -> QGroupBox:
        """① 活动与比赛区域。"""
        box = QGroupBox("① 活动与比赛")
        layout = QVBoxLayout(box)

        # 输入行：活动链接 + 解析按钮
        row = QHBoxLayout()
        self.event_combo = QComboBox()
        self.event_combo.setEditable(True)
        self.event_combo.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
        self.event_combo.lineEdit().setPlaceholderText(
            "活动链接，如 https://www.hltv.org/events/8301/iem-cologne-major-2026（也支持直接填活动ID）"
        )
        self.parse_event_btn = QPushButton("解析活动")
        self.parse_event_btn.setToolTip("解析活动链接，列出该活动下的全部比赛")
        self.parse_event_btn.clicked.connect(self.on_parse_event)
        row.addWidget(self.event_combo, 1)
        row.addWidget(self.parse_event_btn)
        layout.addLayout(row)

        # 比赛列表（最后一列“本地状态”提示该比赛是否已下载过）
        self.match_table = QTableWidget(0, 6)
        self.match_table.setHorizontalHeaderLabels(
            ["选择", "比赛", "日期", "赛制", "比分", "本地状态"]
        )
        self.match_table.horizontalHeader().setSectionResizeMode(
            1, QHeaderView.ResizeMode.Stretch
        )
        self.match_table.setSelectionBehavior(
            QAbstractItemView.SelectionBehavior.SelectRows
        )
        self.match_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.match_table.setAlternatingRowColors(True)
        self.match_table.verticalHeader().setVisible(False)
        self.match_table.itemDoubleClicked.connect(self.on_match_double_clicked)
        self.match_table.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.match_table.customContextMenuRequested.connect(self._on_match_table_menu)
        layout.addWidget(self.match_table, 1)

        # 操作按钮
        # 语义约定：选中 = 表格里高亮的行（查看用）；勾选 = ☑ 复选框（批量下载用）
        btns = QHBoxLayout()
        self.view_match_btn = QPushButton("查看选中比赛")
        self.view_match_btn.setToolTip("解析列表中当前选中的（高亮）那场比赛，在下方列出各对局")
        self.view_match_btn.clicked.connect(self.on_view_selected_matches)
        self.dl_checked_btn = QPushButton("下载已勾选比赛")
        self.dl_checked_btn.setToolTip("解析勾选（☑）的每一场比赛并下载其整场 demo")
        self.dl_checked_btn.clicked.connect(self.on_download_checked_matches)
        self.dl_all_btn = QPushButton("下载活动全部比赛")
        self.dl_all_btn.setToolTip("一键下载当前活动下的全部比赛 demo")
        self.dl_all_btn.clicked.connect(self.on_download_all_matches)
        btns.addStretch(1)
        btns.addWidget(self.view_match_btn)
        btns.addWidget(self.dl_checked_btn)
        btns.addWidget(self.dl_all_btn)
        layout.addLayout(btns)
        return box

    def _build_match_group(self) -> QGroupBox:
        """② 比赛对局区域。"""
        box = QGroupBox("② 比赛对局")
        layout = QVBoxLayout(box)

        # 输入行：比赛链接 + 解析按钮
        row = QHBoxLayout()
        self.match_url_edit = QLineEdit()
        self.match_url_edit.setPlaceholderText(
            "比赛链接，如 https://www.hltv.org/matches/2395002/furia-vs-falcons-iem-cologne-major-2026"
        )
        self.parse_match_btn = QPushButton("解析比赛")
        self.parse_match_btn.setToolTip("解析比赛链接，列出比赛中的各对局")
        self.parse_match_btn.clicked.connect(self.on_parse_match_url)
        row.addWidget(self.match_url_edit, 1)
        row.addWidget(self.parse_match_btn)
        layout.addLayout(row)

        # 标题行
        self.match_title_label = QLabel("（尚未加载比赛）")
        self.match_title_label.setStyleSheet("font-weight: bold;")
        layout.addWidget(self.match_title_label)

        # 对局列表（仅展示地图与比分；HLTV 每场只提供 1 个整场 demo，
        # 因此不再提供按对局选择下载）
        self.map_table = QTableWidget(0, 3)
        self.map_table.setHorizontalHeaderLabels(["地图", "比分", "Demo"])
        self.map_table.horizontalHeader().setSectionResizeMode(
            0, QHeaderView.ResizeMode.Stretch
        )
        self.map_table.setSelectionBehavior(
            QAbstractItemView.SelectionBehavior.SelectRows
        )
        self.map_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.map_table.setAlternatingRowColors(True)
        self.map_table.verticalHeader().setVisible(False)
        self.map_table.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.map_table.customContextMenuRequested.connect(self._on_map_table_menu)
        layout.addWidget(self.map_table, 1)

        # 操作按钮：只保留“下载整场 Demo”
        btns = QHBoxLayout()
        self.dl_match_btn = QPushButton("下载整场 Demo")
        self.dl_match_btn.setToolTip(
            "HLTV 每场比赛只提供 1 个整场 demo 文件（含全部已打地图）"
        )
        self.dl_match_btn.clicked.connect(self.on_download_match_demo)
        btns.addStretch(1)
        btns.addWidget(self.dl_match_btn)
        layout.addLayout(btns)
        return box

    def _build_download_group(self) -> QGroupBox:
        """③ 下载队列区域。"""
        box = QGroupBox("③ 下载队列")
        layout = QVBoxLayout(box)

        # 控制行
        ctrl = QHBoxLayout()
        ctrl.addWidget(QLabel("同时下载数:"))
        self.concurrent_spin = QSpinBox()
        self.concurrent_spin.setRange(1, 16)
        self.concurrent_spin.setValue(self.config.concurrent)
        self.concurrent_spin.setToolTip("同时下载的对局数量（可随时调整）")
        self.concurrent_spin.valueChanged.connect(self.on_concurrency_changed)
        ctrl.addWidget(self.concurrent_spin)
        ctrl.addSpacing(16)

        self.start_btn = QPushButton("开始/继续")
        self.start_btn.clicked.connect(lambda: self.manager.start())
        self.pause_btn = QPushButton("暂停")
        self.pause_btn.clicked.connect(self.manager.pause)
        self.cancel_btn = QPushButton("取消选中")
        self.cancel_btn.clicked.connect(self.on_cancel_selected)
        self.clear_btn = QPushButton("清空已完成")
        self.clear_btn.clicked.connect(self.on_clear_finished)
        self.open_dir_btn = QPushButton("打开保存目录")
        self.open_dir_btn.clicked.connect(self.on_open_save_dir)
        ctrl.addWidget(self.start_btn)
        ctrl.addWidget(self.pause_btn)
        ctrl.addWidget(self.cancel_btn)
        ctrl.addWidget(self.clear_btn)
        ctrl.addStretch(1)
        ctrl.addWidget(self.open_dir_btn)
        layout.addLayout(ctrl)

        # 下载列表
        self.dl_table = QTableWidget(0, 5)
        self.dl_table.setHorizontalHeaderLabels(["文件", "保存位置", "大小", "进度", "状态"])
        self.dl_table.horizontalHeader().setSectionResizeMode(
            0, QHeaderView.ResizeMode.Stretch
        )
        self.dl_table.setSelectionBehavior(
            QAbstractItemView.SelectionBehavior.SelectRows
        )
        self.dl_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.dl_table.setAlternatingRowColors(True)
        self.dl_table.verticalHeader().setVisible(False)
        self.dl_table.itemDoubleClicked.connect(self.on_download_double_clicked)
        self.dl_table.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.dl_table.customContextMenuRequested.connect(self._on_download_table_menu)
        layout.addWidget(self.dl_table, 1)
        return box

    def _connect_manager_signals(self) -> None:
        """连接下载管理器的信号到界面槽函数。"""
        self.manager.task_added.connect(self._on_task_added)
        self.manager.task_updated.connect(self._on_task_updated)
        self.manager.task_removed.connect(self._on_task_removed)
        self.manager.all_finished.connect(self._on_all_finished)

    # ==================================================================
    # 事件解析与列表
    # ==================================================================
    def on_parse_event(self) -> None:
        """解析活动链接 -> 拉取比赛列表（后台线程）。"""
        url = self.event_combo.currentText().strip()
        if not url:
            QMessageBox.information(self, "提示", "请先输入活动链接。")
            return
        event_id = parse_event_id(url)
        if event_id is None:
            if url.isdigit():  # 允许直接输入活动 ID
                url = f"https://www.hltv.org/events/{url}"
            else:
                QMessageBox.warning(self, "提示", "无法从链接中识别活动 ID。")
                return

        self.parse_event_btn.setEnabled(False)
        self.set_status("正在解析活动…")
        runner = TaskRunner(self._fetch_event_matches, url)
        runner.signals.done.connect(self._on_event_loaded)
        runner.signals.error.connect(self.on_parse_error)
        runner.signals.progress.connect(self.set_status)
        self.thread_pool.start(runner)

    def _fetch_event_matches(self, url: str, progress=None) -> tuple[Event, list[Match]]:
        """后台：获取活动信息 + 全部比赛列表。"""
        if progress:
            progress("正在获取活动信息…")
        event = self.client.get_event(url)
        if progress:
            progress(f"正在获取活动《{event.name}》的比赛列表…")
        matches = self.client.list_matches(event)
        return event, matches

    def _on_event_loaded(self, result) -> None:
        """活动解析完成：填充比赛表格。"""
        self.parse_event_btn.setEnabled(True)
        event, matches = result
        self.current_event = event
        self.match_details.clear()
        self._fill_match_table(matches)
        # 记录历史链接
        url = self.event_combo.currentText().strip()
        if url and self.event_combo.findText(url) == -1:
            self.event_combo.insertItem(0, url)
        self.set_status(f"已解析活动《{event.name}》，共 {len(matches)} 场比赛")

    def _fill_match_table(self, matches: list[Match]) -> None:
        """把比赛列表写入表格，并刷新本地下载状态提示。"""
        self.match_table.setRowCount(0)
        self._match_rows.clear()
        self.match_table.setRowCount(len(matches))
        for i, m in enumerate(matches):
            check = QTableWidgetItem()
            check.setCheckState(Qt.CheckState.Unchecked)
            check.setTextAlignment(Qt.AlignmentFlag.AlignCenter)

            name = QTableWidgetItem(m.title)
            name.setData(DATA_ROLE, m)
            date = QTableWidgetItem(m.date_str)
            bo = QTableWidgetItem(m.bo)
            score = QTableWidgetItem(m.score)
            local = QTableWidgetItem("")  # 本地状态：已下载提示
            for col, item in enumerate((check, name, date, bo, score, local)):
                self.match_table.setItem(i, col, item)
            self._match_rows[m.id] = i
        self._refresh_local_status()

    def _match_dir(self, match: Match) -> Path:
        """计算一场比赛对应的下载目录：[保存目录]/[活动名]/[比赛名]。"""
        event_name = match.event_name or (
            self.current_event.name if self.current_event else ""
        ) or f"event-{match.event_id or match.id}"
        return (
            self.config.save_dir
            / sanitize_filename(event_name)
            / sanitize_filename(match.title)
        )

    def _match_dir_slug(self, match: Match) -> Path:
        """按比赛链接 slug 计算目录（兜底：旧版本曾用 slug 作为比赛名）。"""
        event_name = match.event_name or (
            self.current_event.name if self.current_event else ""
        ) or f"event-{match.event_id or match.id}"
        slug = match.url.rstrip("/").rsplit("/", 1)[-1]
        return (
            self.config.save_dir
            / sanitize_filename(event_name)
            / sanitize_filename(slug)
        )

    def _match_dir_has_files(self, match: Match) -> bool:
        """判断比赛目录是否已有下载文件（不含 .part 临时文件）。"""
        return self._find_existing_match_dir(match) is not None

    def _find_existing_match_dir(self, match: Match) -> Path | None:
        """返回已有下载文件的比赛目录（标题目录优先，slug 目录兜底）。"""
        for candidate in (self._match_dir(match), self._match_dir_slug(match)):
            if candidate.exists() and any(
                p.is_file() and p.suffix != ".part" for p in candidate.iterdir()
            ):
                return candidate
        return None

    def _refresh_local_status(self) -> None:
        """检查每个比赛的下载目录是否已有文件，有则在“本地状态”列标记。"""
        for row in range(self.match_table.rowCount()):
            match = self.match_table.item(row, 1).data(DATA_ROLE)
            if not isinstance(match, Match):
                continue
            existing = self._find_existing_match_dir(match)
            item = self.match_table.item(row, 5)
            item.setText("✔ 已下载" if existing else "")
            item.setToolTip(str(existing) if existing else "")

    # ------------------------------------------------------------------
    # 比赛详情解析
    # ------------------------------------------------------------------
    def on_parse_match_url(self) -> None:
        """直接解析用户粘贴的比赛链接。"""
        url = self.match_url_edit.text().strip()
        if not url:
            QMessageBox.information(self, "提示", "请先输入比赛链接。")
            return
        self._load_match_url(url)

    def on_match_double_clicked(self, item) -> None:
        """双击比赛行 -> 查看该比赛的对局。"""
        row = item.row()
        match = self.match_table.item(row, 1).data(DATA_ROLE)
        if isinstance(match, Match):
            self.load_match(match)

    # ==================================================================
    # 右键菜单（比赛列表 / 对局列表 / 下载列表）
    # ==================================================================
    def _row_match_at(self, pos) -> Match | None:
        """返回右键位置所在行的比赛。"""
        row = self.match_table.indexAt(pos).row()
        if row < 0:
            return None
        match = self.match_table.item(row, 1).data(DATA_ROLE)
        return match if isinstance(match, Match) else None

    def _on_match_table_menu(self, pos) -> None:
        """比赛列表右键菜单。"""
        match = self._row_match_at(pos)
        if match is None:
            return
        menu = self._build_match_menu(match)
        menu.exec(self.match_table.viewport().mapToGlobal(pos))

    def _build_match_menu(self, match: Match) -> QMenu:
        """构建比赛右键菜单（与弹出分离，便于测试）。"""
        menu = QMenu(self)
        menu.addAction("查看比赛详情", lambda: self.dispatch_match_action("view", match))
        menu.addAction("下载整场 Demo", lambda: self.dispatch_match_action("download", match))
        menu.addSeparator()
        menu.addAction("在浏览器中打开比赛页", lambda: self.dispatch_match_action("open", match))
        menu.addAction("复制比赛链接", lambda: self.dispatch_match_action("copy_link", match))
        checked = self._is_match_checked(match)
        menu.addAction(
            "取消勾选" if checked else "勾选该比赛",
            lambda: self.dispatch_match_action("toggle_check", match),
        )
        menu.addSeparator()
        act_dir = menu.addAction(
            "打开下载目录", lambda: self.dispatch_match_action("open_dir", match)
        )
        act_dir.setEnabled(self._match_dir_has_files(match))
        return menu

    def _is_match_checked(self, match: Match) -> bool:
        """比赛是否已勾选。"""
        for row in range(self.match_table.rowCount()):
            if self.match_table.item(row, 1).data(DATA_ROLE) is match:
                return (
                    self.match_table.item(row, 0).checkState()
                    == Qt.CheckState.Checked
                )
        return False

    def dispatch_match_action(self, action: str, match: Match) -> None:
        """执行比赛右键菜单动作（单独抽出便于测试）。"""
        if action == "view":
            self.load_match(match)
        elif action == "download":
            self._download_matches([match])
        elif action == "open":
            QDesktopServices.openUrl(QUrl(match.url))
        elif action == "copy_link":
            QApplication.clipboard().setText(match.url)
            self.set_status(f"已复制比赛链接：{match.url}")
        elif action == "toggle_check":
            for row in range(self.match_table.rowCount()):
                if self.match_table.item(row, 1).data(DATA_ROLE) is match:
                    item = self.match_table.item(row, 0)
                    item.setCheckState(
                        Qt.CheckState.Unchecked
                        if item.checkState() == Qt.CheckState.Checked
                        else Qt.CheckState.Checked
                    )
                    break
        elif action == "open_dir":
            existing = self._find_existing_match_dir(match)
            match_dir = existing or self._match_dir(match)
            match_dir.mkdir(parents=True, exist_ok=True)
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(match_dir)))

    def _on_map_table_menu(self, pos) -> None:
        """对局列表右键菜单。"""
        row = self.map_table.indexAt(pos).row()
        if row < 0 or self.current_match is None:
            return
        mp = self.map_table.item(row, 0).data(DATA_ROLE)
        menu = self._build_map_menu(mp)
        menu.exec(self.map_table.viewport().mapToGlobal(pos))

    def _build_map_menu(self, mp: MapGame) -> QMenu:
        """构建对局右键菜单。"""
        menu = QMenu(self)
        menu.addAction(
            "下载整场 Demo",
            lambda: self.dispatch_map_action("download", mp),
        )
        menu.addAction(
            "复制地图名",
            lambda: self.dispatch_map_action("copy_name", mp),
        )
        return menu

    def dispatch_map_action(self, action: str, mp: MapGame) -> None:
        """执行对局右键菜单动作（单独抽出便于测试）。"""
        if action == "download" and self.current_match is not None:
            tasks = self._build_tasks(self.current_match, [mp])
            self._add_tasks(tasks)
        elif action == "copy_name":
            QApplication.clipboard().setText(mp.name)
            self.set_status(f"已复制地图名：{mp.name}")

    def _on_download_table_menu(self, pos) -> None:
        """下载队列右键菜单。"""
        row = self.dl_table.indexAt(pos).row()
        if row < 0:
            return
        task = self.dl_table.item(row, 0).data(DATA_ROLE)
        if not isinstance(task, DownloadTask):
            return
        menu = self._build_download_menu(task)
        menu.exec(self.dl_table.viewport().mapToGlobal(pos))

    def _build_download_menu(self, task: DownloadTask) -> QMenu:
        """构建下载队列右键菜单。"""
        menu = QMenu(self)
        act_cancel = menu.addAction(
            "取消任务", lambda: self.dispatch_download_action("cancel", task)
        )
        act_cancel.setEnabled(
            task.status
            in (DownloadStatus.QUEUED, DownloadStatus.DOWNLOADING, DownloadStatus.PAUSED)
        )
        menu.addAction(
            "打开所在目录", lambda: self.dispatch_download_action("open_dir", task)
        )
        menu.addAction(
            "打开文件", lambda: self.dispatch_download_action("open_file", task)
        )
        menu.addSeparator()
        menu.addAction(
            "复制文件路径", lambda: self.dispatch_download_action("copy_path", task)
        )
        menu.addAction(
            "复制下载链接", lambda: self.dispatch_download_action("copy_url", task)
        )
        return menu

    def dispatch_download_action(self, action: str, task: DownloadTask) -> None:
        """执行下载队列右键菜单动作（单独抽出便于测试）。"""
        if action == "cancel":
            self.manager.cancel(task.task_id)
        elif action == "open_dir":
            task.dest_dir.mkdir(parents=True, exist_ok=True)
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(task.dest_dir)))
        elif action == "open_file":
            if task.dest_path.exists():
                QDesktopServices.openUrl(QUrl.fromLocalFile(str(task.dest_path)))
        elif action == "copy_path":
            QApplication.clipboard().setText(str(task.dest_path))
            self.set_status("已复制文件路径")
        elif action == "copy_url":
            QApplication.clipboard().setText(task.demo.url)
            self.set_status("已复制下载链接")

    def on_view_selected_matches(self) -> None:
        """查看列表中选中的比赛（高亮行）。

        只解析当前选中的那一场比赛（不再轮番解析所有勾选的比赛）；
        勾选（☑）只用于「下载已勾选比赛」。
        """
        matches = self.selected_matches()
        if not matches:
            QMessageBox.information(
                self, "提示", "请先在比赛列表中单击选中（高亮）要查看的比赛。"
            )
            return
        self.load_match(matches[0])

    def load_match(self, match: Match) -> None:
        """加载比赛详情；已有缓存则直接展示。"""
        self.match_url_edit.setText(match.url)
        cached = self.match_details.get(match.id)
        if cached is not None:
            self._show_match_detail(cached)
            return
        self._fetch_match_async(match)

    def _fetch_match_async(self, match: Match) -> None:
        """后台解析一场比赛的详情。"""
        self.set_status(f"正在解析比赛《{match.title}》…")
        runner = TaskRunner(self.client.get_match_detail, match.url)
        runner.signals.done.connect(self._on_match_loaded)
        runner.signals.error.connect(self.on_parse_error)
        self.thread_pool.start(runner)

    def _load_match_url(self, url: str) -> None:
        """按 URL 加载比赛（构造临时 Match 对象）。"""
        self.set_status("正在解析比赛链接…")
        runner = TaskRunner(self.client.get_match_detail, url)
        runner.signals.done.connect(self._on_match_loaded)
        runner.signals.error.connect(self.on_parse_error)
        self.thread_pool.start(runner)

    def _on_match_loaded(self, detail: MatchDetail) -> None:
        """比赛详情解析完成：展示并缓存。"""
        self.match_details[detail.match.id] = detail
        self._show_match_detail(detail)

    def _show_match_detail(self, detail: MatchDetail) -> None:
        """把比赛详情展示到对局表格。"""
        self.current_match = detail
        match = detail.match
        title = match.title
        if match.event_name:
            title += f"  ——  {match.event_name}"
        self.match_title_label.setText(title)
        self.match_url_edit.setText(match.url)

        self.map_table.setRowCount(0)
        self.map_table.setRowCount(len(detail.maps))
        for i, mp in enumerate(detail.maps):
            name = QTableWidgetItem(mp.name)
            name.setData(DATA_ROLE, mp)
            score_text = f"{mp.score_a} : {mp.score_b}".strip(" :") if mp.score_a else "-"
            score = QTableWidgetItem(score_text)
            demo_text = "、".join(d.label for d in mp.demos) if mp.demos else "（无 demo）"
            demo = QTableWidgetItem(demo_text)
            for col, item in enumerate((name, score, demo)):
                self.map_table.setItem(i, col, item)
        self.set_status(f"比赛《{match.title}》解析完成，共 {len(detail.maps)} 个对局")

    # ==================================================================
    # 下载任务构建
    # ==================================================================
    def checked_matches(self) -> list[Match]:
        """返回比赛列表中勾选（☑）的所有比赛，用于批量下载。"""
        out: list[Match] = []
        for row in range(self.match_table.rowCount()):
            item = self.match_table.item(row, 0)
            if item is not None and item.checkState() == Qt.CheckState.Checked:
                match = self.match_table.item(row, 1).data(DATA_ROLE)
                if isinstance(match, Match):
                    out.append(match)
        return out

    def selected_matches(self) -> list[Match]:
        """返回比赛列表中当前选中（高亮行）的比赛，用于查看详情。"""
        out: list[Match] = []
        for index in self.match_table.selectionModel().selectedRows():
            match = self.match_table.item(index.row(), 1).data(DATA_ROLE)
            if isinstance(match, Match):
                out.append(match)
        return out

    def _build_tasks(self, detail: MatchDetail, maps: list[MapGame]) -> list[DownloadTask]:
        """把对局列表转成下载任务；目录结构为 活动/比赛/对局。"""
        match = detail.match
        event_name = (
            match.event_name
            or (self.current_event.name if self.current_event else "")
            or f"event-{match.event_id or match.id}"
        )
        # 目录：保存根目录 / 活动 / 比赛
        event_dir = self.config.save_dir / sanitize_filename(event_name)
        match_dir = event_dir / sanitize_filename(match.title)

        tasks: list[DownloadTask] = []
        seen_urls: set[str] = set()  # 同一 demo（如整场录像）只下载一次
        for mp in maps:
            if not mp.demos:
                continue
            for demo in mp.demos:
                if demo.url in seen_urls:
                    continue  # 多张地图共享同一个整场 demo，去重
                seen_urls.add(demo.url)
                if "全场" in demo.label:
                    # 整场录像：以比赛名命名；HLTV 现在的整场 demo 是 .rar
                    base = sanitize_filename(match.title)
                    ext = ".rar"
                else:
                    # 单图 demo：序号-地图名（-标签），扩展名为 .dem.gz
                    label = (
                        ""
                        if demo.label.lower() == "demo"
                        else f"-{sanitize_filename(demo.label)}"
                    )
                    base = f"{mp.number:02d}-{sanitize_filename(mp.name)}{label}"
                    ext = ".dem.gz"
                filename = sanitize_filename(f"{base}{ext}")
                # 已存在同名文件时自动加序号，避免覆盖
                dest = unique_path(match_dir / filename)
                tasks.append(
                    DownloadTask(
                        demo=demo,
                        dest_dir=match_dir,
                        filename=dest.name,
                        source=f"{event_name} / {match.title} / {mp.name}",
                    )
                )
        return tasks

    def _add_tasks(self, tasks: list[DownloadTask]) -> None:
        """把任务加入队列，并按设置决定是否自动开始。"""
        if not tasks:
            return
        self.manager.add_tasks(tasks)
        self.set_status(f"已加入 {len(tasks)} 个下载任务")
        if self.config.auto_start and not self.manager.paused:
            self.manager.start()

    # ------------------------------------------------------------------
    # 下载入口
    # ------------------------------------------------------------------
    def on_download_match_demo(self) -> None:
        """下载当前比赛的整场 demo（HLTV 每场只提供 1 个文件）。

        _build_tasks 内部会按 demo URL 去重，多张地图共享的整场
        demo 只会生成一个下载任务。
        """
        detail = self.current_match
        if detail is None:
            QMessageBox.information(self, "提示", "请先解析一场比赛。")
            return
        tasks = self._build_tasks(detail, detail.maps)
        if not tasks:
            QMessageBox.information(self, "提示", "该比赛暂无可下载的 demo。")
            return
        self._add_tasks(tasks)

    def on_download_checked_matches(self) -> None:
        """下载勾选（☑）的比赛（每个比赛的整场 demo）。"""
        matches = self.checked_matches()
        if not matches:
            QMessageBox.information(self, "提示", "请先在比赛列表中勾选（☑）要下载的比赛。")
            return
        self._download_matches(matches)

    def on_download_all_matches(self) -> None:
        """一键下载整个活动的全部比赛。"""
        if self.current_event is None or self.match_table.rowCount() == 0:
            QMessageBox.information(self, "提示", "请先解析一个活动。")
            return
        matches: list[Match] = []
        for row in range(self.match_table.rowCount()):
            m = self.match_table.item(row, 1).data(DATA_ROLE)
            if isinstance(m, Match):
                matches.append(m)
        self._download_matches(matches)

    def _download_matches(self, matches: list[Match]) -> None:
        """批量下载：后台逐个解析比赛详情并加入下载队列。"""
        self._batch_total = len(matches)
        self._batch_done = 0
        self.set_status(f"正在解析 {self._batch_total} 场比赛的 demo 链接…")
        for m in matches:
            cached = self.match_details.get(m.id)
            if cached is not None:
                self._on_batch_match_loaded(cached, m)
                continue
            runner = TaskRunner(self.client.get_match_detail, m.url)
            runner.signals.done.connect(
                lambda detail, m=m: self._on_batch_match_loaded(detail, m)
            )
            runner.signals.error.connect(
                lambda err, m=m: self._on_batch_match_error(m, err)
            )
            self.thread_pool.start(runner)

    def _on_batch_match_loaded(
        self, detail: MatchDetail, match: Match | None = None
    ) -> None:
        """批量下载：一场比赛解析完成，把它的全部对局加入下载队列。"""
        self.match_details[detail.match.id] = detail
        tasks = self._build_tasks(detail, detail.maps)
        self._add_tasks(tasks)
        self._batch_done += 1
        if self._batch_done >= self._batch_total:
            self.set_status("所有比赛解析完成，下载任务已加入队列。")

    def _on_batch_match_error(self, match: Match, err: str) -> None:
        """批量下载：一场比赛解析失败。"""
        self._batch_done += 1
        self.set_status(f"比赛《{match.title}》解析失败：{err.splitlines()[0]}")
        if self._batch_done >= self._batch_total:
            self.set_status("批量解析结束（部分比赛解析失败，请查看状态栏）。")

    # ==================================================================
    # 下载列表展示
    # ==================================================================
    def _on_task_added(self, task: DownloadTask) -> None:
        """新任务入队：插入一行。"""
        row = self.dl_table.rowCount()
        self.dl_table.insertRow(row)

        file_item = QTableWidgetItem(task.filename)
        file_item.setData(DATA_ROLE, task)
        file_item.setToolTip(str(task.dest_path))

        dir_item = QTableWidgetItem(str(task.dest_dir))
        dir_item.setToolTip(str(task.dest_dir))

        size_item = QTableWidgetItem("-")

        bar = QProgressBar()
        bar.setRange(0, 1000)
        bar.setValue(0)
        bar.setTextVisible(True)
        bar.setFormat("0%")

        status_item = QTableWidgetItem(task.status.label_zh)

        self.dl_table.setItem(row, 0, file_item)
        self.dl_table.setItem(row, 1, dir_item)
        self.dl_table.setItem(row, 2, size_item)
        self.dl_table.setCellWidget(row, 3, bar)
        self.dl_table.setItem(row, 4, status_item)
        self._task_rows[task.task_id] = row

    def _on_task_updated(self, task: DownloadTask) -> None:
        """任务进度/状态变化：刷新对应行。"""
        row = self._task_rows.get(task.task_id)
        if row is None or row >= self.dl_table.rowCount():
            return
        snap = task.snapshot()
        status = snap["status"]

        bar = self.dl_table.cellWidget(row, 3)
        pct = int(task.percent() * 10)  # 进度条范围 0~1000
        if isinstance(bar, QProgressBar):
            bar.setValue(pct)
            bar.setFormat(f"{pct / 10:.0f}%")

        if snap["total"] > 0:
            self.dl_table.item(row, 2).setText(
                f"{human_size(snap['downloaded'])} / {human_size(snap['total'])}"
            )
        else:
            self.dl_table.item(row, 2).setText(human_size(snap["downloaded"]))

        status_text = status.label_zh
        if status == DownloadStatus.DONE:
            # 自动解压结果合并进状态文案
            if snap["extracted"]:
                status_text = "已完成·已解压"
            elif snap["extract_error"]:
                status_text = "已完成·解压失败"
        elif status == DownloadStatus.ERROR and snap["error"]:
            status_text += f"：{snap['error'][:80]}"
        self.dl_table.item(row, 4).setText(status_text)
        tip = snap["extract_error"] or snap["error"]
        self.dl_table.item(row, 4).setToolTip(tip)

        # 任务完成时刷新比赛列表的“本地状态”标记
        if status == DownloadStatus.DONE:
            self._refresh_local_status()

    def _on_task_removed(self, task_id: str) -> None:
        """任务移除（清空已完成）：重建下载表格。"""
        self._task_rows.pop(task_id, None)
        self._rebuild_download_table()

    def _rebuild_download_table(self) -> None:
        """按管理器中的剩余任务重建下载表格。"""
        self.dl_table.setRowCount(0)
        self._task_rows.clear()
        for task in self.manager.all_tasks():
            self._on_task_added(task)

    def _on_all_finished(self) -> None:
        """队列全部处理完毕。"""
        total, _ = self.manager.task_count()
        self.set_status(f"全部下载任务已处理完毕（共 {total} 个任务）。")

    # ==================================================================
    # 下载控制
    # ==================================================================
    def on_cancel_selected(self) -> None:
        """取消下载列表中选中的任务。"""
        rows = {idx.row() for idx in self.dl_table.selectionModel().selectedRows()}
        canceled = 0
        for task_id, row in list(self._task_rows.items()):
            if row in rows:
                self.manager.cancel(task_id)
                canceled += 1
        if canceled:
            self.set_status(f"已取消 {canceled} 个任务")
        else:
            QMessageBox.information(self, "提示", "请先在下载列表中选中要取消的任务。")

    def on_clear_finished(self) -> None:
        """清空已完成/失败/已取消的任务行。"""
        removed = self.manager.remove_finished()
        if removed:
            self.set_status(f"已清理 {removed} 个已结束的任务")
        else:
            self.set_status("没有可清理的已结束任务")

    def on_concurrency_changed(self, value: int) -> None:
        """并发数变化：即时生效并保存设置。"""
        self.manager.set_concurrency(value)
        self.config.concurrent = value
        self.config.save()

    def on_open_save_dir(self) -> None:
        """打开保存目录（不存在则创建）。"""
        try:
            self.config.save_dir.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            QMessageBox.warning(self, "提示", f"无法创建目录：{exc}")
            return
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(self.config.save_dir)))

    # ==================================================================
    # 其他
    # ==================================================================
    def open_settings(self) -> None:
        """打开设置对话框。"""
        dialog = SettingsDialog(self.config, self)
        if dialog.exec():
            # 代理/UA/网络引擎变化后重建网络客户端
            self.client.rebuild()
            self.manager.set_concurrency(self.config.concurrent)
            self.manager.set_auto_extract(self.config.auto_extract)
            self.concurrent_spin.setValue(self.config.concurrent)
            self._refresh_local_status()
            self.set_status(
                f"设置已保存（当前网络引擎：{self.client.backend_label}）。"
            )

    def show_about(self) -> None:
        """关于对话框。"""
        QMessageBox.about(
            self,
            "关于 HLTV Demo 下载器",
            "<h3>HLTV Demo 下载器</h3>"
            "<p>从 hltv.org 解析比赛并批量下载 CS2 demo 文件。</p>"
            "<p>用法：<br>"
            "1. 粘贴活动链接 → 解析活动；<br>"
            "2. 勾选比赛（或双击查看对局）；<br>"
            "3. 勾选对局 → 下载；也可一键下载整场活动。</p>"
            "<p>支持代理、并发下载、暂停/继续、断点续传。</p>"
            "<p style='color:#888'>请遵守 hltv.org 服务条款，demo 仅供学习研究使用。</p>",
        )

    def on_parse_error(self, err: str) -> None:
        """后台解析失败：恢复按钮并提示。"""
        self.parse_event_btn.setEnabled(True)
        first_line = err.strip().splitlines()[0] if err.strip() else "未知错误"
        self.set_status(f"解析失败：{first_line}")
        QMessageBox.warning(self, "解析失败", first_line)

    def on_download_double_clicked(self, item) -> None:
        """双击下载行：打开文件所在目录。"""
        row = item.row()
        task = self.dl_table.item(row, 0).data(DATA_ROLE)
        if isinstance(task, DownloadTask) and task.dest_dir.exists():
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(task.dest_dir)))

    def set_status(self, text: str, timeout_ms: int = 8000) -> None:
        """状态栏提示。"""
        self.status_bar.showMessage(text, timeout_ms)
        QApplication.processEvents()  # 及时刷新，避免看起来卡顿

    def closeEvent(self, event) -> None:
        """退出前停止下载线程、关闭网络连接与浏览器进程。"""
        self.manager.stop()
        self.client.close()
        # 关闭可能残留的 Playwright 浏览器进程
        try:
            from ..browser import close_browser

            close_browser()
        except Exception:
            pass
        super().closeEvent(event)
