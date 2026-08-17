"""开发辅助：真实数据验证队名解析 + 本地状态目录匹配。"""
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from hltv_demo_dl.config import AppConfig
from hltv_demo_dl.hltv_client import HLTVClient
from hltv_demo_dl.ui.main_window import MainWindow

cfg = AppConfig(path=Path(tempfile.mkdtemp()) / "c.json")
cfg.save_dir = Path(tempfile.mkdtemp()) / "downloads"
client = HLTVClient(cfg)
try:
    event = client.get_event("https://www.hltv.org/events/8301/iem-cologne-major-2026")
    matches = client.list_matches(event)
    print("前 3 场标题:", [(m.id, m.title) for m in matches[:3]])
    assert "furia-vs-falcons" not in matches[0].title, "标题仍是 slug！"
    print("队名解析 OK")

    # 模拟已下载目录 + 本地状态检查
    from PySide6.QtWidgets import QApplication
    import os
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    app = QApplication([])
    win = MainWindow(cfg)
    win.current_event = event
    win._fill_match_table(matches)
    m0 = matches[0]
    match_dir = win._match_dir(m0)
    match_dir.mkdir(parents=True)
    (match_dir / "demo.rar").write_bytes(b"x")
    win._refresh_local_status()
    text = win.match_table.item(0, 5).text()
    print("本地状态标记:", "YES" if text else "NO", "| tooltip:", win.match_table.item(0, 5).toolTip())
    assert text, "本地状态未标记！"
    print("本地状态识别 OK")
    win.close()
finally:
    client.close()
