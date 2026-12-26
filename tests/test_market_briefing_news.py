"""Market briefing cards resolve Google News links and ground their overview in headlines."""
import json

import pytest

from app import main  # noqa: F401  (load main first: service modules copy its namespace)
from app.harness.hooks import HarnessTurnContext
from app.harness.tools import trading_tools as TT
from app.services import search as S

MARKET_HEAD = "https://news.google.com/rss/articles/CBMiMkt?oc=5"
WATCH_HEAD = "https://news.google.com/rss/articles/CBMiV2w?oc=5"
LIVE_HEAD = "https://news.google.com/rss/articles/CBMiTGl2?oc=5"
REAL_MARKET = "https://www.reuters.com/markets/us-stocks-2026-12-25/"
REAL_WATCH = "https://www.wsj.com/finance/tesla-deliveries-2026-12-25/"
REAL_LIVE = "https://apnews.com/article/stocks-inflation-2026-12-25"
DECODES = {"CBMiMkt": REAL_MARKET, "CBMiV2w": REAL_WATCH, "CBMiTGl2": REAL_LIVE}


class _Resp:
    def __init__(self, text):
        self.text = text


def _google_client():
    class C:
        def __init__(self, **kw): pass
        async def __aenter__(self): return self
        async def __aexit__(self, *a): return False

        async def get(self, url, headers=None):
            aid = url.rsplit("/", 1)[-1]
            assert aid in DECODES
            return _Resp(f'<c-wiz data-n-a-sg="SIG-{aid}" data-n-a-ts="1791700000"></c-wiz>')

        async def post(self, url, data=None, headers=None):
            req = json.loads(json.loads(data["f.req"])[0][0][1])
            aid, ts, sig = req[2], req[3], req[4]
            assert (ts, sig) == (1791700000, f"SIG-{aid}")
            inner = json.dumps(["garturlres", DECODES[aid], 1])
            return _Resp(")]}'\n\n" + json.dumps([["wrb.fr", "Fbv4je", inner]]))
    return C


def _headline(title, publisher, url, published="2026-12-25T10:00:00+00:00"):
    return {"title": title, "publisher": publisher, "published": published,
            "url": url, "summary": "s", "tickers": []}


def _brief(*, market, watch=None, used_live=False, flash=None, morning=None):
    return {
        "source": "trading_bot_db+live_fallback" if used_live else "trading_bot_db",
        "used_live_fallback": used_live,
        "session_date": "2026-12-25",
        "indices_and_macro": [{"ticker": "SPY", "label": "S&P 500", "change_pct": 0.8}],
        "market_regime": {"regime_label": "Risk-On"},
        "latest_flash_briefing": flash,
        "latest_morning_briefing": morning,
        "market_headlines": market,
        "watchlist_highlights": {"headlines": watch or [], "quotes": []},
    }


async def _run_briefing(monkeypatch, brief):
    captured = {}

    async def fake_hub(**_kw):
        return brief

    async def fake_commit(session_id, widget_type, config, **kwargs):
        captured["config"] = config
        return "w-market-briefing", "data: {}\n\n", "data_card", config

    monkeypatch.setattr(TT.trading_hub, "get_market_briefing", fake_hub)
    monkeypatch.setattr(TT, "commit_widget_to_canvas", fake_commit)
    monkeypatch.setattr(S.httpx, "AsyncClient", _google_client())
    ctx = HarnessTurnContext(session_id="s", user_message="stock market news")
    await TT._market_briefing(TT.MarketBriefingArgs(place_card=True), ctx)
    return captured["config"], ctx


@pytest.mark.asyncio
async def test_stored_only_briefing_card_resolves_links_and_synthesizes_grounded_overview(monkeypatch):
    market = [
        _headline("S&P 500 edges higher as Fed holds rates", "Reuters", MARKET_HEAD),
        _headline("Nvidia leads chip rally", "Bloomberg", "https://www.bloomberg.com/news/nvda"),
    ]
    watch = [_headline("Tesla deliveries beat estimates", "WSJ", WATCH_HEAD)]
    cfg, ctx = await _run_briefing(monkeypatch, _brief(market=market, watch=watch))

    assert cfg["overview"].startswith("Top market headlines:")
    assert "S&P 500 edges higher as Fed holds rates" in cfg["overview"]
    assert "Nvidia leads chip rally" in cfg["overview"]
    assert "Tesla deliveries beat estimates" in cfg["overview"]
    assert len(cfg["overview"]) <= 600

    items = cfg["items"]
    assert [it["url"] for it in items] == [REAL_MARKET, "https://www.bloomberg.com/news/nvda", REAL_WATCH]
    assert items[0]["title"] == "S&P 500 edges higher as Fed holds rates"
    assert items[0]["meta"] == "Reuters"
    assert items[0]["date"] == "2026-12-25T10:00:00+00:00"
    assert items[2]["badge"] == "Your watchlist"
    assert items[2]["meta"] == "WSJ"
    assert cfg["provenance"]["freshness"] == "stored_db"
    assert ctx.committed_widgets


@pytest.mark.asyncio
async def test_live_fallback_briefing_card_resolves_links_and_synthesizes_overview(monkeypatch):
    market = [
        _headline("Stocks jump on cool inflation print", "AP", LIVE_HEAD),
        _headline("Bond yields slip after data", "CNBC", "https://www.cnbc.com/2026/12/25/bonds.html"),
    ]
    cfg, _ = await _run_briefing(monkeypatch, _brief(market=market, used_live=True))

    assert cfg["overview"].startswith("Top market headlines:")
    assert "Stocks jump on cool inflation print" in cfg["overview"]
    assert [it["url"] for it in cfg["items"]] == [REAL_LIVE, "https://www.cnbc.com/2026/12/25/bonds.html"]
    assert cfg["provenance"]["freshness"] == "live+db"


@pytest.mark.asyncio
async def test_stored_report_still_wins_over_synthesized_overview(monkeypatch):
    flash = {"report_content": "Stored flash briefing: equities firmer into the close."}
    market = [_headline("S&P 500 edges higher as Fed holds rates", "Reuters", MARKET_HEAD)]
    cfg, _ = await _run_briefing(monkeypatch, _brief(market=market, flash=flash))

    assert cfg["overview"] == "Stored flash briefing: equities firmer into the close."
    assert cfg["items"][0]["url"] == REAL_MARKET
