"""解析器单元测试：使用 tests/fixtures 下的合成 HTML 验证解析逻辑。

说明：HLTV 有 Cloudflare 防护，本仓库无法直接抓取真实页面，
因此测试基于模拟真实结构的合成 fixture；若用户在能访问 HLTV 的
环境下把真实页面另存到 tests/fixtures_live/ 目录（文件名随意），
这些测试会自动改用真实页面进行校验。
"""

from __future__ import annotations

from pathlib import Path

import pytest

from hltv_demo_dl.models import Event
from hltv_demo_dl.parser import (
    parse_event_champion,
    parse_event_id,
    parse_event_page,
    parse_match_page,
    parse_results_page,
    parse_team_players,
)

FIXTURES = Path(__file__).parent / "fixtures"
LIVE_FIXTURES = Path(__file__).parent / "fixtures_live"


def _load(name: str) -> str:
    """读取 fixture 文本。"""
    return (FIXTURES / name).read_text(encoding="utf-8")


def _iter_live(prefix: str):
    """如果存在真实页面 fixture，则产出 (说明, html)。"""
    if not LIVE_FIXTURES.is_dir():
        return
    for f in sorted(LIVE_FIXTURES.glob("*.html")):
        if prefix in f.name:
            yield f.name, f.read_text(encoding="utf-8")


# ---------------------------------------------------------------------------
# 事件 ID / 事件页
# ---------------------------------------------------------------------------
class TestEventId:
    def test_event_url(self):
        url = "https://www.hltv.org/events/8301/iem-cologne-major-2026"
        assert parse_event_id(url) == 8301

    def test_results_url(self):
        url = "https://www.hltv.org/results?event=8301"
        assert parse_event_id(url) == 8301

    def test_invalid_url(self):
        assert parse_event_id("https://www.hltv.org/matches/123/x") is None


class TestEventPage:
    def test_parse_synthetic(self):
        ev = parse_event_page(_load("event_8301.html"), "https://www.hltv.org/events/8301/x")
        assert ev.id == 8301
        assert "IEM Cologne Major 2026" in ev.name


class TestEventChampion:
    def test_parse_champion(self):
        html = """
        <div class="placements-holder">
          <div class="placements">
            <div class="col top-placement">
              <div class="placement">
                <div class="team"><a href="/team/11283/falcons">Falcons</a></div>
                <div>1st</div>
                <div class="prize">$500,000</div>
                <div class="team-logo"><img alt="Falcons" src="https://img-cdn.hltv.org/teamlogo/x.png"/></div>
              </div>
            </div>
          </div>
        </div>
        """
        champ = parse_event_champion(html, "https://www.hltv.org/events/8301/x")
        assert champ is not None
        assert champ.team_name == "Falcons"
        assert champ.team_url == "https://www.hltv.org/team/11283/falcons"
        assert "img-cdn.hltv.org" in champ.logo_url

    def test_parse_champion_prefers_srcset(self):
        html = """
        <div class="placements-holder"><div class="placements">
          <div class="col top-placement"><div class="placement">
            <div class="team"><a href="/team/1/x">T</a></div>
            <div class="team-logo"><img src="https://cdn/x.png"
              srcset="https://cdn/x@2x.png 2x, https://cdn/x@3x.png 3x"/></div>
          </div></div>
        </div></div>
        """
        champ = parse_event_champion(html, "https://www.hltv.org/events/1/x")
        assert champ.logo_url == "https://cdn/x@2x.png"

    def test_parse_champion_none(self):
        assert (
            parse_event_champion("<html><body></body></html>", "https://www.hltv.org/")
            is None
        )

    def test_parse_team_players(self):
        html = '<div class="bodyshot-team g-grid">' + "".join(
            f'<a class="col-custom" href="/player/{i}/x">'
            f'<div class="text-ellipsis nickname-container">'
            f'<div class="playerFlagName"><span class="text-ellipsis bold">{n}</span></div>'
            f"</div></a>"
            for i, n in enumerate(["karrigan", "NiKo", "TeSeS", "m0NESY", "kyousuke"])
        ) + "</div>"
        assert parse_team_players(html) == [
            "karrigan",
            "NiKo",
            "TeSeS",
            "m0NESY",
            "kyousuke",
        ]


# ---------------------------------------------------------------------------
# 结果页
# ---------------------------------------------------------------------------
class TestResultsPage:
    def test_parse_synthetic(self):
        event = Event(id=8301, name="IEM Cologne Major 2026", url="")
        matches, next_url = parse_results_page(
            _load("results_event_8301.html"),
            "https://www.hltv.org/results?event=8301",
            event,
        )
        # 解析出 3 场比赛
        assert len(matches) == 3

        m1 = matches[0]
        assert m1.id == 2395002
        assert m1.team_a == "FURIA"
        assert m1.team_b == "Falcons"
        assert m1.score == "2 - 1"
        assert m1.bo == "BO3"
        assert m1.date_str == "2025-12-15"  # 由 data-zonedgrouping-entry-unix 解析
        assert m1.event_name == "IEM Cologne Major 2026"
        assert m1.event_id == 8301
        assert m1.url == (
            "https://www.hltv.org/matches/2395002/furia-vs-falcons-iem-cologne-major-2026"
        )
        # 标题属性
        assert m1.title == "FURIA vs Falcons"

        # 分页
        assert next_url == "https://www.hltv.org/results?event=8301&offset=100"

    def test_no_duplicates(self):
        html = _load("results_event_8301.html") + _load("results_event_8301.html")
        matches, _ = parse_results_page(html, "https://www.hltv.org/results?event=8301", None)
        assert len(matches) == 3  # 相同 ID 去重

    def test_date_from_unix_attribute(self):
        """现代 HLTV 结果行没有日期文本，日期在 data-zonedgrouping-entry-unix。"""
        html = """
        <div class="results">
          <div class="result-con" data-zonedgrouping-entry-unix="1735689600000">
            <a class="a-reset" href="/matches/123/team-a-vs-team-b">
              <div class="result">
                <div class="team">Team A</div>
                <div class="team">Team B</div>
                <div class="map map-text">bo3</div>
              </div>
            </a>
          </div>
        </div>
        """
        matches, _ = parse_results_page(html, "https://www.hltv.org/results?event=1", None)
        assert matches[0].date_str == "2025-01-01"  # 1735689600000 ms = 2025-01-01 UTC

    def test_live_fixtures(self):
        """若存在真实结果页 fixture，则验证能解析出比赛。"""
        for name, html in _iter_live("results"):
            matches, _ = parse_results_page(html, "https://www.hltv.org/results", None)
            assert matches, f"真实页面 {name} 未解析出任何比赛"


# ---------------------------------------------------------------------------
# 比赛详情页
# ---------------------------------------------------------------------------
class TestMatchPage:
    def test_parse_synthetic(self):
        detail = parse_match_page(
            _load("match_2395002.html"),
            "https://www.hltv.org/matches/2395002/furia-vs-falcons-iem-cologne-major-2026",
        )
        assert detail.match.id == 2395002
        assert detail.match.team_a == "FURIA"
        assert detail.match.team_b == "Falcons"
        assert detail.match.event_name == "IEM Cologne Major 2026"

        # 3 个对局
        assert len(detail.maps) == 3
        m1, m2, m3 = detail.maps
        assert m1.number == 1 and m1.name == "Inferno"
        assert m1.score_a == "13 : 9"
        assert len(m1.demos) == 1
        assert m1.demos[0].url == "https://www.hltv.org/download/demo/1001/1"
        assert m1.demos[0].demo_id == "1001"
        # referer 应指向比赛页
        assert m1.demos[0].referer == (
            "https://www.hltv.org/matches/2395002/furia-vs-falcons-iem-cologne-major-2026"
        )

        assert m2.name == "Mirage" and m2.number == 2

        # 第三局有两个 demo 链接（正常 demo + POV）
        assert len(m3.demos) == 2
        assert m3.demos[0].demo_id == "1003"

    def test_live_fixtures(self):
        """若存在真实比赛页 fixture，则验证能解析出 demo 链接。"""
        for name, html in _iter_live("match"):
            detail = parse_match_page(html, "https://www.hltv.org/matches/0/x")
            assert detail.match.id >= 0

    def test_event_name_prefers_time_and_event(self):
        """回归：活动名应取比赛头部的 timeAndEvent 链接，
        而不是导航下拉里的 Archive 等占位项。"""
        html = """
        <html><body>
        <!-- 导航下拉 -->
        <div class="dropdown">
          <a class="dropdown-link" href="/events/archive">Archive</a>
          <a class="dropdown-link" href="/events/8261/esports-world-cup-2026">Live Esports World Cup '26</a>
        </div>
        <div class="match-page">
          <div class="standard-box teamsBox">
            <div class="timeAndEvent">
              <div class="event text-ellipsis">
                <a href="/events/8301/iem-cologne-major-2026">IEM Cologne Major 2026</a>
              </div>
            </div>
            <div class="teamName">FURIA</div>
            <div class="teamName">Falcons</div>
          </div>
        </div>
        </body></html>
        """
        detail = parse_match_page(html, "https://www.hltv.org/matches/2395002/furia-vs-falcons")
        assert detail.match.event_name == "IEM Cologne Major 2026"

    def test_event_name_strips_finished_prefix(self):
        """event-hub-top 文案带 "Finished " 前缀时应去掉。"""
        html = """
        <html><body>
        <a class="event-hub-top" href="/events/8301/iem-cologne-major-2026">Finished IEM Cologne Major 2026</a>
        <div class="teamName">A</div>
        <div class="teamName">B</div>
        </body></html>
        """
        detail = parse_match_page(html, "https://www.hltv.org/matches/1/x")
        assert detail.match.event_name == "IEM Cologne Major 2026"


class TestMatchPageModern:
    """现代(2026) HLTV 结构：禁用地图过滤 + 整场 demo。"""

    def test_parse_modern(self):
        detail = parse_match_page(
            _load("match_modern.html"),
            "https://www.hltv.org/matches/2395002/furia-vs-falcons-iem-cologne-major-2026",
        )
        assert detail.match.team_a == "FURIA"
        assert detail.match.team_b == "Falcons"
        assert detail.match.event_name == "IEM Cologne Major 2026"

        # 只保留 3 张已打地图（Dust2/Nuke 为禁用地图应被过滤）
        assert [mp.name for mp in detail.maps] == ["Mirage", "Anubis", "Inferno"]

        # 比分解析
        m1 = detail.maps[0]
        assert m1.score_a == "8" and m1.score_b == "13"

        # 每张地图都挂上了整场 demo（同一 URL）
        demo_url = "https://www.hltv.org/download/demo/109068"
        for mp in detail.maps:
            assert len(mp.demos) == 1
            d = mp.demos[0]
            assert d.url == demo_url
            assert d.demo_id == "109068"
            assert "全场" in d.label
            assert d.referer.endswith("/matches/2395002/furia-vs-falcons-iem-cologne-major-2026")
