"""网络客户端测试：后端选择、页面请求与 demo 流式下载（本地服务器）。"""

from __future__ import annotations

from pathlib import Path

from hltv_demo_dl.config import AppConfig
from hltv_demo_dl.hltv_client import HLTVClient
from hltv_demo_dl.models import DemoLink

# 参与测试的网络后端：auto（优先 curl_cffi 浏览器指纹）/ httpx
BACKENDS = ["auto", "httpx"]


def _make_config(tmp_path: Path, backend: str = "auto") -> AppConfig:
    cfg = AppConfig(path=tmp_path / "config.json")
    cfg.save_dir = tmp_path
    cfg.http_backend = backend
    cfg.concurrent = 2
    return cfg


class TestBackendSelection:
    def test_auto_prefers_curl_cffi(self, tmp_path):
        """auto 模式下应优先解析为 curl_cffi（已安装时）。"""
        client = HLTVClient(_make_config(tmp_path, "auto"))
        try:
            assert client.backend_label == "curl_cffi"
        finally:
            client.close()

    def test_force_httpx(self, tmp_path):
        client = HLTVClient(_make_config(tmp_path, "httpx"))
        try:
            assert client.backend_label == "httpx"
        finally:
            client.close()

    def test_force_curl_cffi(self, tmp_path):
        client = HLTVClient(_make_config(tmp_path, "curl_cffi"))
        try:
            assert client.backend_label == "curl_cffi"
        finally:
            client.close()


class TestPageRequest:
    def test_fetch_html(self, tmp_path, file_server):
        """两个后端都应能抓取文本页面。"""
        base_url, _ = file_server
        for backend in BACKENDS:
            hc = HLTVClient(_make_config(tmp_path, backend))
            try:
                html = hc.fetch_html(f"{base_url}/page")
                assert "test page" in html
            finally:
                hc.close()


class TestEventFlow:
    def test_list_matches_uses_absolute_url(self, tmp_path, monkeypatch):
        """回归：list_matches 必须使用绝对 URL（curl_cffi 无 base_url）。"""
        from pathlib import Path

        from hltv_demo_dl.models import Event

        fixture = (
            Path(__file__).parent
            / "fixtures"
            / "results_event_8301.html"
        ).read_text(encoding="utf-8")

        client = HLTVClient(_make_config(tmp_path, "httpx"))
        requested: list[str] = []

        def fake_request(url: str) -> str:
            requested.append(url)
            return fixture

        monkeypatch.setattr(client, "_request_html", fake_request)
        matches = client.list_matches(Event(id=8301, name="IEM Cologne Major 2026", url=""))
        # 第一页必须是绝对 URL
        assert requested[0] == "https://www.hltv.org/results?event=8301"
        # fixture 里 3 场比赛，翻页去重后仍是 3 场
        assert len(matches) == 3
        assert all(m.event_id == 8301 for m in matches)
        client.close()


class TestDemoStream:
    def test_download_via_client(self, tmp_path, file_server):
        """直接用客户端下载流，验证 Range 续传与内容完整性。"""
        base_url, payload = file_server
        for backend in BACKENDS:
            hc = HLTVClient(_make_config(tmp_path, backend))
            try:
                demo = DemoLink(url=f"{base_url}/demo/1", label="Demo")
                # 从头下载
                resp, total, resumed = hc.open_demo_stream(demo)
                chunks = b"".join(resp.iter_bytes(64 * 1024))
                resp.close()
                assert total == len(payload)
                assert not resumed
                assert chunks == payload

                # 断点续传：从 100KB 处继续
                resp2, total2, resumed2 = hc.open_demo_stream(
                    demo, range_start=100 * 1024
                )
                rest = b"".join(resp2.iter_bytes(64 * 1024))
                resp2.close()
                assert resumed2
                assert total2 == len(payload)
                assert rest == payload[100 * 1024:]
            finally:
                hc.close()
