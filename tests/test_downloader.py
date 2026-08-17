"""下载管理器集成测试：用本地 HTTP 服务器模拟 demo 下载。

- 测试并发下载、断点续传（Range）、暂停/继续、取消；
- 覆盖 curl_cffi（auto）与 httpx 两个网络后端；
- 不需要真实网络与 HLTV，任何环境都可运行。
"""

from __future__ import annotations

import time
from pathlib import Path

import pytest

from hltv_demo_dl.config import AppConfig
from hltv_demo_dl.downloader import DownloadManager
from hltv_demo_dl.hltv_client import HLTVClient
from hltv_demo_dl.models import DemoLink, DownloadStatus, DownloadTask


@pytest.fixture(params=["auto", "httpx"])
def manager(request, tmp_path: Path, file_server):
    """一个就绪的 DownloadManager（并发 2）；覆盖两个网络后端。

    - auto：优先 curl_cffi（浏览器指纹模拟）
    - httpx：标准请求后端
    """
    base_url, payload = file_server
    config = AppConfig()
    config.save_dir = tmp_path
    config.concurrent = 2
    config.http_backend = request.param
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


class TestExtensionFix:
    def test_rename_to_real_extension(self, manager):
        """服务器真实格式是 .rar 时，任务文件名应被自动修正。"""
        mgr, base_url, payload, tmp_path = manager
        # URL 路径以 .rar 结尾（模拟 HLTV 整场 demo 的 CDN 地址）
        demo = DemoLink(url=f"{base_url}/demorar/full.rar", label="全场录像")
        task = DownloadTask(demo=demo, dest_dir=tmp_path, filename="demo.dem.gz", source="测试")
        mgr.add_tasks([task])
        mgr.start()
        _wait_status(task, {DownloadStatus.DONE})
        assert task.dest_path.name == "demo.rar", task.dest_path.name
        assert task.dest_path.read_bytes() == payload
        assert not task.part_path.exists()


class TestAutoExtract:
    """下载完成后自动解压。"""

    def _make_manager(self, tmp_path, backend: str, auto_extract: bool):
        config = AppConfig()
        config.save_dir = tmp_path
        config.http_backend = backend
        client = HLTVClient(config)
        mgr = DownloadManager(client, concurrency=1, auto_extract=auto_extract)
        return mgr, client

    def test_auto_extract_zip(self, tmp_path, zip_url):
        """开启自动解压：zip 下载完成后自动解压出内部文件。"""
        url, _ = zip_url
        for backend in ("auto", "httpx"):
            mgr, client = self._make_manager(tmp_path / backend, backend, True)
            try:
                task = DownloadTask(
                    demo=DemoLink(url=url, label="全场录像"),
                    dest_dir=tmp_path / backend,
                    filename="match.zip",
                    source="t",
                )
                mgr.add_tasks([task])
                mgr.start()
                _wait_status(task, {DownloadStatus.DONE})
                # zip 已解压出 match.dem
                assert (tmp_path / backend / "match.dem").read_bytes() == b"demo-data"
                assert task.extracted is True
            finally:
                mgr.stop()
                client.close()

    def test_auto_extract_disabled(self, tmp_path, zip_url):
        """关闭自动解压：只保留 zip 归档，不产生解压文件。"""
        url, _ = zip_url
        mgr, client = self._make_manager(tmp_path, "auto", False)
        try:
            task = DownloadTask(
                demo=DemoLink(url=url, label="全场录像"),
                dest_dir=tmp_path,
                filename="match.zip",
                source="t",
            )
            mgr.add_tasks([task])
            mgr.start()
            _wait_status(task, {DownloadStatus.DONE})
            assert (tmp_path / "match.zip").exists()
            assert not (tmp_path / "match.dem").exists()
            assert task.extracted is False
        finally:
            mgr.stop()
            client.close()

    def test_extraction_does_not_block_downloads(self, tmp_path, zip_url, monkeypatch):
        """解压应在独立线程进行：第二个下载无需等第一个解压完成。

        把 t1 的解压模拟成耗时操作（1 秒），验证并发=1 时 t2 的下载
        在 t1 解压结束之前就已下载完成。
        """
        import time

        url, _ = zip_url
        real = DownloadManager._run_extraction
        extract_ends: dict[str, float] = {}

        def slow_extract(self, task):
            time.sleep(1.0)  # 模拟耗时解压
            real(self, task)
            extract_ends[task.filename] = time.monotonic()

        monkeypatch.setattr(DownloadManager, "_run_extraction", slow_extract)

        mgr, client = self._make_manager(tmp_path, "auto", True)
        try:
            t1 = DownloadTask(
                demo=DemoLink(url=url, label="全场录像"),
                dest_dir=tmp_path,
                filename="a.zip",
                source="t",
            )
            t2 = DownloadTask(
                demo=DemoLink(url=url, label="全场录像"),
                dest_dir=tmp_path,
                filename="b.zip",
                source="t",
            )
            mgr.add_tasks([t1, t2])
            mgr.start()

            # t2 应很快下载完成
            _wait_status(t2, {DownloadStatus.DONE}, timeout=10)
            t2_done_at = time.monotonic()
            # 等待 t1 的解压结束（记录时间）
            deadline = time.monotonic() + 10
            while time.monotonic() < deadline and "a.zip" not in extract_ends:
                time.sleep(0.05)
            assert "a.zip" in extract_ends, "t1 解压应已完成"
            # 关键断言：t2 下载完成早于 t1 解压结束，说明解压未阻塞下载
            assert t2_done_at < extract_ends["a.zip"], (
                "t2 应在 t1 解压结束前完成下载"
            )
            _wait_status(t1, {DownloadStatus.DONE})
            # 两个任务最终都完成且都完成解压
            deadline2 = time.monotonic() + 10
            while time.monotonic() < deadline2:
                if t1.extracted and t2.extracted:
                    break
                time.sleep(0.05)
            assert t1.extracted and t2.extracted
        finally:
            mgr.stop()
            client.close()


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
