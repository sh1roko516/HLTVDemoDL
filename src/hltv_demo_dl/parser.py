"""HLTV 页面解析器：把 HTML 解析为 models 中的数据结构。

设计要点：
- 所有解析函数都是纯函数（输入 HTML 文本 + 页面 URL，输出模型），
  便于用 fixture 做单元测试，也便于 HLTV 改版后单独调整选择器。
- 选择器尽量采用“多级兜底”策略：首选精确结构，失败时退回更宽的
  选择器，降低改版带来的解析失败概率。
"""

from __future__ import annotations

import re
from datetime import datetime, timezone
from urllib.parse import urljoin

from bs4 import BeautifulSoup, Tag

from .models import Champion, DemoLink, Event, MapGame, Match, MatchDetail

# ---------------------------------------------------------------------------
# 正则
# ---------------------------------------------------------------------------
_EVENT_ID_RE = re.compile(r"/events/(\d+)", re.I)
_EVENT_QUERY_RE = re.compile(r"[?&]event=(\d+)", re.I)
_MATCH_ID_RE = re.compile(r"/matches/(\d+)", re.I)
_DEMO_ID_RE = re.compile(r"/download/demo/(\d+)", re.I)
_BO_RE = re.compile(r"\b(bo\d+)\b", re.I)
_SCORE_RE = re.compile(r"(\d+)\s*[:.-]\s*(\d+)")

# 事件页标题的候选选择器（HLTV 改版时按顺序兜底）
_EVENT_TITLE_SELECTORS = [
    "h1.eventname",
    "h1.event-headline",
    "h1",
    ".event-headline",
    "title",
]
# 结果页比赛行的候选选择器（按优先级）
_MATCH_ROW_SELECTORS = [
    "div.result-con a.result[href*='/matches/']",
    "div.result-con a[href*='/matches/']",
    "a.result[href*='/matches/']",
    "a[href*='/matches/']",
]
# 比赛页地图容器的候选选择器
_MAP_HOLDER_SELECTORS = ["div.mapholder", "div.map-holder", "div.map-stats"]


# ---------------------------------------------------------------------------
# 小工具
# ---------------------------------------------------------------------------
def _text(el: Tag | None) -> str:
    """取元素的去除空白后的文本；元素为空返回空串。"""
    if el is None:
        return ""
    return re.sub(r"\s+", " ", el.get_text(" ", strip=True)).strip()


def _team_name(el: Tag | None) -> str:
    """取队伍名：div 取文本，img 取 alt 属性。"""
    if el is None:
        return ""
    if el.name == "img":
        return (el.get("alt") or "").strip()
    return _text(el)


def _abs(base_url: str, href: str | None) -> str:
    """把相对链接拼成绝对链接。"""
    if not href:
        return ""
    return urljoin(base_url, href.strip())


def _closest(el: Tag, predicate) -> Tag | None:
    """向上查找最近的满足条件的祖先节点。"""
    node = el.parent
    while node is not None:
        if predicate(node):
            return node
        node = node.parent
    return None


def _has_class_containing(el: Tag, fragment: str) -> bool:
    """节点的 class 属性中是否包含某个片段。"""
    classes = el.attrs.get("class") or []
    return any(fragment in c for c in classes)


def _soup(html: str) -> BeautifulSoup:
    """解析 HTML（lxml 优先，缺依赖时退回 html.parser）。"""
    try:
        return BeautifulSoup(html, "lxml")
    except Exception:  # pragma: no cover - 仅当 lxml 不可用时触发
        return BeautifulSoup(html, "html.parser")


# ---------------------------------------------------------------------------
# 事件
# ---------------------------------------------------------------------------
def parse_event_id(url: str) -> int | None:
    """从 URL 中提取活动 ID。

    支持两种格式：
      https://www.hltv.org/events/8301/iem-cologne-major-2026
      https://www.hltv.org/results?event=8301
    """
    m = _EVENT_ID_RE.search(url) or _EVENT_QUERY_RE.search(url)
    return int(m.group(1)) if m else None


def parse_event_page(html: str, url: str) -> Event:
    """解析活动页面，得到活动名称。"""
    soup = _soup(html)
    name = ""
    for selector in _EVENT_TITLE_SELECTORS:
        el = soup.select_one(selector)
        if el and _text(el):
            name = _text(el)
            break
    if not name:
        # 最后兜底：用 URL slug 的最后一段
        name = url.rstrip("/").rsplit("/", 1)[-1].replace("-", " ")
    event_id = parse_event_id(url)
    return Event(id=event_id or 0, name=name, url=url)


def parse_event_champion(html: str, page_url: str) -> Champion | None:
    """解析活动页的冠军队伍（1st 名次区块）。

    结构：.placements-holder > .placements > .col.top-placement > .placement
    内含队伍链接（.team a）与徽标（.team-logo img）。
    解析不到（如活动未结束）时返回 None。
    """
    soup = _soup(html)
    holder = soup.select_one(
        ".placements-holder .placements .col.top-placement .placement"
    ) or soup.select_one(".col.top-placement .placement")
    if holder is None:
        return None

    team_el = holder.select_one(".team a")
    name = _text(team_el) if team_el is not None else ""
    if not name:
        return None

    team_url = _abs(page_url, team_el.get("href")) if team_el is not None else ""

    logo_url = ""
    logo_el = holder.select_one(".team-logo img")
    if logo_el is not None:
        # 优先 srcset 里的 2x 图（更大），否则用 src
        srcset = logo_el.get("srcset") or ""
        if srcset:
            first = srcset.split(",")[0].strip().split(" ")[0]
            logo_url = _abs(page_url, first)
        else:
            logo_url = _abs(page_url, logo_el.get("src") or "")

    return Champion(team_name=name, team_url=team_url, logo_url=logo_url)


def parse_team_players(html: str) -> list[str]:
    """解析战队页的当前阵容选手代号。

    结构：.bodyshot-team 内每个选手是 a.col-custom，
    代号在 .text-ellipsis.bold 里，按页面顺序即阵容顺序。
    """
    soup = _soup(html)
    return [
        nick
        for nick in (
            _text(el)
            for el in soup.select(".bodyshot-team a .text-ellipsis.bold")
        )
        if nick
    ]


# ---------------------------------------------------------------------------
# 结果页（比赛列表）
# ---------------------------------------------------------------------------
def _parse_row_date(row: Tag, fallback: str = "") -> str:
    """取比赛行所在分组（results-sublist）头部的日期文本。

    结果页按天分组：分组容器里先是一个带日期的头部，之后是若干
    result-con。因此需要向上找到分组容器，再取其内部的头部。

    现代 HLTV 没有头部元素，日期在 result-con 的
    data-zonedgrouping-entry-unix 毫秒时间戳属性里，一并兜底解析。
    """
    group = _closest(row, lambda n: _has_class_containing(n, "results-sublist"))
    if group is not None:
        header = group.select_one(".results-sublist-header")
        if header is not None:
            date_el = header.select_one(".date") or header
            text = _text(date_el)
            if text:
                return text
    # 兜底：data-zonedgrouping-entry-unix 毫秒时间戳 -> YYYY-MM-DD
    con = _closest(row, lambda n: bool(n.attrs.get("data-zonedgrouping-entry-unix")))
    if con is not None:
        try:
            unix_ms = int(con.attrs["data-zonedgrouping-entry-unix"])
            return datetime.fromtimestamp(unix_ms / 1000, tz=timezone.utc).strftime(
                "%Y-%m-%d"
            )
        except (ValueError, OSError, OverflowError):
            pass
    return fallback


def parse_results_page(
    html: str,
    page_url: str,
    event_hint: Event | None = None,
) -> tuple[list[Match], str | None]:
    """解析结果页。

    返回 (比赛列表, 下一页URL或None)。比赛按页面出现顺序去重。
    """
    soup = _soup(html)
    rows: list[Tag] = []
    for selector in _MATCH_ROW_SELECTORS:
        rows = soup.select(selector)
        if rows:
            break

    matches: list[Match] = []
    seen: set[int] = set()
    for row in rows:
        href = row.get("href") or ""
        m = _MATCH_ID_RE.search(href)
        if not m:
            continue
        match_id = int(m.group(1))
        if match_id in seen:
            continue
        seen.add(match_id)

        # 队伍名：兼容新旧两种结构。
        # 现代结果页行内是 div.team（文本）+ img[alt]（队名）；老结构是 .teamName。
        team_els = (
            row.select(".teamName")
            or row.select(".team")
            or row.select("img[alt]")
        )
        team_a = _team_name(team_els[0]) if team_els else ""
        team_b = _team_name(team_els[-1]) if len(team_els) > 1 else ""

        score_el = row.select_one(".result-score")
        score = _text(score_el)

        # 赛制：.bestof 元素或行内文本正则
        bo_el = row.select_one(".bestof")
        bo = (_text(bo_el) or "").upper()
        if not bo:
            bo_m = _BO_RE.search(row.get_text(" ", strip=True))
            bo = bo_m.group(1).upper() if bo_m else ""

        # 活动名：行内活动链接文本，否则用 hint
        event_el = row.select_one("a[href*='/events/']")
        event_name = _text(event_el) or (event_hint.name if event_hint else "")

        matches.append(
            Match(
                id=match_id,
                url=_abs(page_url, href),
                team_a=team_a,
                team_b=team_b,
                date_str=_parse_row_date(row),
                bo=bo,
                score=score,
                event_id=event_hint.id if event_hint else None,
                event_name=event_name,
            )
        )

    next_url = _parse_next_page(soup, page_url)
    return matches, next_url


def _parse_next_page(soup: BeautifulSoup, page_url: str) -> str | None:
    """解析分页的“下一页”链接。

    优先找 .pagination-next；否则在所有带 offset= 的分页按钮里选
    offset 大于当前页且最小的那个。
    """
    next_el = soup.select_one("a.pagination-next")
    if next_el is not None:
        href = next_el.get("href")
        if href:
            return _abs(page_url, href)

    # 当前页的 offset（没有则为 0）
    cur = 0
    cm = re.search(r"[?&]offset=(\d+)", page_url)
    if cm:
        cur = int(cm.group(1))

    candidates: list[tuple[int, str]] = []
    for btn in soup.select("a.pagination-button[href*='offset=']"):
        href = btn.get("href") or ""
        m = re.search(r"[?&]offset=(\d+)", href)
        if m and int(m.group(1)) > cur:
            candidates.append((int(m.group(1)), _abs(page_url, href)))
    if not candidates:
        return None
    candidates.sort()
    return candidates[0][1]


# ---------------------------------------------------------------------------
# 比赛详情页（对局列表）
# ---------------------------------------------------------------------------
def _parse_demo_links(container: Tag, page_url: str) -> list[DemoLink]:
    """从容器里收集所有 /download/demo/ 链接并去重。"""
    out: list[DemoLink] = []
    seen: set[str] = set()
    for a in container.select("a[href*='/download/demo']"):
        href = a.get("href") or ""
        if not href:
            continue
        url = _abs(page_url, href)
        if url in seen:
            continue
        seen.add(url)
        m = _DEMO_ID_RE.search(href)
        label = _text(a) or ("POV demo" if "/pov" in href.lower() else "Demo")
        out.append(
            DemoLink(
                url=url,
                label=label,
                demo_id=m.group(1) if m else "",
                referer=page_url,  # 下载时带上来源页做 Referer
            )
        )
    return out


def _parse_map_holder(holder: Tag, index: int, page_url: str) -> MapGame | None:
    """解析单个地图容器；禁用（veto）的地图返回 None。

    现代 HLTV 结构：.mapholder 内 .mapname 为地图名，
    两队比分在 .results-team-score；未打地图（vetoed）没有 .played
    标记且比分为 “-”，应被过滤。
    """
    name_el = holder.select_one(".mapname")
    name = _text(name_el) if name_el else f"地图 {index}"

    # 两队比分（.results-team-score 是主要来源，其余为历史布局兜底）
    score_els = holder.select(".results-team-score")
    score_a = _text(score_els[0]) if score_els else ""
    score_b = _text(score_els[-1]) if len(score_els) > 1 else ""
    if not score_a and not score_b:
        score_el = holder.select_one(".map-score") or holder.select_one(
            ".map-result-score"
        )
        if score_el is not None:
            score_a = _text(score_el)
        if not score_a:
            sm = _SCORE_RE.search(holder.get_text(" ", strip=True))
            if sm:
                score_a, score_b = sm.group(1), sm.group(2)

    demos = _parse_demo_links(holder, page_url)

    # 过滤禁用地图：没有已打标记、没有数字比分、也没有 demo 链接
    played = holder.select_one(".played")
    has_numeric_scores = any(
        re.fullmatch(r"\d+", s) for s in (score_a, score_b) if s
    )
    if played is None and not has_numeric_scores and not demos:
        return None

    return MapGame(
        number=index,
        name=name,
        score_a=score_a if score_a not in ("-", "") else "",
        score_b=score_b if score_b not in ("-", "") else "",
        demos=demos,
    )


def _first_real_event_link(soup: BeautifulSoup) -> Tag | None:
    """兜底：取页面上第一个“真实”的活动链接。

    排除导航下拉（class 含 dropdown，如 Archive / Live ...）与
    /events/archive 这类非具体赛事链接。
    """
    for a in soup.select("a[href*='/events/']"):
        href = a.get("href") or ""
        classes = " ".join(a.get("class") or [])
        if "dropdown" in classes:
            continue
        if href.rstrip("/").endswith("/archive") or href.rstrip("/").endswith(
            "/archive/"
        ):
            continue
        return a
    return None


def _is_within_any(anchor: Tag, holders: list[Tag]) -> bool:
    """判断锚点是否位于任一地图容器内部。"""
    for holder in holders:
        node = anchor.parent
        while node is not None:
            if node is holder:
                return True
            node = node.parent
    return False


def parse_match_page(html: str, match_url: str) -> MatchDetail:
    """解析比赛详情页，得到比赛信息与各对局的 demo 链接。"""
    soup = _soup(html)
    match_id = _MATCH_ID_RE.search(match_url)
    match = Match(id=int(match_id.group(1)) if match_id else 0, url=match_url)

    # 比赛标题：优先 h1，其次两个队名（都取不到时退回 slug）
    h1 = soup.select_one("h1")
    h1_text = _text(h1)
    teams = soup.select(".teamName")
    team_a = _text(teams[0]) if teams else ""
    team_b = _text(teams[-1]) if len(teams) > 1 else ""
    if team_a and team_b:
        match.team_a, match.team_b = team_a, team_b
    elif h1_text:
        # 只有一个标题文本（如 "FURIA vs Falcons"）时用它兜底
        match.team_a = h1_text

    # 活动名：优先比赛头部的 timeAndEvent 区域，其次排除导航下拉的兜底
    event_el = (
        soup.select_one(".timeAndEvent a[href*='/events/']")
        or soup.select_one(".event a[href*='/events/']")
        or soup.select_one("a.event-hub-top")
        or _first_real_event_link(soup)
    )
    if event_el is not None:
        ev_text = _text(event_el)
        # 有的布局文案带前缀，如 "Finished IEM Cologne Major 2026"
        ev_text = re.sub(r"^Finished\s+", "", ev_text, flags=re.I)
        # 排除 "Event" 之类的占位文本
        if ev_text and ev_text.lower() not in ("event", "hltv"):
            match.event_name = ev_text
    ev_id = _EVENT_ID_RE.search(match_url)  # match_url 里一般没有 event id，走页面链接
    if ev_id:
        match.event_id = int(ev_id.group(1))

    # 地图：优先 mapholder 结构
    holders: list[Tag] = []
    for selector in _MAP_HOLDER_SELECTORS:
        holders = soup.select(selector)
        if holders:
            break

    maps: list[MapGame] = []
    if holders:
        index = 0
        for holder in holders:
            parsed = _parse_map_holder(holder, index + 1, match_url)
            if parsed is not None:
                index += 1
                maps.append(parsed)
    else:
        # 兜底：全页 demo 链接，尽量按“最近的含地图名容器”分组
        maps = _fallback_maps(soup, match_url)

    # 现代 HLTV 只有“整场 demo”（位于 VOD 弹窗，不在 mapholder 内）：
    # 若各地图都没有自己的 demo，则把整场 demo 挂到每张已打地图上
    match_demos = _collect_match_demos(soup, holders, match_url)
    if maps and not any(mp.demos for mp in maps) and match_demos:
        shared = [
            DemoLink(url=d.url, label="全场录像", demo_id=d.demo_id, referer=d.referer)
            for d in match_demos
        ]
        for mp in maps:
            mp.demos = list(shared)
    elif not maps and match_demos:
        # 连地图信息都没有时，至少给出“全场”一个下载入口
        maps = [MapGame(number=1, name="全场", demos=list(match_demos))]

    return MatchDetail(match=match, maps=maps)


def _collect_match_demos(
    soup: BeautifulSoup, holders: list[Tag], page_url: str
) -> list[DemoLink]:
    """收集“比赛级”demo：不在任何地图容器内的 /download/demo 链接。

    现代 HLTV 把整场 demo 放在 VOD 弹窗（.vod-popup）里，一个比赛
    通常只有一个文件，包含全部已打地图。
    """
    out: list[DemoLink] = []
    seen: set[str] = set()
    for a in soup.select("a[href*='/download/demo']"):
        if holders and _is_within_any(a, holders):
            continue  # 属于某张地图自己的 demo，跳过
        href = a.get("href") or ""
        if not href:
            continue
        url = _abs(page_url, href)
        if url in seen:
            continue
        seen.add(url)
        m = _DEMO_ID_RE.search(href)
        out.append(
            DemoLink(
                url=url,
                label="全场录像",
                demo_id=m.group(1) if m else "",
                referer=page_url,
            )
        )
    return out


def _fallback_maps(soup: BeautifulSoup, page_url: str) -> list[MapGame]:
    """兜底策略：当页面没有 mapholder 时，把 demo 链接尽量分组。"""
    demo_links = soup.select("a[href*='/download/demo']")
    if not demo_links:
        return []

    # 尝试按“最近的含 .mapname 的祖先”分组
    groups: list[tuple[Tag, list[Tag]]] = []
    index_of: dict[int, int] = {}
    for a in demo_links:
        holder = _closest(a, lambda n: n.select_one and n.select_one(".mapname") is not None)
        key = id(holder) if holder is not None else -1
        if key not in index_of:
            index_of[key] = len(groups)
            groups.append((holder, []))
        groups[index_of[key]][1].append(a)

    maps: list[MapGame] = []
    for i, (holder, links) in enumerate(groups, 1):
        name = ""
        score = ""
        if holder is not None:
            name_el = holder.select_one(".mapname")
            name = _text(name_el) if name_el else ""
            sm = _SCORE_RE.search(holder.get_text(" ", strip=True))
            if sm:
                score = f"{sm.group(1)} : {sm.group(2)}"
        if not name:
            name = f"地图 {i}"

        demos: list[DemoLink] = []
        seen: set[str] = set()
        for a in links:
            url = _abs(page_url, a.get("href") or "")
            if not url or url in seen:
                continue
            seen.add(url)
            m = _DEMO_ID_RE.search(url)
            demos.append(
                DemoLink(
                    url=url,
                    label=_text(a) or "Demo",
                    demo_id=m.group(1) if m else "",
                    referer=page_url,
                )
            )
        maps.append(MapGame(number=i, name=name, score_a=score, score_b="", demos=demos))
    return maps
