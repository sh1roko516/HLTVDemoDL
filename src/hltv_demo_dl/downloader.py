"""下载管理器：并发下载 demo，支持暂停/继续/取消/断点续传。

设计：
- 使用 N 个工作线程从队列取任务（N = 并发数，可在运行中调整）；
- 暂停 = 设置暂停事件，工作线程在分块循环之间等待，暂停期间连接
  空闲可能被服务器断开，续传时自动用 Range 断点续传；
- 所有进度通过 Qt 信号推送给主线程，UI 只做展示，互不阻塞；
- 取消 = 置取消标志，工作线程在下一个分块处响应并清理临时文件。
"""

from __future__ import annotations

import queue
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from PySide6.QtCore import QObject, Signal

from .hltv_client import HLTVClient
from .models import DownloadStatus, DownloadTask
from .utils import unique_path

CHUNK_SIZE = 256 * 1024          # 下载分块大小（256 KB）
MAX_DOWNLOAD_RETRIES = 3         # 单个任务最大重试次数
EMIT_INTERVAL = 0.15             # 进度信号节流间隔（秒）
EXTRACT_WORKERS = 2              # 独立解压线程数（不占用下载并发）


class _Worker(threading.Thread):
    """一个下载工作线程；支持“退役”（并发数调小时退出）。"""

    def __init__(self, manager: "DownloadManager") -> None:
        super().__init__(daemon=True)
        self.manager = manager
        self._retire = threading.Event()

    def retire(self) -> None:
        """请求该线程在处理完当前任务后退出。"""
        self._retire.set()

    def retire_requested(self) -> bool:
        return self._retire.is_set()

    def run(self) -> None:
        self.manager._worker_loop(self)


class DownloadManager(QObject):
    """下载任务队列与线程池。"""

    # ---- Qt 信号（工作线程发出，UI 主线程接收）----
    task_added = Signal(object)      # DownloadTask：有新任务入队
    task_updated = Signal(object)    # DownloadTask：进度/状态变化
    task_removed = Signal(str)       # task_id：任务从列表移除
    all_finished = Signal()          # 队列全部处理完毕

    def __init__(
        self,
        client: HLTVClient,
        concurrency: int = 3,
        auto_extract: bool = True,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self._client = client
        self._concurrency = max(1, int(concurrency))
        self._auto_extract = bool(auto_extract)   # 下载完成后自动解压

        self._queue: queue.Queue[DownloadTask] = queue.Queue()
        self._tasks: dict[str, DownloadTask] = {}
        self._tasks_lock = threading.Lock()

        self._workers: list[_Worker] = []
        self._workers_lock = threading.Lock()

        self._active = 0
        self._active_lock = threading.Lock()
        self._pending = 0
        self._pending_lock = threading.Lock()

        self._pause_event = threading.Event()   # set = 已暂停
        self._stop_event = threading.Event()    # set = 停止（退出时用）
        self._started = False                   # 是否已调用过 start()

        # 独立的解压线程池：解压不占用下载并发数，
        # 下载工作线程完成后立即回队列领取下一个任务
        self._extract_pending = 0
        self._extractor = ThreadPoolExecutor(
            max_workers=EXTRACT_WORKERS, thread_name_prefix="extract"
        )

    def set_auto_extract(self, value: bool) -> None:
        """设置下载完成后是否自动解压（设置对话框变更时调用）。"""
        self._auto_extract = bool(value)

    # ------------------------------------------------------------------
    # 队列管理
    # ------------------------------------------------------------------
    def add_tasks(self, tasks: list[DownloadTask]) -> None:
        """把一组下载任务加入队列并广播。"""
        with self._tasks_lock:
            for task in tasks:
                self._tasks[task.task_id] = task
                self._queue.put(task)
                with self._pending_lock:
                    self._pending += 1
                self.task_added.emit(task)

    def get_task(self, task_id: str) -> DownloadTask | None:
        with self._tasks_lock:
            return self._tasks.get(task_id)

    def all_tasks(self) -> list[DownloadTask]:
        """返回全部任务（排队中/下载中/已结束），供 UI 重建列表。"""
        with self._tasks_lock:
            return list(self._tasks.values())

    def cancel(self, task_id: str) -> None:
        """取消一个任务（排队中或下载中均可）。"""
        with self._tasks_lock:
            task = self._tasks.get(task_id)
        if task is None:
            return
        task.request_cancel()
        task.update(status=DownloadStatus.CANCELED)
        self.task_updated.emit(task)

    def remove_finished(self) -> int:
        """从列表中移除所有已结束（完成/失败/取消）的任务，返回移除数量。"""
        removed = 0
        with self._tasks_lock:
            for tid, task in list(self._tasks.items()):
                if task.status in (
                    DownloadStatus.DONE,
                    DownloadStatus.ERROR,
                    DownloadStatus.CANCELED,
                ):
                    del self._tasks[tid]
                    removed += 1
                    self.task_removed.emit(tid)
        return removed

    def task_count(self) -> tuple[int, int]:
        """返回 (总任务数, 已结束任务数)。"""
        with self._tasks_lock:
            total = len(self._tasks)
            done = sum(
                1
                for t in self._tasks.values()
                if t.status
                in (DownloadStatus.DONE, DownloadStatus.ERROR, DownloadStatus.CANCELED)
            )
        return total, done

    # ------------------------------------------------------------------
    # 运行控制
    # ------------------------------------------------------------------
    def start(self) -> None:
        """开始/继续下载：解除暂停并确保有足够的工作线程。"""
        self._stop_event.clear()
        self._pause_event.clear()
        self._started = True
        self._ensure_workers(self._concurrency)

    def pause(self) -> None:
        """暂停：工作线程在分块之间等待，不再领取新任务。"""
        self._pause_event.set()

    def resume(self) -> None:
        """继续下载。"""
        self._pause_event.clear()

    @property
    def paused(self) -> bool:
        return self._pause_event.is_set()

    @property
    def concurrency(self) -> int:
        return self._concurrency

    def set_concurrency(self, n: int) -> None:
        """动态调整并发数：增加则补充线程，减少则让多余线程退役。"""
        n = max(1, int(n))
        old = self._concurrency
        self._concurrency = n
        if n > old:
            if self._started:  # 尚未启动时无需补线程，start() 会按新值创建
                self._ensure_workers(n)
        elif n < old:
            with self._workers_lock:
                alive = [w for w in self._workers if w.is_alive()]
                for w in alive[: old - n]:
                    w.retire()
                self._workers = alive

    def stop(self) -> None:
        """停止所有工作线程（应用退出时调用）。"""
        self._stop_event.set()
        self._pause_event.clear()  # 唤醒等待中的线程让它们检查停止标志
        with self._workers_lock:
            for w in self._workers:
                w.retire()
        try:
            # 不再接受新的解压任务；进行中的解压让其在退出前尽力完成
            self._extractor.shutdown(wait=False, cancel_futures=True)
        except Exception:
            pass

    # ------------------------------------------------------------------
    # 内部实现
    # ------------------------------------------------------------------
    def _ensure_workers(self, n: int) -> None:
        """确保存活的工作线程数量不少于 n。"""
        with self._workers_lock:
            self._workers = [w for w in self._workers if w.is_alive()]
            missing = max(0, n - len(self._workers))
            for _ in range(missing):
                worker = _Worker(self)
                worker.start()
                self._workers.append(worker)

    def _worker_loop(self, worker: _Worker) -> None:
        """工作线程主循环：取任务 -> 下载 -> 收尾。"""
        while not self._stop_event.is_set():
            if worker.retire_requested():
                break
            # 暂停时等待（暂停同样阻止领取新任务）
            while self._pause_event.is_set() and not self._stop_event.is_set():
                if worker.retire_requested():
                    break
                self._pause_event.wait(0.25)
            if self._stop_event.is_set() or worker.retire_requested():
                break

            try:
                task = self._queue.get(timeout=0.5)
            except queue.Empty:
                continue

            if task.status == DownloadStatus.CANCELED:
                # 领取前就被取消的任务：直接跳过
                self._queue.task_done()
                self._decrement_pending(task)
                continue

            with self._active_lock:
                self._active += 1
            try:
                self._download(task)
            finally:
                with self._active_lock:
                    self._active -= 1
                self._queue.task_done()
                self._decrement_pending(task)

    def _decrement_pending(self, task: DownloadTask) -> None:
        """任务处理完毕（含取消），计数减一并检查是否全部完成。"""
        self._maybe_all_finished(decrement_pending=True)

    def _extraction_finished(self) -> None:
        """一次解压结束，检查是否全部完成。"""
        self._maybe_all_finished(decrement_pending=False)

    def _maybe_all_finished(self, *, decrement_pending: bool) -> None:
        """下载与解压都清空时发出 all_finished 信号。"""
        with self._pending_lock:
            if decrement_pending:
                self._pending = max(0, self._pending - 1)
            else:
                self._extract_pending = max(0, self._extract_pending - 1)
            finished = self._pending == 0 and self._extract_pending == 0
        if finished:
            self.all_finished.emit()

    def _wait_while_paused(self, task: DownloadTask) -> bool:
        """暂停时阻塞等待；任务被取消或全局停止时返回 False。

        进入暂停时把任务状态标记为 PAUSED，恢复时改回 DOWNLOADING，
        让 UI 能直观看到“已暂停”状态。
        """
        entered_paused = False
        while self._pause_event.is_set():
            if task.cancel_requested or self._stop_event.is_set():
                return False
            if not entered_paused:
                task.update(status=DownloadStatus.PAUSED)
                self.task_updated.emit(task)
                entered_paused = True
            self._pause_event.wait(0.25)
        if entered_paused and task.status == DownloadStatus.PAUSED:
            task.update(status=DownloadStatus.DOWNLOADING)
            self.task_updated.emit(task)
        return not (task.cancel_requested or self._stop_event.is_set())

    def _download(self, task: DownloadTask) -> None:
        """下载单个任务：分块写入、暂停/取消检查、失败重试（Range 续传）。"""
        task.update(status=DownloadStatus.DOWNLOADING, error="")
        self.task_updated.emit(task)

        try:
            task.dest_dir.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            task.update(status=DownloadStatus.ERROR, error=f"无法创建目录：{exc}")
            self.task_updated.emit(task)
            return

        last_error = ""
        for attempt in range(1, MAX_DOWNLOAD_RETRIES + 1):
            if not self._wait_while_paused(task) or task.cancel_requested:
                self._finish_canceled(task)
                return

            # 已下载的字节数（用于断点续传）
            try:
                start = task.part_path.stat().st_size if task.part_path.exists() else 0
            except OSError:
                start = 0

            resp = None
            try:
                resp, total, resumed = self._client.open_demo_stream(
                    task.demo, start
                )
                # 服务器可能返回真实格式（如整场 demo 是 .rar），修正扩展名
                self._apply_real_extension(task, resp)
                if not resumed and start > 0:
                    # 服务器不支持 Range：清空临时文件从头下载
                    task.part_path.unlink(missing_ok=True)
                    start = 0
                task.update(total=total)

                downloaded = start
                last_emit = time.monotonic()
                # 打开临时文件（续传追加 / 全新写入）
                with task.part_path.open("ab" if start else "wb") as fh:
                    for chunk in resp.iter_bytes(CHUNK_SIZE):
                        if task.cancel_requested or not self._wait_while_paused(task):
                            self._finish_canceled(task)
                            return
                        fh.write(chunk)
                        downloaded += len(chunk)
                        task.update(downloaded=downloaded)
                        now = time.monotonic()
                        if now - last_emit >= EMIT_INTERVAL:
                            last_emit = now
                            self.task_updated.emit(task)

                # 下载完成：临时文件改名为最终文件
                resp.close()
                resp = None
                task.part_path.replace(task.dest_path)
                task.update(
                    downloaded=task.total_bytes or downloaded,
                    status=DownloadStatus.DONE,
                    error="",
                )
                self.task_updated.emit(task)
                # 提交到独立解压线程池后立即返回，不阻塞本下载线程
                if self._auto_extract:
                    self._submit_extraction(task)
                return

            except Exception as exc:
                # 统一捕获：curl_cffi / httpx / HLTVError / 文件 IO 等都可能抛异常，
                # 一律记录错误并按退避重试（支持 Range 的任务自动断点续传）
                if resp is not None:
                    try:
                        resp.close()
                    except Exception:
                        pass
                last_error = str(exc)
                if attempt < MAX_DOWNLOAD_RETRIES:
                    time.sleep(2**attempt)  # 退避重试

        # 重试耗尽（正常结束 for 循环或意外异常 break 后到达此处）
        if task.cancel_requested or self._stop_event.is_set():
            self._finish_canceled(task)
            return
        task.update(status=DownloadStatus.ERROR, error=last_error)
        self.task_updated.emit(task)

    def _submit_extraction(self, task: DownloadTask) -> None:
        """把解压任务提交到独立解压线程池（不占用下载线程）。"""
        with self._pending_lock:
            self._extract_pending += 1
        try:
            self._extractor.submit(self._run_extraction, task)
        except RuntimeError:  # 线程池已关闭（应用退出中）
            with self._pending_lock:
                self._extract_pending = max(0, self._extract_pending - 1)
            task.mark_extracted(ok=False, error="解压线程池已关闭")
            self.task_updated.emit(task)

    def _run_extraction(self, task: DownloadTask) -> None:
        """在解压线程中执行自动解压；结果记录到任务并刷新 UI。

        解压失败不影响下载结果（任务仍为 DONE），只在状态里提示。
        """
        from .archive import ArchiveError, extract_archive

        try:
            extract_archive(task.dest_path)
        except ArchiveError as exc:
            task.mark_extracted(ok=False, error=str(exc))
        except Exception as exc:  # 意外异常也按解压失败处理
            task.mark_extracted(ok=False, error=f"{type(exc).__name__}: {exc}")
        else:
            task.mark_extracted(ok=True)
        self.task_updated.emit(task)
        self._extraction_finished()

    def _apply_real_extension(self, task: DownloadTask, resp) -> None:
        """按响应推断真实文件扩展名并修正任务文件名。

        HLTV 的整场 demo 是 .rar（早期是 .dem.gz），Content-Disposition
        通常没有，只能从重定向后的最终 URL 推断；推断不到就保持原名。
        """
        real_ext = ""
        # 1) Content-Disposition 里的文件名
        disposition = resp.get_header("Content-Disposition")
        if disposition:
            import re

            m = re.search(r"filename\*?=(?:UTF-8''|\")?([^;\"]+)", disposition, re.I)
            if m:
                name = m.group(1).strip().strip('"')
                ext = Path(name).suffix.lower()
                if 2 <= len(ext) <= 6:
                    real_ext = ext
        # 2) 最终 URL 的扩展名
        if not real_ext:
            final_path = (resp.final_url or "").split("?", 1)[0].split("#", 1)[0]
            ext = Path(final_path).suffix.lower()
            if 2 <= len(ext) <= 6:
                real_ext = ext
        if not real_ext or task.filename.lower().endswith(real_ext):
            return

        # 换扩展名并处理重名（unique_path）
        # 注意：文件名可能是 "xx.dem.gz" 等多段后缀，需全部去掉再拼新后缀
        old_name = task.filename
        stem = old_name.partition(".")[0] if "." in old_name else old_name
        new_filename = stem + real_ext
        new_dest = unique_path(task.dest_dir / new_filename)
        new_part = task.dest_dir / (new_dest.name + ".part")

        try:
            if task.part_path.exists():
                task.part_path.rename(new_part)
        except OSError:
            pass
        task.filename = new_dest.name
        task.dest_path = new_dest
        task.part_path = new_part
        self.task_updated.emit(task)

    def _finish_canceled(self, task: DownloadTask) -> None:
        """取消收尾：删除临时文件，保持 CANCELED 状态。"""
        try:
            task.part_path.unlink(missing_ok=True)
        except OSError:
            pass
        task.update(status=DownloadStatus.CANCELED)
        self.task_updated.emit(task)
