"""开发辅助：真实数据验证下载目录结构与默认扩展名。"""
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from hltv_demo_dl.config import AppConfig
from hltv_demo_dl.hltv_client import HLTVClient
from hltv_demo_dl.utils import sanitize_filename

cfg = AppConfig(path=Path(tempfile.mkdtemp()) / "c.json")
cfg.save_dir = Path(tempfile.mkdtemp()) / "downloads"
client = HLTVClient(cfg)
try:
    event = client.get_event("https://www.hltv.org/events/8301/iem-cologne-major-2026")
    matches = client.list_matches(event)
    detail = client.get_match_detail(matches[0].url)
    print("活动:", event.name)
    print("比赛:", detail.match.title)

    # 与主窗口 _build_tasks 相同的目录计算
    event_name = detail.match.event_name or event.name
    event_dir = cfg.save_dir / sanitize_filename(event_name)
    match_dir = event_dir / sanitize_filename(detail.match.title)
    demo = detail.maps[0].demos[0]
    ext = ".rar" if "全场" in demo.label else ".dem.gz"
    print("demo 类型:", demo.label, "| 默认扩展名:", ext)
    print("目录结构:", match_dir / (sanitize_filename(detail.match.title) + ext))
    print("期望结构: [下载目录]/[活动名]/[比赛名]/[归档文件]")
finally:
    client.close()
