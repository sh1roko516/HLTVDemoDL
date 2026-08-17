"""辅助脚本：抓取 HLTV 真实页面保存为测试 fixture（用于本机调试解析器）。

用法（在能正常访问 HLTV 的网络环境下）：
    uv run python scripts/save_fixtures.py
    uv run python scripts/save_fixtures.py --event 8301

保存位置：tests/fixtures_live/，测试会自动发现并校验这些真实页面。
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

# 允许以 `python scripts/save_fixtures.py` 方式直接运行
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from hltv_demo_dl.config import AppConfig  # noqa: E402
from hltv_demo_dl.hltv_client import HLTVClient  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description="抓取 HLTV 页面保存为测试 fixture")
    parser.add_argument("--event", type=int, default=8301, help="活动 ID")
    parser.add_argument(
        "--match", type=int, default=None, help="可选的比赛 ID（抓取比赛详情页）"
    )
    parser.add_argument(
        "--out", type=Path, default=Path("tests/fixtures_live"), help="输出目录"
    )
    args = parser.parse_args()

    client = HLTVClient(AppConfig.load())
    out = args.out
    out.mkdir(parents=True, exist_ok=True)

    # 1. 活动页
    event_url = f"https://www.hltv.org/events/{args.event}/"
    print(f"抓取活动页：{event_url}")
    html = client.fetch_html(event_url)
    (out / f"event_{args.event}.html").write_text(html, encoding="utf-8")

    # 2. 结果页（比赛列表，第一页）
    results_url = f"https://www.hltv.org/results?event={args.event}"
    print(f"抓取结果页：{results_url}")
    html = client.fetch_html(results_url)
    (out / f"results_event_{args.event}.html").write_text(html, encoding="utf-8")

    # 3. 比赛详情页
    if args.match:
        match_url = f"https://www.hltv.org/matches/{args.match}/"
        print(f"抓取比赛页：{match_url}")
        html = client.fetch_html(match_url)
        (out / f"match_{args.match}.html").write_text(html, encoding="utf-8")

    client.close()
    print(f"完成，fixture 已保存到 {out.resolve()}")
    print("运行 `uv run pytest tests -v` 即可用真实页面校验解析器。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
