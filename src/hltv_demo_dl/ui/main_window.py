"""主窗口：Fluent 风格，左侧导航栏把功能拆分为四个页面。

① 比赛下载  —— 活动链接解析、比赛列表、批量下载
② 对局详情  —— 比赛链接解析、各对局展示、下载整场 demo
③ 下载队列  —— 下载进度、并发控制、开始/暂停/取消
④ 设置      —— 保存目录/代理/网络引擎/主题等

所有网络解析与下载都在后台线程执行，通过信号回传主线程，UI 不卡顿。
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from PySide6.QtCore import QThreadPool, Qt, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import QApplication
from qfluentwidgets import (
    FluentIcon,
    FluentWindow,
    InfoBar,
    InfoBarPosition,
    NavigationItemPosition,
    Theme,
    setTheme,
)

from ..config import AppConfig
from ..downloader import DownloadManager
from ..hltv_client import HLTVClient
from ..models import Champion, DownloadTask, Event, MapGame, Match, MatchDetail
from ..parser import parse_event_id
from ..utils import sanitize_filename, unique_path
from .pages.detail_page import DetailPage
from .pages.downloads_page import DownloadsPage
from .pages.matches_page import MatchesPage
from .pages.settings_page import SettingsPage
from .workers import TaskRunner

if TYPE_CHECKING:  # pragma: no cover
    pass


class MainWindow(FluentWindow):
    """主窗口（Fluent 导航布局）。"""

    def __init__(self, config: AppConfig) -> None:
        super().__init__()
        self.config = config
        self.setWindowTitle("HLTV Demo 下载器")
        self.resize(1160, 800)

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
        self.match_details: dict[int, MatchDetail] = {}   # match_id -> 详情缓存
        self._batch_total = 0
        self._batch_done = 0

        # ---- 四个分页 ----
        self.matches_page = MatchesPage(self)
        self.detail_page = DetailPage(self)
        self.downloads_page = DownloadsPage(self)
        self.settings_page = SettingsPage(self)

        self.addSubInterface(
            self.matches_page, FluentIcon.GAME, "比赛下载", NavigationItemPosition.TOP
        )
        self.addSubInterface(
            self.detail_page, FluentIcon.HISTORY, "对局详情", NavigationItemPosition.TOP
        )
        self.addSubInterface(
            self.downloads_page, FluentIcon.DOWNLOAD, "下载队列", NavigationItemPosition.TOP
        )
        self.addSubInterface(
            self.settings_page, FluentIcon.SETTING, "设置", NavigationItemPosition.BOTTOM
        )

        self.apply_theme(config.theme)
        self._connect_manager()
        self.show_info("就绪。粘贴活动链接后点击「解析活动」开始。")

    # ------------------------------------------------------------------
    # 主题 / 消息提示
    # ------------------------------------------------------------------
    def apply_theme(self, theme: str) -> None:
        """应用界面主题（auto/light/dark）。"""
        mapping = {
            "auto": Theme.AUTO,
            "light": Theme.LIGHT,
            "dark": Theme.DARK,
        }
        setTheme(mapping.get(theme, Theme.AUTO))

    def show_info(self, msg: str, duration: int = 3000) -> None:
        InfoBar.info("提示", msg, parent=self, position=InfoBarPosition.TOP_RIGHT, duration=duration)

    def show_success(self, msg: str, duration: int = 3000) -> None:
        InfoBar.success("完成", msg, parent=self, position=InfoBarPosition.TOP_RIGHT, duration=duration)

    def show_warning(self, msg: str, duration: int = 5000) -> None:
        InfoBar.warning("警告", msg, parent=self, position=InfoBarPosition.TOP_RIGHT, duration=duration)

    def show_error(self, msg: str, duration: int = 6000) -> None:
        InfoBar.error("错误", msg, parent=self, position=InfoBarPosition.TOP_RIGHT, duration=duration)

    def copy_text(self, text: str) -> None:
        """复制文本到剪贴板并提示。"""
        QApplication.clipboard().setText(text)
        self.show_success("已复制到剪贴板")

    # ------------------------------------------------------------------
    # 下载管理器信号
    # ------------------------------------------------------------------
    def _connect_manager(self) -> None:
        self.manager.task_added.connect(self.downloads_page.on_task_added)
        self.manager.task_updated.connect(self.downloads_page.on_task_updated)
        self.manager.task_removed.connect(self.downloads_page.on_task_removed)
        self.manager.all_finished.connect(
            lambda: self.show_success("全部下载任务已处理完毕。")
        )

    # ------------------------------------------------------------------
    # 活动解析 -> 比赛列表
    # ------------------------------------------------------------------
    def parse_event(self, *_args) -> None:
        """解析活动链接并拉取比赛列表。"""
        url = self.matches_page.event_combo.currentText().strip()
        if not url:
            self.show_warning("请先输入活动链接。")
            return
        event_id = parse_event_id(url)
        if event_id is None:
            if url.isdigit():  # 允许直接输入活动 ID
                url = f"https://www.hltv.org/events/{url}"
            else:
                self.show_warning("无法从链接中识别活动 ID。")
                return

        self.matches_page.show_parsing(True)
        runner = TaskRunner(self._fetch_event_matches, url)
        runner.signals.done.connect(self._on_event_loaded)
        runner.signals.error.connect(self.on_task_error)
        runner.signals.progress.connect(lambda msg: self.show_info(msg, 2000))
        self.thread_pool.start(runner)

    def _fetch_event_matches(
        self, url: str, progress=None
    ) -> tuple[Event, list[Match], Champion | None]:
        """后台：获取活动信息 + 冠军队伍 + 全部比赛列表。"""
        if progress:
            progress("正在获取活动信息…")
        event, champion = self.client.get_event_full(url)
        if champion and champion.team_url:
            if progress:
                progress(f"正在获取冠军队伍《{champion.team_name}》名单…")
            try:
                champion.players = self.client.get_team_players(champion.team_url)
            except Exception:
                pass  # 名单获取失败不影响其余流程
        if progress:
            progress(f"正在获取活动《{event.name}》的比赛列表…")
        matches = self.client.list_matches(event)
        return event, matches, champion

    def load_champion_logo(self, champion) -> None:
        """后台下载冠军队伍徽标图片。"""
        if not champion or not champion.logo_url:
            return
        runner = TaskRunner(self.client.fetch_bytes, champion.logo_url)
        runner.signals.done.connect(
            lambda data: self.matches_page.set_champion_logo(data)
        )
        runner.signals.error.connect(lambda err: None)  # 徽标加载失败可忽略
        self.thread_pool.start(runner)

    def _on_event_loaded(self, result) -> None:
        """活动解析完成：填充比赛表格与冠军信息。"""
        self.matches_page.show_parsing(False)
        event, matches, champion = result
        self.current_event = event
        self.match_details.clear()
        self.matches_page.set_event(event)
        self.matches_page.set_champion(champion)
        self.matches_page.set_matches(matches)
        # 记录历史链接
        url = self.matches_page.event_combo.currentText().strip()
        if url and self.matches_page.event_combo.findText(url) == -1:
            self.matches_page.event_combo.addItem(url)
        self.show_success(f"已解析活动《{event.name}》，共 {len(matches)} 场比赛")

    # ------------------------------------------------------------------
    # 比赛详情
    # ------------------------------------------------------------------
    def view_selected_match(self, *_args) -> None:
        """查看列表中选中（高亮行）的比赛详情，并跳转到「对局详情」页。"""
        matches = self.matches_page.selected_matches()
        if not matches:
            self.show_warning("请先在比赛列表中单击选中（高亮）要查看的比赛。")
            return
        self.view_match(matches[0])

    def view_match(self, match: Match, *_args) -> None:
        """查看某场比赛：立即跳转到「对局详情」页并加载。"""
        self.stackedWidget.setCurrentWidget(self.detail_page)
        self.load_match(match)

    def load_match(self, match: Match, *_args) -> None:
        """加载比赛详情（有缓存直接展示，否则后台解析）。"""
        self.detail_page.match_url_edit.setText(match.url)
        cached = self.match_details.get(match.id)
        if cached is not None:
            self._show_detail(cached)
            return
        self._fetch_match_async(match)

    def load_match_url(self, url: str, *_args) -> None:
        """按 URL 加载比赛（直接粘贴比赛链接的场景）。"""
        self.detail_page.show_parsing(True)
        self.show_info("正在解析比赛链接…", 2000)
        runner = TaskRunner(self.client.get_match_detail, url)
        runner.signals.done.connect(self._on_match_loaded)
        runner.signals.error.connect(self.on_task_error)
        self.thread_pool.start(runner)

    def _fetch_match_async(self, match: Match) -> None:
        self.detail_page.show_parsing(True)
        self.show_info(f"正在解析比赛《{match.title}》…", 2000)
        runner = TaskRunner(self.client.get_match_detail, match.url)
        runner.signals.done.connect(self._on_match_loaded)
        runner.signals.error.connect(self.on_task_error)
        self.thread_pool.start(runner)

    def _on_match_loaded(self, detail: MatchDetail) -> None:
        self._show_detail(detail)

    def _show_detail(self, detail: MatchDetail) -> None:
        """展示比赛详情并跳到「对局详情」页。"""
        self.match_details[detail.match.id] = detail
        self.detail_page.show_parsing(False)
        self.detail_page.show_detail(detail)
        self.stackedWidget.setCurrentWidget(self.detail_page)
        self.show_success(
            f"比赛《{detail.match.title}》解析完成，共 {len(detail.maps)} 个对局"
        )

    # ------------------------------------------------------------------
    # 下载任务构建与入口
    # ------------------------------------------------------------------
    def build_tasks(self, detail: MatchDetail, maps: list[MapGame]) -> list[DownloadTask]:
        """把对局列表转成下载任务；目录为 [保存目录]/[活动名]/[比赛名]。"""
        match = detail.match
        event_name = (
            match.event_name
            or (self.current_event.name if self.current_event else "")
            or f"event-{match.event_id or match.id}"
        )
        match_dir = (
            self.config.save_dir
            / sanitize_filename(event_name)
            / sanitize_filename(match.title)
        )

        tasks: list[DownloadTask] = []
        seen_urls: set[str] = set()  # 同一 demo（如整场录像）只下载一次
        for mp in maps:
            if not mp.demos:
                continue
            for demo in mp.demos:
                if demo.url in seen_urls:
                    continue
                seen_urls.add(demo.url)
                if "全场" in demo.label:
                    # 整场录像：以比赛名命名；HLTV 现在的整场 demo 是 .rar
                    base = sanitize_filename(match.title)
                    ext = ".rar"
                else:
                    label = (
                        ""
                        if demo.label.lower() == "demo"
                        else f"-{sanitize_filename(demo.label)}"
                    )
                    base = f"{mp.number:02d}-{sanitize_filename(mp.name)}{label}"
                    ext = ".dem.gz"
                filename = sanitize_filename(f"{base}{ext}")
                dest = unique_path(match_dir / filename)  # 同名自动加序号
                tasks.append(
                    DownloadTask(
                        demo=demo,
                        dest_dir=match_dir,
                        filename=dest.name,
                        source=f"{event_name} / {match.title} / {mp.name}",
                    )
                )
        return tasks

    def add_tasks(self, tasks: list[DownloadTask]) -> None:
        """把任务加入队列，并按设置决定是否自动开始。"""
        if not tasks:
            self.show_warning("所选比赛暂无可下载的 demo。")
            return
        self.manager.add_tasks(tasks)
        self.show_success(f"已加入 {len(tasks)} 个下载任务")
        if self.config.auto_start and not self.manager.paused:
            self.manager.start()

    def download_match_demo(self, *_args) -> None:
        """下载「对局详情」页当前比赛的整场 demo，并跳到「下载队列」。"""
        detail = self.detail_page.current_detail
        if detail is None:
            self.show_warning("请先解析一场比赛。")
            return
        tasks = self.build_tasks(detail, detail.maps)
        self.add_tasks(tasks)
        self.stackedWidget.setCurrentWidget(self.downloads_page)

    def download_checked_matches(self, *_args) -> None:
        """下载勾选（☑）的比赛，并跳到「下载队列」。"""
        matches = self.matches_page.checked_matches()
        if not matches:
            self.show_warning("请先在比赛列表中勾选（☑）要下载的比赛。")
            return
        self.stackedWidget.setCurrentWidget(self.downloads_page)
        self.download_matches(matches)

    def download_all_matches(self, *_args) -> None:
        """下载整个活动的全部比赛，并跳到「下载队列」。"""
        if self.current_event is None or self.matches_page.match_table.rowCount() == 0:
            self.show_warning("请先解析一个活动。")
            return
        matches: list[Match] = []
        for row in range(self.matches_page.match_table.rowCount()):
            m = self.matches_page.match_table.item(row, 1).data(
                Qt.ItemDataRole.UserRole
            )
            if isinstance(m, Match):
                matches.append(m)
        self.stackedWidget.setCurrentWidget(self.downloads_page)
        self.download_matches(matches)

    def download_matches(self, matches: list[Match]) -> None:
        """批量下载：后台逐个解析比赛详情并加入下载队列。"""
        self._batch_total = len(matches)
        self._batch_done = 0
        self.show_info(f"正在解析 {self._batch_total} 场比赛的 demo 链接…", 4000)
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
        """批量下载：一场比赛解析完成。"""
        self.match_details[detail.match.id] = detail
        tasks = self.build_tasks(detail, detail.maps)
        self.add_tasks(tasks)
        self._batch_done += 1
        if self._batch_done >= self._batch_total:
            self.show_success("所有比赛解析完成，下载任务已加入队列。")

    def _on_batch_match_error(self, match: Match, err: str) -> None:
        """批量下载：一场比赛解析失败。"""
        self._batch_done += 1
        first_line = err.strip().splitlines()[0] if err.strip() else "未知错误"
        self.show_warning(f"比赛《{match.title}》解析失败：{first_line}")
        if self._batch_done >= self._batch_total:
            self.show_info("批量解析结束（部分比赛解析失败，请查看提示）。")

    def on_task_error(self, err: str) -> None:
        """后台任务失败：隐藏解析进度条并提示。"""
        self.matches_page.show_parsing(False)
        self.detail_page.show_parsing(False)
        first_line = err.strip().splitlines()[0] if err.strip() else "未知错误"
        self.show_error(first_line)

    # ------------------------------------------------------------------
    # 本地状态 / 目录
    # ------------------------------------------------------------------
    def match_dir(self, match: Match) -> "object":
        """比赛下载目录：[保存目录]/[活动名]/[比赛名]。"""
        from pathlib import Path

        event_name = (
            match.event_name
            or (self.current_event.name if self.current_event else "")
            or f"event-{match.event_id or match.id}"
        )
        return (
            Path(self.config.save_dir)
            / sanitize_filename(event_name)
            / sanitize_filename(match.title)
        )

    def match_dir_slug(self, match: Match) -> "object":
        """按 URL slug 计算的目录（兜底旧版本下载产物）。"""
        from pathlib import Path

        event_name = (
            match.event_name
            or (self.current_event.name if self.current_event else "")
            or f"event-{match.event_id or match.id}"
        )
        slug = match.url.rstrip("/").rsplit("/", 1)[-1]
        return (
            Path(self.config.save_dir)
            / sanitize_filename(event_name)
            / sanitize_filename(slug)
        )

    def find_existing_match_dir(self, match: Match):
        """返回已有下载文件的比赛目录（标题目录优先，slug 目录兜底）。"""
        for candidate in (self.match_dir(match), self.match_dir_slug(match)):
            if candidate.exists() and any(
                p.is_file() and p.suffix != ".part" for p in candidate.iterdir()
            ):
                return candidate
        return None

    def open_match_dir(self, match: Match) -> None:
        """打开比赛的下载目录（没有则创建）。"""
        existing = self.find_existing_match_dir(match)
        target = existing or self.match_dir(match)
        target.mkdir(parents=True, exist_ok=True)
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(target)))

    def open_save_dir(self, *_args) -> None:
        """打开保存目录。"""
        try:
            self.config.save_dir.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            self.show_warning(f"无法创建目录：{exc}")
            return
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(self.config.save_dir)))

    def on_concurrency_changed(self, value: int) -> None:
        """并发数变化：即时生效并保存。"""
        self.manager.set_concurrency(value)
        self.config.concurrent = value
        self.config.save()

    # ------------------------------------------------------------------
    def closeEvent(self, event) -> None:
        """退出前停止下载线程、关闭网络连接与浏览器进程。"""
        self.manager.stop()
        # 丢弃尚未开始的后台解析任务，并等待运行中的任务收尾，
        # 避免窗口销毁后任务信号找不到接收者而报错
        self.thread_pool.clear()
        self.thread_pool.waitForDone(1000)
        self.client.close()
        try:
            from ..browser import close_browser

            close_browser()
        except Exception:
            pass
        super().closeEvent(event)
