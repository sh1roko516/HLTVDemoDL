"""UI 冒烟测试：离屏构造主窗口并验证核心交互逻辑。

覆盖：
- 主窗口构建与表格结构；
- 比赛列表填充与勾选读取；
- 比赛详情展示；
- 下载任务构建（活动/比赛/对局目录结构）；
- 下载队列行插入；
- 设置对话框构建。
"""

from __future__ import annotations

from pathlib import Path

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication

from hltv_demo_dl.config import AppConfig
from hltv_demo_dl.models import DemoLink, Event, MapGame, Match, MatchDetail
from hltv_demo_dl.ui.main_window import MainWindow
from hltv_demo_dl.ui.settings_dialog import SettingsDialog


def _make_config(tmp_path: Path) -> AppConfig:
    cfg = AppConfig(path=tmp_path / "config.json")
    cfg.save_dir = tmp_path / "downloads"
    cfg.proxy = ""
    cfg.concurrent = 3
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
            date_str="14/12/2025",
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
            date_str="14/12/2025",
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


class _FakeMessageBox:
    """离屏测试用的假消息框：不弹窗、不阻塞。"""

    @staticmethod
    def information(*args, **kwargs):
        return None

    @staticmethod
    def warning(*args, **kwargs):
        return None

    @staticmethod
    def about(*args, **kwargs):
        return None


class TestMainWindow:
    @pytest.fixture(autouse=True)
    def _no_message_boxes(self, monkeypatch):
        """本测试类内禁用真实消息框（避免离屏下弹窗阻塞）。"""
        monkeypatch.setattr(
            "hltv_demo_dl.ui.main_window.QMessageBox", _FakeMessageBox
        )

    def test_construct(self, qapp, tmp_path):
        win = MainWindow(_make_config(tmp_path))
        assert win.windowTitle() == "HLTV Demo 下载器"
        # 三个区域的标题
        assert win.match_table.columnCount() == 6  # 含“本地状态”列
        assert win.map_table.columnCount() == 3  # 地图/比分/Demo（无勾选列）
        assert win.dl_table.columnCount() == 5

    def test_fill_matches_and_checked(self, qapp, tmp_path):
        win = MainWindow(_make_config(tmp_path))
        win.current_event = _make_event()
        win._fill_match_table(_make_matches())
        assert win.match_table.rowCount() == 2
        # 默认全部未勾选
        assert win.checked_matches() == []
        # 勾选第一行
        win.match_table.item(0, 0).setCheckState(Qt.CheckState.Checked)
        checked = win.checked_matches()
        assert len(checked) == 1 and checked[0].id == 2395002

    def test_selected_matches_uses_row_selection(self, qapp, tmp_path):
        """「查看选中比赛」应基于高亮行，而不是勾选状态。"""
        win = MainWindow(_make_config(tmp_path))
        win.current_event = _make_event()
        win._fill_match_table(_make_matches())
        # 勾选第一行（☑）但不选中行 -> 查看时不应返回任何比赛
        win.match_table.item(0, 0).setCheckState(Qt.CheckState.Checked)
        assert win.selected_matches() == []
        # 高亮选中第二行 -> 返回该行比赛
        win.match_table.selectRow(1)
        selected = win.selected_matches()
        assert len(selected) == 1 and selected[0].id == 2395100

    def test_show_match_detail(self, qapp, tmp_path):
        win = MainWindow(_make_config(tmp_path))
        detail = _make_match_detail()
        win._show_match_detail(detail)
        assert win.map_table.rowCount() == 2
        # 列：0=地图 1=比分 2=Demo
        assert win.map_table.item(0, 0).text() == "Inferno"
        assert win.map_table.item(1, 0).text() == "Mirage"
        assert "13" in win.map_table.item(0, 1).text()

    def test_build_tasks_directory_structure(self, qapp, tmp_path):
        """目录结构应为 保存目录/活动/比赛/对局文件。"""
        win = MainWindow(_make_config(tmp_path))
        win.current_event = _make_event()
        detail = _make_match_detail()
        tasks = win._build_tasks(detail, detail.maps)
        assert len(tasks) == 2
        for task in tasks:
            rel = task.dest_path.relative_to(tmp_path / "downloads")
            parts = rel.parts
            # 活动 / 比赛 / 文件
            assert parts[0] == "IEM Cologne Major 2026"
            assert parts[1] == "FURIA vs Falcons"
            assert parts[2].endswith(".dem.gz")
        # 文件名：序号-地图名
        assert tasks[0].filename == "01-Inferno.dem.gz"
        assert tasks[1].filename == "02-Mirage.dem.gz"

    def test_add_tasks_updates_download_table(self, qapp, tmp_path):
        win = MainWindow(_make_config(tmp_path))
        win.current_event = _make_event()
        detail = _make_match_detail()
        tasks = win._build_tasks(detail, detail.maps)
        win._add_tasks(tasks)
        assert win.dl_table.rowCount() == 2
        assert win.dl_table.item(0, 0).text() == "01-Inferno.dem.gz"

    def test_build_tasks_dedupe_match_demo(self, qapp, tmp_path):
        """多张地图共享同一个整场 demo 时，应只生成一个下载任务。"""
        win = MainWindow(_make_config(tmp_path))
        win.current_event = _make_event()
        match = Match(
            id=2395002,
            url="https://www.hltv.org/matches/2395002/furia-vs-falcons",
            team_a="FURIA",
            team_b="Falcons",
            event_name="IEM Cologne Major 2026",
        )
        shared = DemoLink(
            url="https://www.hltv.org/download/demo/109068",
            label="全场录像",
            demo_id="109068",
        )
        maps = [
            MapGame(number=1, name="Mirage", demos=[shared]),
            MapGame(number=2, name="Anubis", demos=[shared]),
        ]
        detail = MatchDetail(match=match, maps=maps)
        tasks = win._build_tasks(detail, detail.maps)
        # 两张地图共享同一 demo URL -> 去重为 1 个任务，以比赛命名，后缀 .rar
        assert len(tasks) == 1
        assert tasks[0].filename == "FURIA vs Falcons.rar"

    def test_local_status_column(self, qapp, tmp_path):
        """比赛目录已存在文件时，“本地状态”列应标记已下载。"""
        win = MainWindow(_make_config(tmp_path))
        event = _make_event()
        win.current_event = event
        matches = _make_matches()
        win._fill_match_table(matches)
        # 初始没有下载目录 -> 无标记
        assert win.match_table.item(0, 5).text() == ""
        # 创建第一场比赛的下载目录并放一个文件
        match_dir = (
            win.config.save_dir / "IEM Cologne Major 2026" / matches[0].title
        )
        match_dir.mkdir(parents=True)
        (match_dir / "demo.rar").write_bytes(b"x")
        win._refresh_local_status()
        assert win.match_table.item(0, 5).text() == "✔ 已下载"
        assert win.match_table.item(1, 5).text() == ""

    def test_local_status_slug_fallback(self, qapp, tmp_path):
        """旧版本曾用 URL slug 作为比赛目录名，也应被识别为已下载。"""
        win = MainWindow(_make_config(tmp_path))
        win.current_event = _make_event()
        # 使用带完整 slug 的比赛链接（与真实 HLTV 一致）
        match = Match(
            id=2395002,
            url="https://www.hltv.org/matches/2395002/furia-vs-falcons-iem-cologne-major-2026",
            team_a="FURIA",
            team_b="Falcons",
            event_id=8301,
            event_name="IEM Cologne Major 2026",
        )
        win._fill_match_table([match])
        # 目录用 URL slug 命名（旧版本下载产物）
        slug_dir = (
            win.config.save_dir
            / "IEM Cologne Major 2026"
            / "furia-vs-falcons-iem-cologne-major-2026"
        )
        slug_dir.mkdir(parents=True)
        (slug_dir / "old.rar").write_bytes(b"x")
        win._refresh_local_status()
        assert win.match_table.item(0, 5).text() == "✔ 已下载"

    def test_download_match_demo_requires_match(self, qapp, tmp_path):
        """未解析比赛时点击「下载整场 Demo」应给出提示且不崩溃。"""
        win = MainWindow(_make_config(tmp_path))
        assert win.current_match is None
        win.on_download_match_demo()  # 应弹提示框（离屏下仍可创建）

    def test_download_match_demo_creates_single_task(self, qapp, tmp_path):
        """整场 demo 被多张地图共享，点「下载整场 Demo」只生成 1 个任务。"""
        win = MainWindow(_make_config(tmp_path))
        win.current_event = _make_event()
        match = Match(
            id=2395002,
            url="https://www.hltv.org/matches/2395002/furia-vs-falcons",
            team_a="FURIA",
            team_b="Falcons",
            event_name="IEM Cologne Major 2026",
        )
        shared = DemoLink(
            url="https://www.hltv.org/download/demo/109068",
            label="全场录像",
            demo_id="109068",
        )
        detail = MatchDetail(
            match=match,
            maps=[
                MapGame(number=1, name="Mirage", score_a="8", score_b="13", demos=[shared]),
                MapGame(number=2, name="Anubis", score_a="8", score_b="13", demos=[shared]),
            ],
        )
        win._show_match_detail(detail)
        win.on_download_match_demo()
        assert win.dl_table.rowCount() == 1
        assert win.dl_table.item(0, 0).text() == "FURIA vs Falcons.rar"

    def test_open_settings_dialog(self, qapp, tmp_path):
        cfg = _make_config(tmp_path)
        dialog = SettingsDialog(cfg)
        assert dialog.concurrent_spin.value() == 3


class TestContextMenu:
    """三个列表的右键菜单动作分发。"""

    def test_match_copy_link_and_toggle(self, qapp, tmp_path):
        win = MainWindow(_make_config(tmp_path))
        win.current_event = _make_event()
        win._fill_match_table(_make_matches())
        match = win.match_table.item(0, 1).data(Qt.ItemDataRole.UserRole)

        # 复制链接
        win.dispatch_match_action("copy_link", match)
        assert QApplication.clipboard().text() == match.url

        # 勾选切换
        assert win.match_table.item(0, 0).checkState() == Qt.CheckState.Unchecked
        win.dispatch_match_action("toggle_check", match)
        assert win.match_table.item(0, 0).checkState() == Qt.CheckState.Checked
        win.dispatch_match_action("toggle_check", match)
        assert win.match_table.item(0, 0).checkState() == Qt.CheckState.Unchecked

    def test_map_copy_name(self, qapp, tmp_path):
        win = MainWindow(_make_config(tmp_path))
        detail = _make_match_detail()
        win._show_match_detail(detail)
        win.dispatch_map_action("copy_name", detail.maps[0])
        assert QApplication.clipboard().text() == "Inferno"

    def test_download_copy_path(self, qapp, tmp_path):
        win = MainWindow(_make_config(tmp_path))
        win.current_event = _make_event()
        detail = _make_match_detail()
        tasks = win._build_tasks(detail, detail.maps)
        win._add_tasks(tasks)
        task = tasks[0]
        win.dispatch_download_action("copy_path", task)
        assert QApplication.clipboard().text() == str(task.dest_path)
        win.dispatch_download_action("copy_url", task)
        assert QApplication.clipboard().text() == task.demo.url

    def test_build_match_menu(self, qapp, tmp_path):
        """比赛右键菜单包含预期的动作项。"""
        win = MainWindow(_make_config(tmp_path))
        win.current_event = _make_event()
        win._fill_match_table(_make_matches())
        match = win.match_table.item(0, 1).data(Qt.ItemDataRole.UserRole)
        menu = win._build_match_menu(match)
        texts = [a.text() for a in menu.actions() if a.text()]
        for expected in ("查看比赛详情", "下载整场 Demo", "在浏览器中打开比赛页",
                         "复制比赛链接", "勾选该比赛", "打开下载目录"):
            assert expected in texts, f"缺少菜单项：{expected}"
        # 未下载时“打开下载目录”不可用
        act_dir = next(a for a in menu.actions() if a.text() == "打开下载目录")
        assert not act_dir.isEnabled()

    def test_build_map_menu(self, qapp, tmp_path):
        win = MainWindow(_make_config(tmp_path))
        detail = _make_match_detail()
        win._show_match_detail(detail)
        menu = win._build_map_menu(detail.maps[0])
        texts = [a.text() for a in menu.actions() if a.text()]
        assert "下载整场 Demo" in texts and "复制地图名" in texts

    def test_build_download_menu(self, qapp, tmp_path):
        win = MainWindow(_make_config(tmp_path))
        win.current_event = _make_event()
        detail = _make_match_detail()
        tasks = win._build_tasks(detail, detail.maps)
        win._add_tasks(tasks)
        menu = win._build_download_menu(tasks[0])
        texts = [a.text() for a in menu.actions() if a.text()]
        for expected in ("取消任务", "打开所在目录", "打开文件",
                         "复制文件路径", "复制下载链接"):
            assert expected in texts
        # 排队中的任务“取消任务”可用
        act_cancel = next(a for a in menu.actions() if a.text() == "取消任务")
        assert act_cancel.isEnabled()


class TestTaskRunner:
    """后台任务辅助的回归测试。"""

    def test_fn_without_progress_param(self, qapp):
        """回归：目标函数不接受 progress 参数时不应注入，避免 TypeError。"""
        from hltv_demo_dl.ui.workers import TaskRunner

        calls: list[str] = []

        def fetch_match(url: str, extra: str = "") -> str:
            calls.append(url)
            return url

        runner = TaskRunner(fetch_match, "https://www.hltv.org/matches/1/x")
        runner.run()  # 同步执行；若注入 progress 会抛 TypeError
        assert calls == ["https://www.hltv.org/matches/1/x"]

    def test_fn_with_progress_param(self, qapp):
        """目标函数接受 progress 参数时，应注入可调用的进度回调。"""
        from hltv_demo_dl.ui.workers import TaskRunner

        received = {}

        def fetch(url: str, progress=None) -> str:
            received["progress"] = progress
            return url

        runner = TaskRunner(fetch, "https://www.hltv.org/matches/1/x")
        runner.run()
        assert callable(received["progress"])

    def test_bound_method_without_progress(self, qapp, tmp_path, monkeypatch):
        """回归：绑定方法（如 client.get_match_detail）不应收到 progress。"""
        from hltv_demo_dl.config import AppConfig
        from hltv_demo_dl.hltv_client import HLTVClient
        from hltv_demo_dl.ui.workers import TaskRunner

        fixture = (
            Path(__file__).parent / "fixtures" / "match_2395002.html"
        ).read_text(encoding="utf-8")

        config = AppConfig(path=tmp_path / "c.json")
        config.http_backend = "httpx"
        client = HLTVClient(config)
        monkeypatch.setattr(client, "_request_html", lambda url: fixture)
        runner = TaskRunner(client.get_match_detail, "https://www.hltv.org/matches/2395002/x")
        errors: list[str] = []
        runner.signals.error.connect(errors.append)
        runner.run()
        client.close()
        assert errors == [], f"不应报错：{errors}"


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
