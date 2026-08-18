"""数据模型：活动(Event)、比赛(Match)、对局(MapGame)、Demo 链接(DemoLink)、下载任务(DownloadTask)。

所有模型均为纯数据结构；网络请求、解析、下载逻辑分别在
hltv_client / parser / downloader 模块中，职责单一。
"""

from __future__ import annotations

import threading
import uuid
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path


class DownloadStatus(str, Enum):
    """下载任务的状态机。"""

    QUEUED = "queued"            # 排队等待
    DOWNLOADING = "downloading"  # 下载中
    PAUSED = "paused"            # 因全局暂停而挂起
    DONE = "done"                # 已完成
    ERROR = "error"              # 失败（重试耗尽）
    CANCELED = "canceled"        # 用户取消

    @property
    def label_zh(self) -> str:
        """界面展示用的中文状态名。"""
        return {
            DownloadStatus.QUEUED: "等待中",
            DownloadStatus.DOWNLOADING: "下载中",
            DownloadStatus.PAUSED: "已暂停",
            DownloadStatus.DONE: "已完成",
            DownloadStatus.ERROR: "失败",
            DownloadStatus.CANCELED: "已取消",
        }[self]


@dataclass(frozen=True, slots=True)
class DemoLink:
    """一个可下载的 demo 文件。

    url     —— 绝对下载地址（如 https://www.hltv.org/download/demo/12345）
    label   —— 展示名（如 "Demo"、"POV: NiKo"）
    demo_id —— 从链接里提取的 demo 编号，用于展示
    referer —— 来源页面地址（部分下载接口会校验 Referer）
    """

    url: str
    label: str = "Demo"
    demo_id: str = ""
    referer: str = ""


@dataclass(slots=True)
class MapGame:
    """一场比赛中的一局（一张地图）。"""

    number: int                     # 第几局（从 1 开始）
    name: str                       # 地图名，如 "Inferno" / "Mirage"
    score_a: str = ""               # A 队得分（展示用）
    score_b: str = ""               # B 队得分（展示用）
    demos: list[DemoLink] = field(default_factory=list)


@dataclass(slots=True)
class Event:
    """HLTV 活动（赛事）。"""

    id: int
    name: str
    url: str


@dataclass(slots=True)
class Champion:
    """活动冠军队伍信息。"""

    team_name: str                    # 队伍名，如 "Falcons"
    team_url: str = ""                # 战队页链接（用于抓取选手名单）
    logo_url: str = ""                # 队伍徽标图片地址
    players: list[str] = field(default_factory=list)  # 五名选手代号


@dataclass(slots=True)
class Match:
    """HLTV 比赛（一场两个队伍之间的比赛）。"""

    id: int
    url: str
    team_a: str = ""
    team_b: str = ""
    date_str: str = ""              # 展示用的日期文本
    bo: str = ""                    # 赛制，如 "BO3"，未知为空
    score: str = ""                 # 展示用比分，如 "2 - 1"
    event_id: int | None = None
    event_name: str = ""

    @property
    def title(self) -> str:
        """比赛标题，如 "FURIA vs Falcons"。"""
        if self.team_a and self.team_b:
            return f"{self.team_a} vs {self.team_b}"
        # 无法解析队名时退回 slug
        return self.url.rstrip("/").rsplit("/", 1)[-1]


@dataclass(slots=True)
class MatchDetail:
    """比赛详情：比赛信息 + 各对局的地图与 demo 链接。"""

    match: Match
    maps: list[MapGame] = field(default_factory=list)


class DownloadTask:
    """一个待下载的 demo 文件（运行时状态，跨线程访问）。

    downloader 的多个工作线程会并发读写本对象的进度字段，
    因此所有变更都通过 _lock 保护；cancel 使用独立的事件标志，
    工作线程在分块循环里检查它以尽快响应取消。
    """

    def __init__(
        self,
        demo: DemoLink,
        dest_dir: Path,
        filename: str,
        source: str,
    ) -> None:
        self.task_id: str = uuid.uuid4().hex[:12]
        self.demo: DemoLink = demo
        self.dest_dir: Path = dest_dir
        self.filename: str = filename
        self.source: str = source                       # 来源说明：活动/比赛/地图
        self.dest_path: Path = dest_dir / filename      # 最终文件
        self.part_path: Path = dest_dir / (filename + ".part")  # 临时文件

        self.total_bytes: int = 0
        self.downloaded_bytes: int = 0
        self.status: DownloadStatus = DownloadStatus.QUEUED
        self.error: str = ""
        self.extracted: bool = False     # 下载后是否已自动解压成功
        self.extract_error: str = ""     # 自动解压失败时的错误信息

        self._lock = threading.RLock()
        self._cancel_event = threading.Event()

    # ------------------------------------------------------------------
    # 线程安全的状态操作
    # ------------------------------------------------------------------
    def update(
        self,
        *,
        downloaded: int | None = None,
        total: int | None = None,
        status: DownloadStatus | None = None,
        error: str | None = None,
    ) -> None:
        """更新任务进度/状态（线程安全）。"""
        with self._lock:
            if downloaded is not None:
                self.downloaded_bytes = downloaded
            if total is not None:
                self.total_bytes = total
            if status is not None:
                self.status = status
            if error is not None:
                self.error = error

    def mark_extracted(self, ok: bool, error: str = "") -> None:
        """记录自动解压结果（线程安全）。"""
        with self._lock:
            self.extracted = ok
            self.extract_error = error if not ok else ""

    def snapshot(self) -> dict:
        """返回当前状态的只读快照，供 UI 线程刷新。"""
        with self._lock:
            return {
                "task_id": self.task_id,
                "filename": self.filename,
                "dest_path": str(self.dest_path),
                "source": self.source,
                "downloaded": self.downloaded_bytes,
                "total": self.total_bytes,
                "status": self.status,
                "error": self.error,
                "extracted": self.extracted,
                "extract_error": self.extract_error,
            }

    def request_cancel(self) -> None:
        """请求取消：下载循环会在下一个分块处响应。"""
        self._cancel_event.set()

    @property
    def cancel_requested(self) -> bool:
        return self._cancel_event.is_set()

    def percent(self) -> float:
        """完成百分比 0~100；总大小未知时返回 0。"""
        with self._lock:
            if self.total_bytes <= 0:
                return 0.0
            return min(100.0, self.downloaded_bytes * 100.0 / self.total_bytes)
