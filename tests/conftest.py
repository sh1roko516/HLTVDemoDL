"""pytest 公共配置：离屏 Qt 应用实例 + 本地 HTTP 测试服务器。"""

from __future__ import annotations

import http.server
import os
import socketserver
import threading

# 必须在导入 PySide6 之前设置离屏平台，避免测试环境弹出真实窗口
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtWidgets import QApplication


@pytest.fixture(scope="session")
def qapp():
    """会话级 QApplication（离屏），供 UI 测试构造控件。"""
    app = QApplication.instance() or QApplication([])
    yield app


# ---------------------------------------------------------------------------
# 本地 HTTP 测试服务器（模拟 demo 下载，支持 Range 断点续传）
# ---------------------------------------------------------------------------
class _RangeHandler(http.server.BaseHTTPRequestHandler):
    """本地测试服务器。

    - /demo/*    返回二进制载荷（模拟 demo 文件）
    - /demozip/* 返回 zip 载荷（测试自动解压）
    - 其余路径   返回文本页面
    """

    payload: bytes = b""
    zip_payload: bytes = b""
    page_text: str = "<html><body><h1>test page</h1></body></html>"

    def log_message(self, *args):  # 静默日志
        pass

    def do_GET(self):  # noqa: N802 - BaseHTTPRequestHandler 接口名
        if self.path.startswith("/demozip"):
            body_data = self.zip_payload
        elif self.path.startswith("/demo"):
            body_data = self.payload
        else:
            # 文本页面（测试页面请求）
            body = self.page_text.encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return

        # 二进制下载（支持 Range 断点续传）
        total = len(body_data)
        start = 0
        status = 200
        range_header = self.headers.get("Range")
        if range_header and range_header.startswith("bytes="):
            spec = range_header[len("bytes="):].split("-")[0]
            if spec.isdigit():
                start = int(spec)
                status = 206

        body = body_data[start:]
        self.send_response(status)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Accept-Ranges", "bytes")
        if status == 206:
            self.send_header("Content-Range", f"bytes {start}-{total - 1}/{total}")
        self.end_headers()
        self.wfile.write(body)


@pytest.fixture()
def file_server():
    """启动本地服务器，payload 为 512KB 的随机数据；返回 (base_url, payload)。"""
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
def zip_url(file_server):
    """构造一个 zip 下载地址，返回 (url, zip_bytes)。"""
    import io
    import zipfile

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("match.dem", b"demo-data")
    data = buf.getvalue()
    _RangeHandler.zip_payload = data
    base_url, _ = file_server
    return f"{base_url}/demozip/match.zip", data
