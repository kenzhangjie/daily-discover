"""榜单块。不进时间线 —— 时间线只放关注的人，这里是算法/榜单内容。

直接跑在 GitHub Actions 上，可以直接调用 api.github.com（自带 GITHUB_TOKEN 免限流），
不再需要以前为 Claude 沙盒搭的 sync_to_r2.py → R2 → radar.py 中转桥。

失败策略与 market.py 一致：榜单是补充品，任一源挂掉只跳过那一源，
绝不拖垮已经抓到的帖子。
"""
import json
import os
import sys
import time
import urllib.parse
import urllib.request

import blogs

USER_AGENT = "daily-discover/1.0"
TIMEOUT = 20

HN_API = "https://hn.algolia.com/api/v1/search_by_date"
HN_MIN_POINTS = 150          # 降噪：不到这个分数的不看
HN_TOP_N = 10
HN_HOURS = 24 * 7            # 周更窗口

GH_API = "https://api.github.com"
GH_WATCH_REPOS = ("anthropics/claude-code", "openai/openai-python")
GH_TRENDING_TOP_N = 8


def _warn(msg):
    print(f"WARN {msg}", file=sys.stderr)


def _default_get(url):
    """统一返回文本（支持 JSON / HTML），调用 api.github.com 时自动附带 GITHUB_TOKEN。"""
    headers = {"User-Agent": USER_AGENT}
    if url.startswith(GH_API):
        headers["Accept"] = "application/vnd.github+json"
        tok = os.environ.get("GITHUB_TOKEN")
        if tok:
            headers["Authorization"] = f"Bearer {tok}"
    req = urllib.request.Request(url, headers=headers)
    with urllib.request.urlopen(req, timeout=TIMEOUT) as resp:
        return resp.read().decode("utf-8", "replace")


def fetch_hn(get=None, min_points=HN_MIN_POINTS, top_n=HN_TOP_N, hours=HN_HOURS,
             now=None):
    doer = get or _default_get
    since = int((now or time.time()) - hours * 3600)
    q = urllib.parse.urlencode({
        "tags": "story",
        "numericFilters": f"points>{int(min_points)},created_at_i>{since}",
        "hitsPerPage": int(top_n),
    })
    hits = (json.loads(doer(f"{HN_API}?{q}")) or {}).get("hits") or []
    out = []
    for h in hits:
        oid = h.get("objectID")
        if not oid:
            continue
        out.append({
            "title": h.get("title") or "",
            "url": h.get("url") or f"https://news.ycombinator.com/item?id={oid}",
            "score": int(h.get("points") or 0),
            "comments": int(h.get("num_comments") or 0),
            "discuss": f"https://news.ycombinator.com/item?id={oid}",
        })
    out.sort(key=lambda e: e["score"], reverse=True)
    return out


def fetch_github_trending(get=None, top_n=GH_TRENDING_TOP_N):
    doer = get or _default_get
    q = "created:>2026-01-01 stars:>500 language:python"
    url = (f"{GH_API}/search/repositories?q={urllib.parse.quote(q)}"
           f"&sort=stars&order=desc&per_page={int(top_n)}")
    data = json.loads(doer(url)) or {}
    rows = []
    for it in data.get("items") or []:
        rows.append({
            "title": it.get("full_name") or "",
            "url": it.get("html_url") or "",
            "score": int(it.get("stargazers_count") or 0),
            "note": (it.get("description") or "")[:120],
        })
    rows.sort(key=lambda e: e["score"], reverse=True)
    return rows[:top_n]


def fetch_github_releases(get=None, repos=GH_WATCH_REPOS):
    doer = get or _default_get
    out = []
    for repo in repos:
        try:
            r = json.loads(doer(f"{GH_API}/repos/{repo}/releases/latest")) or {}
            if r.get("tag_name"):
                out.append({
                    "title": f"{repo} {r['tag_name']}",
                    "url": r.get("html_url") or f"https://github.com/{repo}/releases",
                    "published": (r.get("published_at") or "")[:10],
                    "note": "",
                })
        except Exception as exc:  # noqa: BLE001
            _warn(f"release {repo} 取不到: {exc}")
    return out


EMPTY_RADAR = {"hn": [], "github_trending": [], "github_releases": [], "paulgraham": []}


def build_radar(get=None):
    """各源独立容错。全挂就返回空壳，帖子流完全不受影响。"""
    radar = dict(EMPTY_RADAR)
    for key, fn in (("hn", fetch_hn),
                    ("github_trending", fetch_github_trending),
                    ("github_releases", fetch_github_releases),
                    ("paulgraham", blogs.fetch_pg_latest)):
        try:
            radar[key] = fn(get=get)
        except Exception as exc:  # noqa: BLE001
            _warn(f"榜单 {key} 不可用,跳过(帖子流不受影响): {exc}")
    return radar
