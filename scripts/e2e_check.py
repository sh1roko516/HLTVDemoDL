"""开发辅助：真实环境验证“活动解析 + 比赛列表”完整流程。"""
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from hltv_demo_dl.config import AppConfig
from hltv_demo_dl.hltv_client import HLTVClient

cfg = AppConfig(path=Path(tempfile.mkdtemp()) / "c.json")
client = HLTVClient(cfg)
try:
    t0 = time.time()
    event = client.get_event("https://www.hltv.org/events/8301/iem-cologne-major-2026")
    print(f"活动解析 OK: 《{event.name}》 (id={event.id})")
    t1 = time.time()
    matches = client.list_matches(event)
    print(f"比赛列表 OK: {len(matches)} 场（{time.time() - t1:.1f}s）")
    for m in matches[:3]:
        print("  -", m.id, m.title, "|", m.date_str, "|", m.bo, "|", m.score)
    print(f"总计耗时 {time.time() - t0:.1f}s")
finally:
    client.close()
