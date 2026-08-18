"""UI 测试：Fluent 主窗口（导航分页）、列表逻辑、任务构建、设置页。"""

from __future__ import annotations

from pathlib import Path

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication

from hltv_demo_dl.config import AppConfig
from hltv_demo_dl.models import Champion, DemoLink, Event, MapGame, Match, MatchDetail
from hltv_demo_dl.ui.main_window import MainWindow

DATA_ROLE = Qt.ItemDataRole.UserRole


def _make_config(tmp_path: Path) -> AppConfig:
    cfg = AppConfig(path=tmp_path / "config.json")
    cfg.save_dir = tmp_path / "downloads"
    cfg.proxy = ""
    cfg.concurrent = 3
    cfg.auto_start = False  # 测试中不自动起下载线程
    cfg.theme = "light"
    return cfg


def _make_event() -> Event:
    return Event(id=8301, name="IEM Cologne Major 2026", url="")


def _make_matches() -> list[Match]:
    return [
        Match(
            id=2395002,
            url="https://www.hltv.org/matches/2395002/furia-vs-falcons",
            team_a="FURIA",
            team_b="Falcons",
            date_str="2025-12-15",
            bo="BO3",
            score="2 - 1",
            event_id=8301,
            event_name="IEM Cologne Major 2026",
        ),
        Match(
            id=2395100,
            url="https://www.hltv.org/matches/2395100/vitality-vs-navi",
            team_a="Vitality",
            team_b="Natus Vincere",
            date_str="2025-12-15",
            bo="BO3",
            score="0 - 2",
            event_id=8301,
            event_name="IEM Cologne Major 2026",
        ),
    ]


def _make_match_detail() -> MatchDetail:
    match = Match(
        id=2395002,
        url="https://www.hltv.org/matches/2395002/furia-vs-falcons",
        team_a="FURIA",
        team_b="Falcons",
        event_name="IEM Cologne Major 2026",
    )
    maps = [
        MapGame(
            number=1,
            name="Inferno",
            score_a="13",
            score_b="9",
            demos=[DemoLink(url="https://www.hltv.org/download/demo/1001/1", label="Demo")],
        ),
        MapGame(
            number=2,
            name="Mirage",
            score_a="11",
            score_b="13",
            demos=[DemoLink(url="https://www.hltv.org/download/demo/1002/1", label="Demo")],
        ),
    ]
    return MatchDetail(match=match, maps=maps)


class TestFluentWindow:
    def test_construct(self, qapp, tmp_path):
        win = MainWindow(_make_config(tmp_path))
        assert win.windowTitle() == "HLTV Demo 下载器"
        # 四个分页都注册到导航
        assert win.stackedWidget.count() == 4
        assert win.matches_page.match_table.columnCount() == 6
        assert win.detail_page.map_table.columnCount() == 3
        assert win.downloads_page.dl_table.columnCount() == 5

    def test_fill_matches_and_checked(self, qapp, tmp_path):
        win = MainWindow(_make_config(tmp_path))
        win.current_event = _make_event()
        win.matches_page.set_matches(_make_matches())
        assert win.matches_page.match_table.rowCount() == 2
        assert win.matches_page.checked_matches() == []
        win.matches_page.match_table.item(0, 0).setCheckState(Qt.CheckState.Checked)
        checked = win.matches_page.checked_matches()
        assert len(checked) == 1 and checked[0].id == 2395002

    def test_selected_matches_uses_row_selection(self, qapp, tmp_path):
        win = MainWindow(_make_config(tmp_path))
        win.current_event = _make_event()
        win.matches_page.set_matches(_make_matches())
        win.matches_page.match_table.item(0, 0).setCheckState(Qt.CheckState.Checked)
        assert win.matches_page.selected_matches() == []
        win.matches_page.match_table.selectRow(1)
        selected = win.matches_page.selected_matches()
        assert len(selected) == 1 and selected[0].id == 2395100

    def test_show_match_detail(self, qapp, tmp_path):
        from PySide6.QtTest import QTest

        win = MainWindow(_make_config(tmp_path))
        win.show()
        win._show_detail(_make_match_detail())
        QTest.qWait(500)  # 页面切换带动画，等待其完成
        assert win.detail_page.map_table.rowCount() == 2
        assert win.detail_page.map_table.item(0, 0).text() == "Inferno"
        assert win.stackedWidget.currentWidget() is win.detail_page
        win.close()

    def test_build_tasks_directory_structure(self, qapp, tmp_path):
        win = MainWindow(_make_config(tmp_path))
        win.current_event = _make_event()
        detail = _make_match_detail()
        tasks = win.build_tasks(detail, detail.maps)
        assert len(tasks) == 2
        for task in tasks:
            rel = task.dest_path.relative_to(tmp_path / "downloads")
            parts = rel.parts
            assert parts[0] == "IEM Cologne Major 2026"
            assert parts[1] == "FURIA vs Falcons"
            assert parts[2].endswith(".dem.gz")
        assert tasks[0].filename == "01-Inferno.dem.gz"
        assert tasks[1].filename == "02-Mirage.dem.gz"

    def test_build_tasks_dedupe_match_demo(self, qapp, tmp_path):
        win = MainWindow(_make_config(tmp_path))
        win.current_event = _make_event()
        shared = DemoLink(
            url="https://www.hltv.org/download/demo/109068",
            label="全场录像",
            demo_id="109068",
        )
        detail = MatchDetail(
            match=_make_match_detail().match,
            maps=[
                MapGame(number=1, name="Mirage", demos=[shared]),
                MapGame(number=2, name="Anubis", demos=[shared]),
            ],
        )
        tasks = win.build_tasks(detail, detail.maps)
        assert len(tasks) == 1
        assert tasks[0].filename == "FURIA vs Falcons.rar"

    def test_add_tasks_updates_download_table(self, qapp, tmp_path):
        win = MainWindow(_make_config(tmp_path))
        win.current_event = _make_event()
        tasks = win.build_tasks(_make_match_detail(), _make_match_detail().maps)
        win.add_tasks(tasks)
        assert win.downloads_page.dl_table.rowCount() == 2
        assert win.downloads_page.dl_table.item(0, 0).text() == "01-Inferno.dem.gz"

    def test_download_match_demo_requires_match(self, qapp, tmp_path):
        win = MainWindow(_make_config(tmp_path))
        win.download_match_demo()  # 未解析比赛：应弹提示且不崩溃

    def test_download_match_demo_creates_single_task(self, qapp, tmp_path):
        win = MainWindow(_make_config(tmp_path))
        win.current_event = _make_event()
        shared = DemoLink(
            url="https://www.hltv.org/download/demo/109068",
            label="全场录像",
            demo_id="109068",
        )
        detail = MatchDetail(
            match=_make_match_detail().match,
            maps=[
                MapGame(number=1, name="Mirage", demos=[shared]),
                MapGame(number=2, name="Anubis", demos=[shared]),
            ],
        )
        win._show_detail(detail)
        win.download_match_demo()
        assert win.downloads_page.dl_table.rowCount() == 1
        assert win.downloads_page.dl_table.item(0, 0).text() == "FURIA vs Falcons.rar"

    def test_local_status_column(self, qapp, tmp_path):
        win = MainWindow(_make_config(tmp_path))
        win.current_event = _make_event()
        matches = _make_matches()
        win.matches_page.set_matches(matches)
        assert win.matches_page.match_table.item(0, 5).text() == ""
        match_dir = (
            win.config.save_dir / "IEM Cologne Major 2026" / matches[0].title
        )
        match_dir.mkdir(parents=True)
        (match_dir / "demo.rar").write_bytes(b"x")
        win.matches_page.refresh_local_status()
        assert win.matches_page.match_table.item(0, 5).text() == "✔ 已下载"
        assert win.matches_page.match_table.item(1, 5).text() == ""

    def test_local_status_slug_fallback(self, qapp, tmp_path):
        win = MainWindow(_make_config(tmp_path))
        win.current_event = _make_event()
        match = Match(
            id=2395002,
            url="https://www.hltv.org/matches/2395002/furia-vs-falcons-iem-cologne-major-2026",
            team_a="FURIA",
            team_b="Falcons",
            event_id=8301,
            event_name="IEM Cologne Major 2026",
        )
        win.matches_page.set_matches([match])
        slug_dir = (
            win.config.save_dir
            / "IEM Cologne Major 2026"
            / "furia-vs-falcons-iem-cologne-major-2026"
        )
        slug_dir.mkdir(parents=True)
        (slug_dir / "old.rar").write_bytes(b"x")
        win.matches_page.refresh_local_status()
        assert win.matches_page.match_table.item(0, 5).text() == "✔ 已下载"

    def test_event_title_label(self, qapp, tmp_path):
        """解析活动成功后，页面显示活动标题。"""
        win = MainWindow(_make_config(tmp_path))
        # 初始隐藏
        assert win.matches_page.event_label.isHidden()
        win.current_event = _make_event()
        win.matches_page.set_event(_make_event())
        assert not win.matches_page.event_label.isHidden()
        assert "IEM Cologne Major 2026" in win.matches_page.event_label.text()
        assert "8301" in win.matches_page.event_label.text()

    def test_champion_panel(self, qapp, tmp_path):
        """解析活动后右侧显示冠军队伍：队名 + 五名选手代号。"""
        win = MainWindow(_make_config(tmp_path))
        # 初始隐藏
        assert win.matches_page.champion_panel.isHidden()
        # 设置冠军（无徽标 URL，避免触发网络）
        champ = Champion(
            team_name="Falcons",
            team_url="https://www.hltv.org/team/11283/falcons",
            players=["karrigan", "NiKo", "TeSeS", "m0NESY", "kyousuke"],
        )
        win.matches_page.set_champion(champ)
        assert not win.matches_page.champion_panel.isHidden()
        assert "Falcons" in win.matches_page.champion_panel.name_label.text()
        players_text = win.matches_page.champion_panel.players_label.text()
        for nick in ("karrigan", "NiKo", "TeSeS", "m0NESY", "kyousuke"):
            assert nick in players_text
        # 无冠军时隐藏
        win.matches_page.set_champion(None)
        assert win.matches_page.champion_panel.isHidden()

    def test_champion_logo_white_removal(self, qapp, tmp_path):
        """徽标抠白：白底变透明，深色元素保留。"""
        from PySide6.QtGui import QColor, QImage

        from hltv_demo_dl.ui.pages.matches_page import (
            _has_white_background,
            _remove_white_background,
        )

        # 白底图 + 一个黑色像素
        img = QImage(8, 8, QImage.Format.Format_RGB32)
        img.fill(QColor("white"))
        img.setPixelColor(4, 4, QColor("black"))
        assert _has_white_background(img)
        out = _remove_white_background(img)
        assert out.pixelColor(0, 0).alpha() == 0       # 角落白色 -> 透明
        assert out.pixelColor(4, 4).alpha() == 255     # 黑色元素保留

        # 透明背景 + 白色元素：不应误判为白底（防止误抠）
        img2 = QImage(8, 8, QImage.Format.Format_ARGB32)
        img2.fill(QColor(0, 0, 0, 0))
        img2.setPixelColor(4, 4, QColor("white"))
        assert not _has_white_background(img2)

    def test_champion_logo_scales_with_panel(self, qapp, tmp_path):
        """徽标大小随栏位（面板）宽度变化。"""
        from PySide6.QtCore import QBuffer, QByteArray, QIODevice
        from PySide6.QtGui import QColor, QImage

        win = MainWindow(_make_config(tmp_path))
        panel = win.matches_page.champion_panel

        img = QImage(64, 64, QImage.Format.Format_RGB32)
        img.fill(QColor("red"))
        ba = QByteArray()
        buf = QBuffer(ba)
        buf.open(QIODevice.OpenModeFlag.WriteOnly)
        img.save(buf, "PNG")
        panel.set_champion_logo(bytes(ba))
        assert panel._logo_image is not None
        assert not panel.logo_label.pixmap().isNull()
        # 展示尺寸随面板宽度变化（面板可拖动 200~360 宽）
        # 未显示的面板 resize 事件会延迟派发，这里显式应用一次
        panel.resize(240, 300)
        panel._apply_logo_size()
        size = panel._logo_display_size()
        assert size == 132  # 240 * 0.55
        assert panel.logo_label.pixmap().width() == size - 8
        panel.resize(360, 300)
        panel._apply_logo_size()
        assert panel._logo_display_size() > size  # 面板变宽 -> 徽标变大
        assert panel.logo_label.pixmap().width() == panel._logo_display_size() - 8

    def test_copy_text(self, qapp, tmp_path):
        win = MainWindow(_make_config(tmp_path))
        win.copy_text("https://example.com/x")
        assert QApplication.clipboard().text() == "https://example.com/x"

    def test_view_selected_match_navigates(self, qapp, tmp_path):
        """点「查看选中比赛」应自动跳转到对局详情页。"""
        from PySide6.QtTest import QTest

        win = MainWindow(_make_config(tmp_path))
        win.show()
        win.current_event = _make_event()
        matches = _make_matches()
        win.matches_page.set_matches(matches)
        win.match_details[matches[0].id] = _make_match_detail()  # 命中缓存，避免网络
        win.matches_page.match_table.selectRow(0)
        win.view_selected_match()
        QTest.qWait(500)
        assert win.stackedWidget.currentWidget() is win.detail_page
        win.close()

    def test_download_checked_navigates(self, qapp, tmp_path):
        """点「下载已勾选比赛」应自动跳转到下载队列页。"""
        from PySide6.QtTest import QTest

        win = MainWindow(_make_config(tmp_path))
        win.show()
        win.current_event = _make_event()
        matches = _make_matches()
        win.matches_page.set_matches(matches)
        win.match_details[matches[0].id] = _make_match_detail()  # 命中缓存，避免网络
        win.matches_page.match_table.item(0, 0).setCheckState(Qt.CheckState.Checked)
        win.download_checked_matches()
        QTest.qWait(500)
        assert win.stackedWidget.currentWidget() is win.downloads_page
        assert win.downloads_page.dl_table.rowCount() >= 1
        win.close()

    def test_parsing_progress_bar(self, qapp, tmp_path):
        """解析活动/比赛时页面显示不确定进度条，完成后隐藏。"""
        win = MainWindow(_make_config(tmp_path))
        win.show()
        # 比赛下载页
        win.matches_page.show_parsing(True)
        assert not win.matches_page.progress_bar.isHidden()
        assert not win.matches_page.parse_btn.isEnabled()
        win.matches_page.show_parsing(False)
        assert win.matches_page.progress_bar.isHidden()
        assert win.matches_page.parse_btn.isEnabled()
        # 对局详情页
        win.detail_page.show_parsing(True)
        assert not win.detail_page.progress_bar.isHidden()
        win.detail_page.show_parsing(False)
        assert win.detail_page.progress_bar.isHidden()
        win.close()

    def test_build_context_menu(self, qapp, tmp_path):
        """回归：右键菜单用 RoundMenu 构建，动作齐全。"""
        win = MainWindow(_make_config(tmp_path))
        win.current_event = _make_event()
        matches = _make_matches()
        win.matches_page.set_matches(matches)
        menu = win.matches_page._build_context_menu(matches[0])
        texts = [a.text() for a in menu.actions() if a.text()]
        for expected in ("查看比赛详情", "下载整场 Demo", "复制比赛链接",
                         "勾选该比赛", "打开下载目录"):
            assert expected in texts, f"缺少菜单项：{expected}"
        act_dir = next(a for a in menu.actions() if a.text() == "打开下载目录")
        assert not act_dir.isEnabled()  # 未下载时不可用

    def test_context_menu_view_navigates(self, qapp, tmp_path):
        """右键菜单「查看比赛详情」也应自动跳转到对局详情页。"""
        from PySide6.QtTest import QTest

        win = MainWindow(_make_config(tmp_path))
        win.show()
        win.current_event = _make_event()
        matches = _make_matches()
        win.matches_page.set_matches(matches)
        win.match_details[matches[0].id] = _make_match_detail()  # 命中缓存，避免网络
        menu = win.matches_page._build_context_menu(matches[0])
        act_view = next(a for a in menu.actions() if a.text() == "查看比赛详情")
        act_view.trigger()
        QTest.qWait(500)
        assert win.stackedWidget.currentWidget() is win.detail_page
        win.close()

    def test_table_columns_interactive(self, qapp, tmp_path):
        """各表格列应为 Interactive 模式，可自由拖动调整宽度。"""
        from PySide6.QtWidgets import QHeaderView

        win = MainWindow(_make_config(tmp_path))
        for table in (
            win.matches_page.match_table,
            win.detail_page.map_table,
            win.downloads_page.dl_table,
        ):
            header = table.horizontalHeader()
            for col in range(table.columnCount()):
                assert header.sectionResizeMode(col) == QHeaderView.ResizeMode.Interactive
                assert not header.stretchLastSection()

    def test_build_download_context_menu(self, qapp, tmp_path):
        win = MainWindow(_make_config(tmp_path))
        win.current_event = _make_event()
        detail = _make_match_detail()
        tasks = win.build_tasks(detail, detail.maps)
        win.add_tasks(tasks)
        menu = win.downloads_page._build_context_menu(tasks[0])
        texts = [a.text() for a in menu.actions() if a.text()]
        for expected in ("取消任务", "打开所在目录", "打开文件",
                         "复制文件路径", "复制下载链接"):
            assert expected in texts
        act_cancel = next(a for a in menu.actions() if a.text() == "取消任务")
        assert act_cancel.isEnabled()  # 排队中可取消

    def test_toggle_check(self, qapp, tmp_path):
        win = MainWindow(_make_config(tmp_path))
        win.current_event = _make_event()
        win.matches_page.set_matches(_make_matches())
        win.matches_page._toggle_check(0)
        assert win.matches_page.match_table.item(0, 0).checkState() == Qt.CheckState.Checked
        win.matches_page._toggle_check(0)
        assert win.matches_page.match_table.item(0, 0).checkState() == Qt.CheckState.Unchecked

    def test_settings_page_load_and_save(self, qapp, tmp_path):
        cfg = _make_config(tmp_path)
        win = MainWindow(cfg)
        page = win.settings_page
        # 初始加载
        assert page.save_dir_edit.text() == str(cfg.save_dir)
        # 修改并保存
        page.proxy_edit.setText("http://127.0.0.1:7890")
        page.concurrent_spin.setValue(5)
        page._on_save()
        assert cfg.proxy == "http://127.0.0.1:7890"
        assert cfg.concurrent == 5
        assert win.manager.concurrency == 5


class TestTaskRunner:
    """后台任务辅助的回归测试。"""

    def test_fn_without_progress_param(self, qapp):
        from hltv_demo_dl.ui.workers import TaskRunner

        calls: list[str] = []

        def fetch_match(url: str, extra: str = "") -> str:
            calls.append(url)
            return url

        runner = TaskRunner(fetch_match, "https://www.hltv.org/matches/1/x")
        runner.run()
        assert calls == ["https://www.hltv.org/matches/1/x"]

    def test_fn_with_progress_param(self, qapp):
        from hltv_demo_dl.ui.workers import TaskRunner

        received = {}

        def fetch(url: str, progress=None) -> str:
            received["progress"] = progress
            return url

        runner = TaskRunner(fetch, "https://www.hltv.org/matches/1/x")
        runner.run()
        assert callable(received["progress"])

    def test_bound_method_without_progress(self, qapp, tmp_path, monkeypatch):
        from hltv_demo_dl.hltv_client import HLTVClient
        from hltv_demo_dl.ui.workers import TaskRunner

        fixture = (
            Path(__file__).parent / "fixtures" / "match_2395002.html"
        ).read_text(encoding="utf-8")

        cfg = _make_config(tmp_path)
        cfg.http_backend = "httpx"
        client = HLTVClient(cfg)
        monkeypatch.setattr(client, "_request_html", lambda url: fixture)
        runner = TaskRunner(client.get_match_detail, "https://www.hltv.org/matches/2395002/x")
        errors: list[str] = []
        runner.signals.error.connect(errors.append)
        runner.run()
        client.close()
        assert errors == []


class TestUtils:
    def test_sanitize_filename(self):
        from hltv_demo_dl.utils import sanitize_filename

        assert sanitize_filename('a<b>:c"d/e\\f|g?h*i') == "a_b__c_d_e_f_g_h_i"
        assert sanitize_filename("  你好 世界  ") == "你好 世界"
        assert sanitize_filename("") == "unnamed"
        assert sanitize_filename("demo.dem.gz") == "demo.dem.gz"

    def test_unique_path(self, tmp_path):
        from hltv_demo_dl.utils import unique_path

        target = tmp_path / "demo.dem.gz"
        target.write_bytes(b"x")
        second = unique_path(target)
        assert second.name == "demo (2).dem.gz"
