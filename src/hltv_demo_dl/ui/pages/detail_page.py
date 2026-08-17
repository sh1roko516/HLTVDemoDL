"""② 对局详情页：比赛链接解析、各对局展示、下载整场 demo。"""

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
    FluentIcon,
    IndeterminateProgressBar,
    LineEdit,
    PrimaryPushButton,
    SubtitleLabel,
    TableWidget,
)

from ...models import MapGame, MatchDetail

if TYPE_CHECKING:
    from ..main_window import MainWindow

DATA_ROLE = Qt.ItemDataRole.UserRole

# 列顺序
COL_MAP, COL_SCORE, COL_DEMO = range(3)


class DetailPage(QWidget):
    """对局详情页。"""

    def __init__(self, win: "MainWindow", parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.win = win
        self.setObjectName("detailPage")

        self._current: MatchDetail | None = None

        self._build_ui()

    def _build_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 16, 24, 24)
        layout.setSpacing(12)

        layout.addWidget(SubtitleLabel("对局详情"))

        # 比赛链接输入行
        url_row = QHBoxLayout()
        self.match_url_edit = LineEdit()
        self.match_url_edit.setPlaceholderText(
            "比赛链接，如 https://www.hltv.org/matches/2395002/furia-vs-falcons-iem-cologne-major-2026"
        )
        self.parse_btn = PrimaryPushButton(FluentIcon.SEARCH, "解析比赛")
        self.parse_btn.clicked.connect(lambda: self._on_parse_url())
        url_row.addWidget(self.match_url_edit, 1)
        url_row.addWidget(self.parse_btn)
        layout.addLayout(url_row)

        # 不确定进度条：解析比赛时显示
        self.progress_bar = IndeterminateProgressBar(self)
        self.progress_bar.setVisible(False)
        layout.addWidget(self.progress_bar)

        # 比赛标题
        self.title_label = SubtitleLabel("（尚未加载比赛）")
        layout.addWidget(self.title_label)

        # 对局列表（仅展示地图/比分；HLTV 每场只有 1 个整场 demo）
        self.map_table = TableWidget(self)
        self.map_table.setColumnCount(3)
        self.map_table.setHorizontalHeaderLabels(["地图", "比分", "Demo"])
        header = self.map_table.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        header.setStretchLastSection(False)
        for col, width in ((COL_MAP, 200), (COL_SCORE, 100), (COL_DEMO, 300)):
            self.map_table.setColumnWidth(col, width)
        self.map_table.setSelectionBehavior(
            QAbstractItemView.SelectionBehavior.SelectRows
        )
        self.map_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.map_table.setAlternatingRowColors(True)
        self.map_table.verticalHeader().setVisible(False)
        self.map_table.setBorderVisible(False)
        layout.addWidget(self.map_table, 1)

        # 操作按钮
        btn_row = QHBoxLayout()
        self.dl_btn = PrimaryPushButton(FluentIcon.DOWNLOAD, "下载整场 Demo")
        self.dl_btn.setToolTip("HLTV 每场比赛只提供 1 个整场 demo 文件（含全部已打地图）")
        self.dl_btn.clicked.connect(lambda: self.win.download_match_demo())
        btn_row.addStretch(1)
        btn_row.addWidget(self.dl_btn)
        layout.addLayout(btn_row)

    # ------------------------------------------------------------------
    # 数据展示
    # ------------------------------------------------------------------
    def show_parsing(self, visible: bool) -> None:
        """显示/隐藏解析中的不确定进度条，并联动解析按钮。"""
        self.progress_bar.setVisible(visible)
        self.parse_btn.setEnabled(not visible)

    def show_detail(self, detail: MatchDetail) -> None:
        """展示比赛详情。"""
        self._current = detail
        match = detail.match
        title = match.title
        if match.event_name:
            title += f"   ——   {match.event_name}"
        self.title_label.setText(title)
        self.match_url_edit.setText(match.url)

        self.map_table.setRowCount(0)
        self.map_table.setRowCount(len(detail.maps))
        for i, mp in enumerate(detail.maps):
            name = QTableWidgetItem(mp.name)
            name.setData(DATA_ROLE, mp)
            score_text = (
                f"{mp.score_a} : {mp.score_b}".strip(" :") if mp.score_a else "-"
            )
            score = QTableWidgetItem(score_text)
            demo_text = (
                "、".join(d.label for d in mp.demos) if mp.demos else "（无 demo）"
            )
            demo = QTableWidgetItem(demo_text)
            for col, item in enumerate((name, score, demo)):
                self.map_table.setItem(i, col, item)

    @property
    def current_detail(self) -> MatchDetail | None:
        return self._current

    def _on_parse_url(self) -> None:
        url = self.match_url_edit.text().strip()
        if not url:
            self.win.show_warning("请先输入比赛链接。")
            return
        self.win.load_match_url(url)
