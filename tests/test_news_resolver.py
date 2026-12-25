"""News link resolution: primary stubs and partial-timeout success."""
import asyncio

from app import main  # noqa: F401 — load main before namespace-copying service modules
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
    monkeypatch.setattr(S, "_resolve_google_news_links", fake_resolve)
    items = asyncio.run(S._shared_news_search("", limit=5))

    assert called and GOOGLE in called[0]
    assert items[0]["url"] == FAST
    assert items[0]["stub"] is False
    assert items[0]["meta"] == "reuters.com"
