"""下载管理器集成测试：用本地 HTTP 服务器模拟 demo 下载。

- 测试并发下载、断点续传（Range）、暂停/继续、取消；
- 不需要真实网络与 HLTV，任何环境都可运行。
"""

from __future__ import annotations

import http.server
import os
import socketserver
import threading
import time
from pathlib import Path

import pytest

from hltv_demo_dl.config import AppConfig
from hltv_demo_dl.downloader import DownloadManager
from hltv_demo_dl.hltv_client import HLTVClient
from hltv_demo_dl.models import DemoLink, DownloadStatus, DownloadTask


# ---------------------------------------------------------------------------
# 本地 HTTP 服务器（支持 Range 断点续传）
# ---------------------------------------------------------------------------
class _RangeHandler(http.server.BaseHTTPRequestHandler):
    """返回固定内容的简单服务器；支持 Range: bytes=N- 请求。"""

    payload: bytes = b""

    def log_message(self, *args):  # 静默日志
        pass

    def do_GET(self):  # noqa: N802 - BaseHTTPRequestHandler 接口名
        total = len(self.payload)
        start = 0
        status = 200
        range_header = self.headers.get("Range")
        if range_header and range_header.startswith("bytes="):
            spec = range_header[len("bytes="):].split("-")[0]
            if spec.isdigit():
                start = int(spec)
                status = 206

        body = self.payload[start:]
        self.send_response(status)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Accept-Ranges", "bytes")
        if status == 206:
            self.send_header("Content-Range", f"bytes {start}-{total - 1}/{total}")
        self.end_headers()
        self.wfile.write(body)


@pytest.fixture()
def file_server(tmp_path: Path):
    """启动本地服务器，payload 为 512KB 的随机数据。"""
    payload = os.urandom(512 * 1024)
    _RangeHandler.payload = payload

    class Server(socketserver.ThreadingTCPServer):
        allow_reuse_address = True
        daemon_threads = True  # 请求处理线程不阻塞进程退出

    server = Server(("127.0.0.1", 0), _RangeHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    port = server.server_address[1]
    try:
        yield f"http://127.0.0.1:{port}", payload
    finally:
        server.shutdown()
        server.server_close()


@pytest.fixture()
def manager(tmp_path: Path, file_server):
    """一个就绪的 DownloadManager（配置：无代理、并发 2）。"""
    base_url, payload = file_server
    config = AppConfig()
    config.save_dir = tmp_path
    config.concurrent = 2
    client = HLTVClient(config)
    mgr = DownloadManager(client, concurrency=2)
    try:
        yield mgr, base_url, payload, tmp_path
    finally:
        mgr.stop()
        client.close()


def _make_task(base_url: str, dest_dir: Path, name: str = "demo-1.dem.gz") -> DownloadTask:
    """构造一个指向本地服务器的下载任务。"""
    demo = DemoLink(url=f"{base_url}/demo/{name}", label="Demo", demo_id="1")
    return DownloadTask(demo=demo, dest_dir=dest_dir, filename=name, source="测试来源")


def _wait_status(task: DownloadTask, statuses: set, timeout: float = 20.0) -> None:
    """轮询等待任务进入目标状态集合。"""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if task.status in statuses:
            return
        time.sleep(0.05)
    raise AssertionError(f"等待超时：任务状态 {task.status}，期望 {statuses}")


# ---------------------------------------------------------------------------
# 测试用例
# ---------------------------------------------------------------------------
class TestBasicDownload:
    def test_download_single_file(self, manager):
        mgr, base_url, payload, tmp_path = manager
        task = _make_task(base_url, tmp_path)
        mgr.add_tasks([task])
        mgr.start()
        _wait_status(task, {DownloadStatus.DONE})
        # 文件内容一致、无残留临时文件
        assert task.dest_path.read_bytes() == payload
        assert not task.part_path.exists()

    def test_concurrent_download_three_files(self, manager):
        mgr, base_url, payload, tmp_path = manager
        tasks = [_make_task(base_url, tmp_path, f"demo-{i}.dem.gz") for i in range(3)]
        mgr.add_tasks(tasks)
        mgr.start()
        for t in tasks:
            _wait_status(t, {DownloadStatus.DONE})
        for t in tasks:
            assert t.dest_path.read_bytes() == payload

    def test_all_finished_eventually(self, manager):
        mgr, base_url, payload, tmp_path = manager
        tasks = [_make_task(base_url, tmp_path, f"demo-{i}.dem.gz") for i in range(2)]
        mgr.add_tasks(tasks)
        mgr.start()
        for t in tasks:
            _wait_status(t, {DownloadStatus.DONE})
        # 全部完成后 task_count 反映结束数量
        total, done = mgr.task_count()
        assert total == 2 and done == 2


class TestPauseResume:
    def test_pause_blocks_and_resume_continues(self, manager):
        mgr, base_url, payload, tmp_path = manager
        task = _make_task(base_url, tmp_path)
        mgr.add_tasks([task])
        mgr.start()
        # 等下载真正开始
        _wait_status(task, {DownloadStatus.DOWNLOADING})
        mgr.pause()
        time.sleep(0.6)
        assert mgr.paused
        # 暂停期间进度不应继续增长（读取两次比较）
        p1 = task.downloaded_bytes
        time.sleep(0.4)
        p2 = task.downloaded_bytes
        assert p1 == p2, "暂停期间进度仍在增长"
        mgr.resume()
        _wait_status(task, {DownloadStatus.DONE})
        assert task.dest_path.read_bytes() == payload

    def test_pause_blocks_queued_tasks(self, manager):
        """运行中暂停后，新加入的任务不应开始下载。"""
        mgr, base_url, payload, tmp_path = manager
        mgr.start()
        mgr.pause()
        task = _make_task(base_url, tmp_path)
        mgr.add_tasks([task])
        time.sleep(0.5)
        # 暂停瞬间任务可能已被领取（状态=已暂停），但一定没有实际下载数据
        assert task.status in (
            DownloadStatus.QUEUED,
            DownloadStatus.PAUSED,
        ), f"暂停时应阻止下载，实际状态：{task.status}"
        assert task.downloaded_bytes == 0
        mgr.resume()
        _wait_status(task, {DownloadStatus.DONE})


class TestCancel:
    def test_cancel_during_download(self, manager):
        mgr, base_url, payload, tmp_path = manager
        task = _make_task(base_url, tmp_path)
        mgr.add_tasks([task])
        mgr.start()
        _wait_status(task, {DownloadStatus.DOWNLOADING})
        mgr.cancel(task.task_id)
        _wait_status(task, {DownloadStatus.CANCELED})
        assert not task.dest_path.exists(), "取消后不应生成最终文件"
        assert not task.part_path.exists(), "取消后应清理临时文件"

    def test_cancel_queued_task(self, manager):
        mgr, base_url, payload, tmp_path = manager
        t1 = _make_task(base_url, tmp_path, "a.dem.gz")
        t2 = _make_task(base_url, tmp_path, "b.dem.gz")
        mgr.add_tasks([t1, t2])
        mgr.cancel(t2.task_id)  # 还没开始就取消
        mgr.start()
        _wait_status(t1, {DownloadStatus.DONE})
        assert t2.status == DownloadStatus.CANCELED
        assert not t2.dest_path.exists()


class TestRangeResume:
    def test_resume_from_partial_file(self, manager):
        """预先存在的 .part 文件应通过 Range 续传补齐，内容完整。"""
        mgr, base_url, payload, tmp_path = manager
        task = _make_task(base_url, tmp_path)
        # 先写入前 100KB 模拟中断现场
        task.part_path.write_bytes(payload[: 100 * 1024])
        task.update(downloaded=100 * 1024)
        mgr.add_tasks([task])
        mgr.start()
        _wait_status(task, {DownloadStatus.DONE})
        assert task.dest_path.read_bytes() == payload

    def test_downloaded_bytes_reach_total(self, manager):
        mgr, base_url, payload, tmp_path = manager
        task = _make_task(base_url, tmp_path)
        mgr.add_tasks([task])
        mgr.start()
        _wait_status(task, {DownloadStatus.DONE})
        assert task.downloaded_bytes == len(payload)
        assert task.total_bytes == len(payload)


class TestConcurrency:
    def test_set_concurrency_increases_workers(self, manager):
        mgr, base_url, payload, tmp_path = manager
        assert mgr.concurrency == 2
        mgr.set_concurrency(4)
        assert mgr.concurrency == 4
        tasks = [_make_task(base_url, tmp_path, f"demo-{i}.dem.gz") for i in range(4)]
        mgr.add_tasks(tasks)
        mgr.start()
        for t in tasks:
            _wait_status(t, {DownloadStatus.DONE})
