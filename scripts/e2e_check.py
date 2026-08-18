"""开发辅助：真实环境验证冠军信息解析与徽标下载。"""
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from hltv_demo_dl.config import AppConfig
from hltv_demo_dl.hltv_client import HLTVClient

cfg = AppConfig(path=Path(tempfile.mkdtemp()) / "c.json")
client = HLTVClient(cfg)
try:
    event, champion = client.get_event_full(
        "https://www.hltv.org/events/8301/iem-cologne-major-2026"
    )
    print("活动:", event.name)
    if champion:
        print("冠军:", champion.team_name)
        print("战队页:", champion.team_url)
        champion.players = client.get_team_players(champion.team_url)
        print("选手:", champion.players)
        assert len(champion.players) == 5, f"应 5 名选手，实际 {len(champion.players)}"
        data = client.fetch_bytes(champion.logo_url)
        print("徽标下载:", len(data), "字节")
        assert len(data) > 100
        print("冠军解析 OK")
    else:
        print("无冠军信息（活动可能未结束）")
finally:
    client.close()
