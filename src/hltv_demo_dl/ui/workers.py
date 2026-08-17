"""后台任务辅助：把耗时的网络解析放进线程池，结果通过信号回传主线程。

用法：
    runner = TaskRunner(client.get_match_detail, url)
    runner.signals.done.connect(self._on_loaded)     # 参数: 结果对象
    runner.signals.error.connect(self._on_error)     # 参数: 错误文本
    QThreadPool.globalInstance().start(runner)

任务函数可以声明一个可选的 progress 参数（形如 fn(progress=...)），
调用 progress("正在解析...") 即可把进度文本推送到主线程。
"""

from __future__ import annotations

import traceback
from typing import Any, Callable

from PySide6.QtCore import QObject, QRunnable, Signal


class WorkerSignals(QObject):
    """TaskRunner 发出的信号（在工作线程中 emit，自动排队到主线程）。"""

    done = Signal(object)      # 任务成功：携带返回值
    error = Signal(str)        # 任务失败：携带错误信息
    progress = Signal(str)     # 进度提示文本（可选）


class TaskRunner(QRunnable):
    """在后台线程运行一个函数并广播结果。"""

    def __init__(
        self,
        fn: Callable[..., Any],
        *args: Any,
        on_progress: Callable[[str], None] | None = None,
        **kwargs: Any,
    ) -> None:
        super().__init__()
        self.fn = fn
        self.args = args
        self.kwargs = kwargs
        # 若任务函数需要上报进度，默认提供一个发射信号的 progress 参数
        self.kwargs.setdefault("progress", self._emit_progress)
        self.signals = WorkerSignals()
        if on_progress is not None:
            self.signals.progress.connect(on_progress)

    def _emit_progress(self, message: str) -> None:
        """把进度文本转发为信号（由工作线程调用）。"""
        self.signals.progress.emit(message)

    def run(self) -> None:
        try:
            result = self.fn(*self.args, **self.kwargs)
        except Exception as exc:  # 任何异常都转成错误信号，避免线程静默崩溃
            self.signals.error.emit(f"{exc}\n\n{traceback.format_exc(limit=3)}")
        else:
            self.signals.done.emit(result)
