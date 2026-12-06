import json
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import radar

HN_PAYLOAD = {"hits": [
    {"objectID": "1", "title": "低分的", "url": "https://a/1", "points": 160,
     "num_comments": 10},
    {"objectID": "2", "title": "高分的", "url": "https://a/2", "points": 300,
     "num_comments": 90},
    {"objectID": "3", "title": "没有外链的", "points": 200, "num_comments": 5},
]}

GH_SEARCH_PAYLOAD = {"items": [
    {"full_name": "owner/small", "html_url": "https://github.com/owner/small",
     "stargazers_count": 900, "description": "小的"},
    {"full_name": "owner/big", "html_url": "https://github.com/owner/big",
     "stargazers_count": 5000, "description": "大的"},
]}

GH_RELEASE_PAYLOAD = {
    "tag_name": "v1.2.3",
    "html_url": "https://github.com/anthropics/claude-code/releases/tag/v1.2.3",
    "published_at": "2026-09-13T00:00:00Z",
}


def scripted(mapping, errors=()):
    seen = []

    def get(url):
        seen.append(url)
        for frag in errors:
            if frag in url:
                raise RuntimeError(f"boom {frag}")
        for frag, payload in mapping.items():
            if frag in url:
                return payload if isinstance(payload, str) else json.dumps(payload)
        raise AssertionError(f"没有为 {url} 准备返回")

    get.seen = seen
    return get


class TestHN(unittest.TestCase):
    def test_sorted_by_score_desc(self):
        rows = radar.fetch_hn(get=scripted({"hn.algolia.com": HN_PAYLOAD}))
        self.assertEqual([r["score"] for r in rows], [300, 200, 160])

    def test_story_without_url_falls_back_to_the_hn_item_page(self):
        rows = radar.fetch_hn(get=scripted({"hn.algolia.com": HN_PAYLOAD}))
        no_url = next(r for r in rows if r["score"] == 200)
        self.assertEqual(no_url["url"], "https://news.ycombinator.com/item?id=3")

    def test_always_carries_a_discussion_link(self):
        for r in radar.fetch_hn(get=scripted({"hn.algolia.com": HN_PAYLOAD})):
            self.assertIn("news.ycombinator.com/item", r["discuss"])

    def test_query_carries_the_threshold_and_time_window(self):
        get = scripted({"hn.algolia.com": HN_PAYLOAD})
        radar.fetch_hn(get=get, min_points=150, hours=24, now=1_000_000)
        url = get.seen[0]
        self.assertIn("points%3E150", url)
        self.assertIn(f"created_at_i%3E{1_000_000 - 86400}", url)

    def test_empty_hits_is_not_an_error(self):
        self.assertEqual(radar.fetch_hn(get=scripted({"hn.algolia": {"hits": []}})), [])


class TestGithubDirectApi(unittest.TestCase):
    def test_trending_sorted_by_stars(self):
        rows = radar.fetch_github_trending(get=scripted({"api.github.com/search": GH_SEARCH_PAYLOAD}))
        self.assertEqual([r["title"] for r in rows], ["owner/big", "owner/small"])
        self.assertEqual(rows[0]["score"], 5000)

    def test_releases_fetched_per_repo(self):
        rows = radar.fetch_github_releases(
            get=scripted({"/releases/latest": GH_RELEASE_PAYLOAD}),
            repos=("anthropics/claude-code",),
        )
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["title"], "anthropics/claude-code v1.2.3")
        self.assertEqual(rows[0]["published"], "2026-09-13")

    def test_one_repo_release_failure_does_not_break_others(self):
        get = scripted(
            {"openai/openai-python": GH_RELEASE_PAYLOAD},
            errors=("anthropics/claude-code",),
        )
        rows = radar.fetch_github_releases(get=get)
        self.assertEqual(len(rows), 1)
        self.assertIn("openai/openai-python", rows[0]["title"])

    def test_github_unreachable_degrades_in_build_radar(self):
        def get(url):
            if "api.github.com" in url:
                raise RuntimeError("GitHub 挂了")
            return ALL_SOURCES(url)

        r = radar.build_radar(get=get)
        self.assertEqual(r["github_trending"], [])
        self.assertEqual(r["github_releases"], [])
        self.assertTrue(r["hn"])


PG_INDEX = '<html><a href="powerful.html">Making Startups Powerful</a></html>'


def ALL_SOURCES(url):
    if "hn.algolia" in url:
        return json.dumps(HN_PAYLOAD)
    if "api.github.com/search" in url:
        return json.dumps(GH_SEARCH_PAYLOAD)
    if "/releases/latest" in url:
        return json.dumps(GH_RELEASE_PAYLOAD)
    if "articles.html" in url:
        return PG_INDEX
    return "September 2026"


class TestBuildRadar(unittest.TestCase):
    def test_merges_every_source(self):
        r = radar.build_radar(get=ALL_SOURCES)
        self.assertEqual(sorted(r),
                         ["github_releases", "github_trending", "hn", "paulgraham"])
        self.assertTrue(all(r.values()))

    def test_one_source_down_leaves_the_others(self):
        def get(url):
            if "hn.algolia" in url:
                raise RuntimeError("down")
            return ALL_SOURCES(url)

        r = radar.build_radar(get=get)
        self.assertEqual(r["hn"], [])
        self.assertTrue(r["github_trending"])
        self.assertTrue(r["paulgraham"])

    def test_everything_down_returns_an_empty_skeleton_not_an_exception(self):
        def boom(url):
            raise RuntimeError("all down")

        r = radar.build_radar(get=boom)
        self.assertEqual(r, {"hn": [], "github_trending": [], "github_releases": [], "paulgraham": []})

    def test_default_get_sends_nonempty_user_agent(self):
        captured = []

        class _Resp:
            def __enter__(self_inner):
                return self_inner

            def __exit__(self_inner, *a):
                return False

            def read(self_inner):
                return b"{}"

        def fake_urlopen(req, timeout=None):
            captured.append(req)
            return _Resp()

        orig = radar.urllib.request.urlopen
        radar.urllib.request.urlopen = fake_urlopen
        try:
            radar._default_get("https://example.invalid/x")
        finally:
            radar.urllib.request.urlopen = orig
        self.assertTrue(captured[0].get_header("User-agent"))


if __name__ == "__main__":
    unittest.main()
