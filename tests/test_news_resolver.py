"""News link resolution: primary stubs and partial-timeout success."""
import asyncio
import time

import pytest

from app import main as m  # noqa: F401 — load main before namespace-copying service modules
from app import config_builders as cb
from app.services import search as S

GOOGLE = "https://news.google.com/rss/articles/CBMiPrimaryStub"
FAST = "https://www.reuters.com/technology/story-one"
SLOW = "https://apnews.com/article/story-two"


class _Resp:
    status_code = 200

    def __init__(self, payload):
        self._payload = payload

    def json(self):
        return self._payload


def test_resolver_applies_completed_stub_when_another_stalls(monkeypatch):
    async def fake_decode(client, url):
        if "slow" in url.lower():
            await asyncio.sleep(5)
            return SLOW
        return FAST

    monkeypatch.setattr(S, "_decode_google_news_link", fake_decode)
    items = [
        {"url": "https://news.google.com/rss/articles/CBMiFast", "stub": True,
         "meta": "news.google.com"},
        {"url": "https://news.google.com/rss/articles/CBMiSlow", "stub": True,
         "meta": "AP"},
    ]
    asyncio.run(S._resolve_google_news_links(items, timeout=0.05))

    assert items[0]["url"] == FAST
    assert items[0]["stub"] is False
    assert items[0]["meta"] == "reuters.com"
    assert items[1]["url"].startswith("https://news.google.com/")
    assert items[1]["stub"] is True


def test_shared_news_search_resolves_primary_stub_before_return(monkeypatch):
    called = []

    class FakeClient:
        def __init__(self, *a, **k):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def post(self, url, json=None, **kw):
            return _Resp({"items": [{
                "title": "Primary story", "url": GOOGLE, "source": "",
                "snippet": "", "stub": True,
            }]})

    async def fake_resolve(items):
        called.append([it["url"] for it in items])
        for it in items:
            it["url"] = FAST
            it["stub"] = False
            it["meta"] = "reuters.com"

    monkeypatch.setattr(S.httpx, "AsyncClient", FakeClient)
    monkeypatch.setattr(S, "resolve_google_news_links", fake_resolve)
    items = asyncio.run(S._shared_news_search("", limit=5))

    assert called and GOOGLE in called[0]
    assert items[0]["url"] == FAST
    assert items[0]["stub"] is False
    assert items[0]["meta"] == "reuters.com"


GOOGLE_FAST = "https://news.google.com/rss/articles/CBMiPrimaryFast"
GOOGLE_SLOW = "https://news.google.com/rss/articles/CBMiPrimarySlow"


class _SharedClient:
    def __init__(self, *a, **k):
        pass

    async def __aenter__(self):
        return self

    async def __aexit__(self, *a):
        return False

    async def post(self, url, json=None, **kw):
        return _Resp({"items": [
            {"title": "Fast primary story", "url": GOOGLE_FAST,
             "source": "", "snippet": "A real summary for the fast story.",
             "stub": True},
            {"title": "Stalled primary story", "url": GOOGLE_SLOW,
             "source": "", "snippet": "A real summary for the stalled story.",
             "stub": True},
        ]})


@pytest.fixture
def stub_resolver(monkeypatch):
    calls = []
    real_resolve = S.resolve_google_news_links

    async def fake_decode(client, url):
        calls.append(url)
        if "Slow" in url:
            await asyncio.sleep(5)
            return SLOW
        return FAST

    async def fast_resolve(items, timeout=8.0):
        await real_resolve(items, timeout=0.05)

    monkeypatch.setattr(S.httpx, "AsyncClient", _SharedClient)
    monkeypatch.setattr(S, "resolve_google_news_links", fast_resolve)
    monkeypatch.setattr(cb, "resolve_google_news_links", fast_resolve)
    monkeypatch.setattr(S, "_decode_google_news_link", fake_decode)
    return calls


def test_primary_stubs_resolve_completed_and_mark_stalled(stub_resolver):
    calls = stub_resolver
    items = asyncio.run(S._shared_news_search("", limit=5))
    by_title = {it["title"]: it for it in items}

    assert by_title["Fast primary story"]["url"] == FAST
    assert by_title["Stalled primary story"]["url"] == GOOGLE_SLOW
    assert calls.count(GOOGLE_FAST) == 1
    assert calls.count(GOOGLE_SLOW) == 1
    # Another pass over the same items must not retry the stalled stub.
    asyncio.run(S._resolve_google_news_links(items))
    assert calls.count(GOOGLE_SLOW) == 1


def test_stalled_stub_consumes_one_budget_through_whole_news_pipeline(
        monkeypatch, stub_resolver):
    calls = stub_resolver

    async def noop_enrich(items, timeout=5.0):
        return None

    async def fake_llm(prompt, **kw):
        return {"overview": "Fast primary story happened.",
                "items": [{"index": 0, "title": "Fast primary story",
                           "summary": "Fast summary."},
                          {"index": 1, "title": "Stalled primary story",
                           "summary": "Stalled summary."}]}

    monkeypatch.setattr(S, "_enrich_news", noop_enrich)
    monkeypatch.setattr(m, "fast_llm_json", fake_llm, raising=False)
    started = time.monotonic()
    cfg = asyncio.run(cb.build_news_card("top stories", finance=False, general=True))
    elapsed = time.monotonic() - started
    urls = {it["title"]: it["url"] for it in cfg["items"]}

    assert calls.count(GOOGLE_FAST) == 1
    assert calls.count(GOOGLE_SLOW) == 1
    assert urls["Fast primary story"] == FAST
    assert urls["Stalled primary story"] == ""
    stalled_item = next(it for it in cfg["items"] if it["title"] == "Stalled primary story")
    assert stalled_item["description"] == "Stalled summary."
    assert elapsed < 1.0


def test_unresolved_google_news_stub_replaced_from_backup_pool(monkeypatch):
    from app import content_quality as cq

    rows = [
        {"title": f"Story {i}", "url": f"https://ex.com/{i}", "image": "",
         "meta": "Example", "snippet": f"Snippet {i}", "date": "", "category": "us"}
        for i in range(9)
    ]
    rows[1]["url"] = GOOGLE_SLOW
    rows[1]["meta"] = "news.google.com"
    rows[8]["title"] = "Clean Backup Story"
    rows[8]["url"] = "https://bbc.com/clean-backup"
    rows[8]["meta"] = "bbc.com"

    async def fake_news(topic, limit=8, category="", country=""):
        return [dict(r) for r in rows]

    async def noop_resolve(items, timeout=8.0):
        return None

    async def fake_llm(prompt, **kw):
        return {
            "overview": "Story 0 and Clean Backup Story happened.",
            "items": [
                {"index": i, "title": f"Story {i}" if i != 1 else "Clean Backup Story",
                 "summary": f"Summary {i}."}
                for i in range(8)
            ],
        }

    monkeypatch.setattr(m, "news_search", fake_news, raising=False)
    monkeypatch.setattr(cq, "rank_and_filter_content_items", lambda items: items)
    monkeypatch.setattr(cb, "resolve_google_news_links", noop_resolve)
    monkeypatch.setattr(m, "fast_llm_json", fake_llm, raising=False)

    cfg = asyncio.run(cb.build_news_card("top stories", finance=False, general=True))
    urls = [it["url"] for it in cfg["items"]]
    assert all("news.google.com/" not in u for u in urls)
    assert "https://bbc.com/clean-backup" in urls
    assert len(cfg["items"]) == 8


def test_unresolved_google_news_stub_resolves_backup_pool_within_budget():
    from app.news_builder_helpers import replace_or_strip_google_news_stubs

    items = [
        {"title": "Clean", "url": FAST, "description": "Clean summary."},
        {"title": "Stalled", "url": GOOGLE_SLOW, "description": "Stalled summary."},
    ]
    backup_pool = [
        {"title": "Backup Stub", "url": GOOGLE_FAST, "description": "Backup summary."},
    ]
    resolved_batches = []

    async def fake_resolve(pool):
        resolved_batches.append([it["url"] for it in pool])
        for it in pool:
            if it["url"] == GOOGLE_FAST:
                it["url"] = SLOW

    replaced = asyncio.run(replace_or_strip_google_news_stubs(
        items, backup_pool, resolve_fn=fake_resolve,
    ))
    assert replaced == 1
    assert resolved_batches == [[GOOGLE_FAST]]
    assert items[1]["url"] == SLOW
    assert items[1]["title"] == "Backup Stub"

