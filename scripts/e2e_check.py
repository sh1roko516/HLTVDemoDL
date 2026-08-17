"""开发辅助：真实环境端到端验证（浏览器兜底 + 解析 + demo 下载）。"""
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from hltv_demo_dl.config import AppConfig
from hltv_demo_dl.hltv_client import HLTVClient

cfg = AppConfig(path=Path(tempfile.mkdtemp()) / "c.json")
cfg.http_backend = "auto"
client = HLTVClient(cfg)
print("backend:", client.backend_label)
try:
    # 1) 比赛详情（比赛页会被 Cloudflare 挑战 → 浏览器兜底）
    t0 = time.time()
    detail = client.get_match_detail(
        "https://www.hltv.org/matches/2395002/furia-vs-falcons-iem-cologne-major-2026"
    )
    print(f"比赛详情 OK（{time.time() - t0:.1f}s）: {detail.match.team_a} vs {detail.match.team_b}")
    print("对局:", [(m.name, m.score_a, m.score_b) for m in detail.maps])

    # 2) 真实下载前 1MB 验证（demo 路径无挑战）
    demo = detail.maps[0].demos[0]
    print("首个 demo:", demo.demo_id, demo.label, demo.url)
    resp, total, resumed = client.open_demo_stream(demo)
    data = b"".join(resp.iter_bytes(1024 * 1024))
    resp.close()
    print(f"下载验证 OK: 总大小 {total / 1024 / 1024:.0f}MB, 本次读到 {len(data) / 1024 / 1024:.1f}MB")
finally:
    client.close()
