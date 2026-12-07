"""Unit tests for scraper-service X-Scraper-Key header propagation."""
from __future__ import annotations

import asyncio
import httpx
import pytest


def test_scraper_headers_reads_env_dynamically(monkeypatch):
    from app.config import scraper_headers

    monkeypatch.delenv("SCRAPER_API_KEY", raising=False)
    assert scraper_headers() == {}

    monkeypatch.setenv("SCRAPER_API_KEY", "")
    assert scraper_headers() == {}

    monkeypatch.setenv("SCRAPER_API_KEY", "   \t\r\n ")
    assert scraper_headers() == {}

    monkeypatch.setenv("SCRAPER_API_KEY", "test-key-alpha")
    assert scraper_headers() == {"X-Scraper-Key": "test-key-alpha"}

    monkeypatch.setenv("SCRAPER_API_KEY", "  test-key-beta\r\n")
    assert scraper_headers() == {"X-Scraper-Key": "test-key-beta"}

    monkeypatch.delenv("SCRAPER_API_KEY", raising=False)
    assert scraper_headers() == {}


def _install_fake_client(monkeypatch, calls: list[dict], responder):
    class FakeResp:
        def __init__(self, payload, status_code: int = 200, text: str = ""):
            self._payload = payload
            self.status_code = status_code
            self.text = text

        def json(self):
            return self._payload

    class FakeClient:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def post(self, url, **kwargs):
            calls.append({"method": "POST", "url": url, "kwargs": kwargs})
            return FakeResp(*responder("POST", url, kwargs))

        async def get(self, url, **kwargs):
            calls.append({"method": "GET", "url": url, "kwargs": kwargs})
            return FakeResp(*responder("GET", url, kwargs))

    monkeypatch.setattr(httpx, "AsyncClient", FakeClient)


@pytest.mark.parametrize("raw_key,expected", [
    (None, None),
    ("  unit-scraper-key\r\n", {"X-Scraper-Key": "unit-scraper-key"}),
])
def test_all_scraper_call_sites_propagate_header(monkeypatch, raw_key, expected):
    # Import app.main first to preserve wildcard re-export order (see pytest.ini).
    import app.main  # noqa: F401
    from app.config_builders import _attach_article_bodies
    from app.lib.grounded_research import Article, _scrape_top
    from app.services.finance import _finnews_articles, _stock_video_commentary
    from app.services.hub.wallgarden_hub import WallgardenHub
    from app.services.search import _scrape
    from app.youtube_service import _yt_fetch_html

    if raw_key is None:
        monkeypatch.delenv("SCRAPER_API_KEY", raising=False)
    else:
        monkeypatch.setenv("SCRAPER_API_KEY", raw_key)

    calls: list[dict] = []

    def responder(method, url, kwargs):
        if url.endswith("/scrape"):
            return ({"success": True, "content": "scraped-page-html"}, 200, "")
        if url.endswith("/scrape/batch"):
            job_url = kwargs["json"]["jobs"][0]["url"]
            return ({"results": [{"url": job_url, "success": True, "content": "full-article-body"}]}, 200, "")
        if url.endswith("/collect"):
            src = kwargs["json"].get("source")
            if src == "finnews":
                return ({"items": [{"title": "Headline", "url": "https://example.com/h", "summary": "sum"}]}, 200, "")
            return ({"items": [{"title": "Vid", "channel": "Chan", "transcript": "x" * 450}]}, 200, "")
        if "/stream/" in url:
            return ({"url": "https://cdn.example/video.mp4"}, 200, "")
        # Direct YouTube fetch fails so _yt_fetch_html falls back to _scrape.
        return ({}, 500, "")

    _install_fake_client(monkeypatch, calls, responder)

    async def _run():
        assert await _scrape("https://example.com/a") == "scraped-page-html"

        items = [{"url": "https://example.com/b"}]
        await _attach_article_bodies(items)
        assert items[0]["body"] == "full-article-body"

        articles = [Article(title="T", url="https://example.com/c")]
        await _scrape_top(articles, top_n=1, scraper_url="http://scraper.local:8001", max_chars=500)
        assert articles[0].full_text == "full-article-body"

        fin = await _finnews_articles(query="markets", tickers=["SPY"])
        assert len(fin) == 1 and fin[0]["title"] == "Headline"

        vids = await _stock_video_commentary("AAPL")
        assert len(vids) == 1 and vids[0]["title"] == "Vid"

        hub = WallgardenHub(base_url="http://wg.local:8007", scraper_url="http://scraper.local:8001")
        stream = await hub.get_direct_stream_url("dQw4w9WgXcQ")
        assert stream == {"url": "https://cdn.example/video.mp4"}

        yt_html = await _yt_fetch_html("https://www.youtube.com/results?search_query=test")
        assert yt_html == "scraped-page-html"

    asyncio.run(_run())

    scraper_calls = [
        c for c in calls
        if any(c["url"].endswith(p) for p in ("/scrape", "/scrape/batch", "/collect"))
        or "/stream/" in c["url"]
    ]
    assert len(scraper_calls) == 7
    for c in scraper_calls:
        if expected is None:
            assert "headers" not in c["kwargs"], f"unexpected headers on {c['url']}: {c['kwargs']}"
        else:
            assert c["kwargs"].get("headers") == expected, f"missing/wrong header on {c['url']}: {c['kwargs']}"

    # Confirm the direct non-scraper YouTube GET never receives X-Scraper-Key.
    direct_calls = [c for c in calls if c not in scraper_calls]
    assert len(direct_calls) == 1
    assert "X-Scraper-Key" not in (direct_calls[0]["kwargs"].get("headers") or {})
