"""① 比赛下载页：活动链接解析、比赛列表、批量下载入口。

只负责“活动 -> 比赛列表”这一件事；比赛详情在「对局详情」页展示。
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from PySide6.QtCore import Qt
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import (
    QAbstractItemView,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)
from qfluentwidgets import (
    BodyLabel,
    CardWidget,
    EditableComboBox,
    FluentIcon,
    IndeterminateProgressBar,
    PrimaryPushButton,
    PushButton,
    RoundMenu,
    StrongBodyLabel,
    SubtitleLabel,
    TableWidget,
)

from ...models import Champion, Event, Match

if TYPE_CHECKING:
    from ..main_window import MainWindow

DATA_ROLE = Qt.ItemDataRole.UserRole

# 列顺序
COL_CHECK, COL_NAME, COL_DATE, COL_BO, COL_SCORE, COL_LOCAL = range(6)


class MatchesPage(QWidget):
    """比赛下载页。"""

    def __init__(self, win: "MainWindow", parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.win = win
        self.setObjectName("matchesPage")

        self._match_rows: dict[int, int] = {}   # match_id -> 行号

        self._build_ui()

    # ------------------------------------------------------------------
    # 界面构建
    # ------------------------------------------------------------------
    def _build_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 16, 24, 24)
        layout.setSpacing(12)

        # 标题
        title_row = QHBoxLayout()
        title_row.addWidget(SubtitleLabel("比赛下载"))
        title_row.addStretch(1)
        title_row.addWidget(BodyLabel("提示：勾选（☑）用于批量下载；单击行选中用于查看详情"))
        layout.addLayout(title_row)

        # 活动链接输入行
        url_row = QHBoxLayout()
        self.event_combo = EditableComboBox()
        self.event_combo.setMinimumWidth(560)
        self.event_combo.setPlaceholderText(
            "活动链接，如 https://www.hltv.org/events/8301/iem-cologne-major-2026（也支持直接填活动ID）"
        )
        self.parse_btn = PrimaryPushButton(FluentIcon.ROBOT, "解析活动")
        self.parse_btn.clicked.connect(lambda: self.win.parse_event())
        url_row.addWidget(self.event_combo, 1)
        url_row.addWidget(self.parse_btn)
        layout.addLayout(url_row)

        # 不确定进度条：解析活动时显示
        self.progress_bar = IndeterminateProgressBar(self)
        self.progress_bar.setVisible(False)
        layout.addWidget(self.progress_bar)

        # 当前活动标题（解析成功后显示）
        self.event_label = SubtitleLabel("")
        self.event_label.setVisible(False)
        layout.addWidget(self.event_label)

        # 比赛列表（所有列可自由拖动调整宽度）
        self.match_table = TableWidget(self)
        self.match_table.setColumnCount(6)
        self.match_table.setHorizontalHeaderLabels(
            ["选择", "比赛", "日期", "赛制", "比分", "本地状态"]
        )
        header = self.match_table.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        header.setStretchLastSection(False)
        for col, width in ((COL_CHECK, 60), (COL_NAME, 280), (COL_DATE, 130),
                           (COL_BO, 70), (COL_SCORE, 90), (COL_LOCAL, 110)):
            self.match_table.setColumnWidth(col, width)
        self.match_table.setSelectionBehavior(
            QAbstractItemView.SelectionBehavior.SelectRows
        )
        self.match_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.match_table.setAlternatingRowColors(True)
        self.match_table.verticalHeader().setVisible(False)
        self.match_table.setBorderVisible(False)
        self.match_table.itemDoubleClicked.connect(self._on_row_double_clicked)
        self.match_table.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.match_table.customContextMenuRequested.connect(self._on_context_menu)

        # 右侧：冠军队伍信息面板（解析活动后显示）
        content_row = QHBoxLayout()
        content_row.addWidget(self.match_table, 1)
        self.champion_panel = ChampionPanel()
        self.champion_panel.setVisible(False)
        content_row.addWidget(self.champion_panel)
        layout.addLayout(content_row, 1)

        # 操作按钮
        btn_row = QHBoxLayout()
        self.view_btn = PushButton(FluentIcon.SEARCH, "查看选中比赛")
        self.view_btn.setToolTip("解析列表中当前选中的（高亮）那场比赛，并跳转到「对局详情」")
        self.view_btn.clicked.connect(lambda: self.win.view_selected_match())
        self.dl_checked_btn = PushButton(FluentIcon.DOWNLOAD, "下载已勾选比赛")
        self.dl_checked_btn.setToolTip("解析勾选（☑）的每一场比赛并下载其整场 demo")
        self.dl_checked_btn.clicked.connect(lambda: self.win.download_checked_matches())
        self.dl_all_btn = PushButton(FluentIcon.CLOUD, "下载活动全部比赛")
        self.dl_all_btn.clicked.connect(lambda: self.win.download_all_matches())
        btn_row.addStretch(1)
        btn_row.addWidget(self.view_btn)
        btn_row.addWidget(self.dl_checked_btn)
        btn_row.addWidget(self.dl_all_btn)
        layout.addLayout(btn_row)

    # ------------------------------------------------------------------
    # 数据展示
    # ------------------------------------------------------------------
    def show_parsing(self, visible: bool) -> None:
        """显示/隐藏解析中的不确定进度条，并联动解析按钮。"""
        self.progress_bar.setVisible(visible)
        self.parse_btn.setEnabled(not visible)

    def set_event(self, event: Event) -> None:
        """解析成功后显示活动标题。"""
        self.event_label.setText(f"活动：{event.name}（ID {event.id}）")
        self.event_label.setVisible(True)

    def set_champion(self, champion: Champion | None) -> None:
        """显示冠军队伍信息面板（解析不到则隐藏）。"""
        self.champion_panel.set_champion(champion)
        if champion:
            self.win.load_champion_logo(champion)

    def set_champion_logo(self, data: bytes) -> None:
        """后台下载到的队伍徽标。"""
        self.champion_panel.set_champion_logo(data)

    def set_matches(self, matches: list[Match]) -> None:
        """填充比赛列表并刷新本地状态。"""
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
            local = QTableWidgetItem("")
            for col, item in enumerate((check, name, date, bo, score, local)):
                self.match_table.setItem(i, col, item)
            self._match_rows[m.id] = i
        self.refresh_local_status()

    def set_event_name(self, name: str) -> None:
        """把活动名显示到标题区（供状态提示）。"""
        self.setToolTip(name)

    def refresh_local_status(self) -> None:
        """检查每场比赛的下载目录，更新“本地状态”列。"""
        for row in range(self.match_table.rowCount()):
            match = self.match_table.item(row, COL_NAME).data(DATA_ROLE)
            if not isinstance(match, Match):
                continue
            existing = self.win.find_existing_match_dir(match)
            item = self.match_table.item(row, COL_LOCAL)
            item.setText("✔ 已下载" if existing else "")
            item.setToolTip(str(existing) if existing else "")

    # ------------------------------------------------------------------
    # 交互
    # ------------------------------------------------------------------
    def checked_matches(self) -> list[Match]:
        """勾选（☑）的所有比赛。"""
        out: list[Match] = []
        for row in range(self.match_table.rowCount()):
            item = self.match_table.item(row, COL_CHECK)
            if item is not None and item.checkState() == Qt.CheckState.Checked:
                match = self.match_table.item(row, COL_NAME).data(DATA_ROLE)
                if isinstance(match, Match):
                    out.append(match)
        return out

    def selected_matches(self) -> list[Match]:
        """当前选中（高亮行）的比赛。"""
        out: list[Match] = []
        for index in self.match_table.selectionModel().selectedRows():
            match = self.match_table.item(index.row(), COL_NAME).data(DATA_ROLE)
            if isinstance(match, Match):
                out.append(match)
        return out

    def _on_row_double_clicked(self, item) -> None:
        """双击比赛行 -> 查看该比赛对局（自动跳转）。"""
        match = self.match_table.item(item.row(), COL_NAME).data(DATA_ROLE)
        if isinstance(match, Match):
            self.win.view_match(match)

    def _on_context_menu(self, pos) -> None:
        """右键菜单。"""
        row = self.match_table.indexAt(pos).row()
        if row < 0:
            return
        match = self.match_table.item(row, COL_NAME).data(DATA_ROLE)
        if not isinstance(match, Match):
            return
        menu = self._build_context_menu(match)
        menu.exec(self.match_table.viewport().mapToGlobal(pos))

    def _build_context_menu(self, match: Match) -> RoundMenu:
        """构建比赛右键菜单（与弹出分离，便于测试）。"""
        from qfluentwidgets import Action

        menu = RoundMenu("", self)  # RoundMenu(title, parent)

        def add(text: str, icon, slot, enabled: bool = True):
            act = Action(icon, text, self)
            act.triggered.connect(slot)
            act.setEnabled(enabled)
            menu.addAction(act)
            return act

        add("查看比赛详情", FluentIcon.SEARCH, lambda: self.win.view_match(match))
        add("下载整场 Demo", FluentIcon.DOWNLOAD, lambda: self.win.download_matches([match]))
        menu.addSeparator()
        add("复制比赛链接", FluentIcon.LINK, lambda: self.win.copy_text(match.url))
        checked = self._is_checked(match)
        add(
            "取消勾选" if checked else "勾选该比赛",
            FluentIcon.CANCEL if checked else FluentIcon.ACCEPT,
            lambda: self._toggle_check_by_match(match),
        )
        menu.addSeparator()
        add(
            "打开下载目录",
            FluentIcon.FOLDER,
            lambda: self.win.open_match_dir(match),
            enabled=self.win.find_existing_match_dir(match) is not None,
        )
        return menu

    def _is_checked(self, match: Match) -> bool:
        for row in range(self.match_table.rowCount()):
            if self.match_table.item(row, COL_NAME).data(DATA_ROLE) is match:
                return (
                    self.match_table.item(row, COL_CHECK).checkState()
                    == Qt.CheckState.Checked
                )
        return False

    def _toggle_check_by_match(self, match: Match) -> None:
        for row in range(self.match_table.rowCount()):
            if self.match_table.item(row, COL_NAME).data(DATA_ROLE) is match:
                self._toggle_check(row)
                break

    def _toggle_check(self, row: int) -> None:
        item = self.match_table.item(row, COL_CHECK)
        item.setCheckState(
            Qt.CheckState.Unchecked
            if item.checkState() == Qt.CheckState.Checked
            else Qt.CheckState.Checked
        )


class ChampionPanel(CardWidget):
    """冠军队伍信息面板：徽标 + 队伍名 + 五名选手代号。"""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setFixedWidth(240)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 16, 20, 16)
        layout.setSpacing(10)
        layout.setAlignment(Qt.AlignmentFlag.AlignTop)

        layout.addWidget(SubtitleLabel("冠军队伍"), alignment=Qt.AlignmentFlag.AlignCenter)

        # 队伍徽标（72x72，加载失败时显示占位）
        self.logo_label = QLabel()
        self.logo_label.setFixedSize(72, 72)
        self.logo_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.logo_label.setStyleSheet(
            "border: 1px dashed rgba(127,127,127,0.6); border-radius: 8px; font-size: 26px;"
        )
        self.logo_label.setText("🏆")
        layout.addWidget(self.logo_label, alignment=Qt.AlignmentFlag.AlignCenter)

        self.name_label = StrongBodyLabel("")
        self.name_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(self.name_label)

        self.players_label = BodyLabel("")
        self.players_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(self.players_label)
        layout.addStretch(1)

    def set_champion(self, champion: Champion | None) -> None:
        """填充冠军信息；None 时隐藏面板。"""
        if champion is None:
            self.setVisible(False)
            return
        self.name_label.setText(champion.team_name)
        self.players_label.setText("\n".join(champion.players))
        self.logo_label.setPixmap(QPixmap())  # 清空旧徽标
        self.logo_label.setText("🏆")
        self.setVisible(True)

    def set_champion_logo(self, data: bytes) -> None:
        """设置队伍徽标（后台线程下载完成后调用）。"""
        if not data:
            return
        pixmap = QPixmap()
        if pixmap.loadFromData(data):
            scaled = pixmap.scaled(
                64,
                64,
                Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.SmoothTransformation,
            )
            self.logo_label.setPixmap(scaled)
            self.logo_label.setText("")
