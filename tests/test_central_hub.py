"""Tests for Phase 2 Central Hub connectors: Trading (stored-first), Wallgarden, and Music Player."""
from __future__ import annotations

import datetime
import httpx
import pytest
import respx

from app.harness.hooks import HarnessTurnContext
from app.harness.tools import register_all_tools
from app.services.hub.music_hub import MusicHub
from app.services.hub.trading_hub import TradingHub
from app.services.hub.wallgarden_hub import WallgardenHub


# ── 1. Trading Hub (Stored-First + Small-Cap Hijack Guard) ───────────────────

@pytest.mark.asyncio
@respx.mock
async def test_trading_hub_uses_stored_mongodb_first_and_separates_smallcap_watchlist(monkeypatch):
    now_iso = datetime.datetime.now(datetime.timezone.utc).isoformat()
    live_called = {"count": 0}

    async def _fail_live(*args, **kwargs):
        live_called["count"] += 1
        return []

    hub = TradingHub(base_url="http://trading.test:8888")
    monkeypatch.setattr(hub, "_fetch_live_market_news", _fail_live)

    respx.get("http://trading.test:8888/api/v1/tape").mock(
        return_value=httpx.Response(200, json={
            "session_date": "2026-12-02",
            "quotes": [
                {"ticker": "SPY", "label": "S&P 500", "kind": "index", "price": 728.3, "change_pct": 1.2},
                {"ticker": "QQQ", "label": "NASDAQ 100", "kind": "index", "price": 670.0, "change_pct": 1.8},
                {"ticker": "TINY", "label": "Tiny Microcap Inc", "kind": "watch", "price": 1.42, "change_pct": 14.5},
            ],
            "headlines": [
                {"title": "Tiny Microcap Inc announces regional warehouse deal", "publisher": "Reuters", "url": "https://reuters.com/tiny", "published_at": now_iso, "tickers": ["TINY"]},
                {"title": "S&P 500 climbs as Fed signals patient rate path", "publisher": "Reuters", "url": "https://reuters.com/sp500", "published_at": now_iso, "tickers": ["SPY"]},
                {"title": "Nvidia leads megacap tech rally on AI server demand", "publisher": "Bloomberg", "url": "https://bloomberg.com/nvda", "published_at": now_iso, "tickers": ["NVDA"]},
                {"title": "Treasury yields ease after jobs report cools", "publisher": "WSJ", "url": "https://wsj.com/yields", "published_at": now_iso, "tickers": []},
                {"title": "Apple unveils next-gen silicon roadmap", "publisher": "CNBC", "url": "https://cnbc.com/aapl", "published_at": now_iso, "tickers": ["AAPL"]},
                {"title": "Oil slips as OPEC supply outlook stabilizes", "publisher": "FT", "url": "https://ft.com/oil", "published_at": now_iso, "tickers": []},
            ],
            "regime": {"label": "Risk-On", "date": "2026-12-02"},
        })
    )
    respx.get("http://trading.test:8888/api/v1/dashboard/morning-briefing/recent").mock(
        return_value=httpx.Response(200, json=[{"created_at": now_iso, "report_content": "Broad US equities rallied led by tech and megacaps."}])
    )
    respx.get("http://trading.test:8888/api/v1/dashboard/flash-briefings/recent").mock(
        return_value=httpx.Response(200, json=[{"created_at": now_iso, "report_content": "Midday flash: SPY +1.2%, QQQ +1.8%.", "article_count": 24}])
    )
    respx.get("http://trading.test:8888/api/v1/sectors/market-regime").mock(
        return_value=httpx.Response(200, json={"regime": {"regime_label": "Risk-On", "vix_level": 13.8}})
    )
    respx.get("http://trading.test:8888/api/v1/sectors/heatmap").mock(
        return_value=httpx.Response(200, json={"sectors": [{"sector": "Technology", "change_pct": 2.1}]})
    )

    brief = await hub.get_market_briefing(hours=24, include_watchlist=True, limit=10)

    # Zero live external calls made when stored MongoDB has fresh headlines!
    assert live_called["count"] == 0
    assert brief["used_live_fallback"] is False
    assert "trading_bot_db" in brief["source"]

    # Small-cap watchlist ticker TINY must NOT pollute lead market_headlines
    market_titles = [h["title"] for h in brief["market_headlines"]]
    assert not any("Tiny Microcap" in t for t in market_titles)
    assert len(market_titles) == 5

    # TINY appears cleanly in the separate watchlist_highlights section
    wl_titles = [h["title"] for h in brief["watchlist_highlights"]["headlines"]]
    assert any("Tiny Microcap" in t for t in wl_titles)
    assert any(q["ticker"] == "SPY" for q in brief["indices_and_macro"])
    assert all(q["ticker"] != "TINY" for q in brief["indices_and_macro"])


@pytest.mark.asyncio
@respx.mock
async def test_trading_hub_falls_back_to_live_when_stored_data_sparse(monkeypatch):
    hub = TradingHub(base_url="http://trading.test:8888")
    respx.get("http://trading.test:8888/api/v1/tape").mock(return_value=httpx.Response(200, json={"quotes": [], "headlines": []}))
    respx.get("http://trading.test:8888/api/v1/dashboard/morning-briefing/recent").mock(return_value=httpx.Response(200, json=[]))
    respx.get("http://trading.test:8888/api/v1/dashboard/flash-briefings/recent").mock(return_value=httpx.Response(200, json=[]))
    respx.get("http://trading.test:8888/api/v1/sectors/market-regime").mock(return_value=httpx.Response(200, json={}))
    respx.get("http://trading.test:8888/api/v1/sectors/heatmap").mock(return_value=httpx.Response(200, json={}))

    import app.services.news_corpus as nc
    monkeypatch.setattr(nc, "corpus_briefings_and_regime", lambda: {})
    monkeypatch.setattr(nc, "corpus_news", lambda **kw: [])

    async def _fake_live(limit=8):
        return [{"title": "Live breaking market story", "publisher": "Reuters", "url": "https://reuters.com/live1", "published": "", "summary": "Details", "tickers": ["SPY"], "origin": "live"}]

    monkeypatch.setattr(hub, "_fetch_live_market_news", _fake_live)

    brief = await hub.get_market_briefing(hours=24)
    assert brief["used_live_fallback"] is True
    assert any(h["title"] == "Live breaking market story" for h in brief["market_headlines"])


@pytest.mark.asyncio
@respx.mock
async def test_trading_hub_screener_enforces_large_cap_floor_by_default():
    hub = TradingHub(base_url="http://trading.test:8888")
    route = respx.get("http://trading.test:8888/api/v1/screener/snapshot").mock(
        return_value=httpx.Response(200, json={
            "as_of": "2026-12-02",
            "total": 2,
            "rows": [{"ticker": "NVDA", "market_cap": 3_400_000_000_000, "change_pct": 3.5}],
        })
    )
    res = await hub.screen_market(sector="Technology")
    assert route.called
    qs = str(route.calls[0].request.url)
    assert "market_cap%3Agte%3A10000000000" in qs or "market_cap:gte:10000000000" in qs
    assert res["rows"][0]["ticker"] == "NVDA"


# ── 2. Wallgarden Hub (Filter + Library + Bidirectional Sync) ────────────────

@pytest.mark.asyncio
@respx.mock
async def test_wallgarden_hub_filters_blocked_channels_avoided_and_dislikes():
    hub = WallgardenHub(base_url="http://wg.test:8007")
    respx.get("http://wg.test:8007/sync/global").mock(
        return_value=httpx.Response(200, json={
            "fields": {
                "blocked_channels": {
                    "UCbad123": {"id": "UCbad123", "name": "Spam Channel", "blocked": True},
                },
                "avoided": {"vid_avoid": {"t": 1000, "reason": "not_interested"}},
                "ratings": {
                    "vid_down": {"r": -5, "t": 1000, "v": {"title": "Disliked"}},
                    "vid_like": {"r": 5, "t": 2000, "v": {"title": "Loved Documentary", "channelName": "GoodCh"}},
                },
                "watched": {"vid_seen": 1500},
                "queue": {"vid_q1": {"p": 1, "t": 3000, "v": {"title": "Queued Talk", "channelName": "TechTalk"}}},
            }
        })
    )

    candidates = [
        {"video_id": "v1", "title": "Blocked by id", "channel_id": "UCbad123", "channel": "Other"},
        {"video_id": "v2", "title": "Blocked by name", "channel": "Spam Channel"},
        {"video_id": "vid_avoid", "title": "Avoided", "channel": "Good"},
        {"video_id": "vid_down", "title": "Disliked", "channel": "Good"},
        {"video_id": "vid_seen", "title": "Already watched", "channel": "Good"},
        {"video_id": "v_ok", "title": "Fresh Great Video", "channel": "Great Creator"},
    ]

    kept = await hub.filter_videos(candidates, exclude_watched=False)
    assert [v["video_id"] for v in kept] == ["vid_seen", "v_ok"]

    kept_unwatched = await hub.filter_videos(candidates, exclude_watched=True)
    assert [v["video_id"] for v in kept_unwatched] == ["v_ok"]

    lib = await hub.get_library(section="queue")
    assert lib["queue"][0]["video_id"] == "vid_q1"


@pytest.mark.asyncio
@respx.mock
async def test_wallgarden_hub_sync_feedback_writes_lww_and_invalidates_cache():
    hub = WallgardenHub(base_url="http://wg.test:8007")
    put_route = respx.put("http://wg.test:8007/sync/global").mock(
        return_value=httpx.Response(200, json={"fields": {}, "updatedAt": "2026-12-02T00:00:00Z"})
    )
    res = await hub.sync_feedback(action="like", video_id="abc123", title="Great Vid", channel_name="Creator")
    assert res["success"] is True
    assert put_route.called
    body = put_route.calls[0].request.read().decode()
    assert '"abc123"' in body and '"r": 5' in body or '"r":5' in body


# ── 3. Music Hub (Local-First Search + Playlists + Smart Mixes + Tickets) ────

@pytest.mark.asyncio
@respx.mock
async def test_music_hub_prefers_local_library_and_favorites_and_loads_walkman_queue(monkeypatch):
    hub = MusicHub(base_url="http://music.test:8002")
    respx.get("http://music.test:8002/api/auth/status").mock(return_value=httpx.Response(200, json={"auth_enabled": False}))
    respx.get("http://music.test:8002/api/tracks").mock(
        return_value=httpx.Response(200, json={
            "tracks": [
                {"id": 1, "path": "/volume1/Music/Daft Punk/Discovery/Aerodynamic.flac", "artist": "Daft Punk", "title": "Aerodynamic", "album": "Discovery", "genre": "Electronic", "duration": 212},
            ],
            "total": 1,
        })
    )
    respx.get("http://music.test:8002/api/favorites").mock(
        return_value=httpx.Response(200, json=[
            {"path": "youtube://yt_dp_1", "youtube_id": "yt_dp_1", "artist": "Daft Punk", "title": "Digital Love", "source": "youtube", "duration": 301},
        ])
    )
    respx.get("http://music.test:8002/api/playlists").mock(return_value=httpx.Response(200, json=[]))

    search = await hub.search_local_and_favorites("Daft Punk")
    assert search["local_count"] == 1
    assert search["favorite_count"] == 1
    assert search["tracks"][0]["isYoutube"] is False
    assert search["tracks"][0]["path"].endswith("Aerodynamic.flac")
    assert search["tracks"][1]["isYoutube"] is True
    assert search["tracks"][1]["id"] == "yt_dp_1"

    # Execute music_play tool and verify Walkman widget receives explicit local+favorite tracks queue
    import app.harness.tools.music_tools as mt
    monkeypatch.setattr(mt, "music_hub", hub)
    reg = register_all_tools()
    spec = reg.get("music_play")
    ctx = HarnessTurnContext(session_id="sess-music-play", user_message="play Daft Punk")
    validated, err = reg.validate_args("music_play", {"query": "Daft Punk", "mode": "auto"})
    assert err is None
    res = await spec.handler(validated, ctx)
    assert res["success"] is True
    assert res["mode"] == "local_library"
    assert res["queued_tracks"] == 2
    assert ctx.committed_widgets[-1].widget_type == "mini_music_player"
    assert len(ctx.committed_widgets[-1].config["tracks"]) == 2
    assert ctx.committed_widgets[-1].config["tracks"][0]["isYoutube"] is False


@pytest.mark.asyncio
@respx.mock
async def test_music_hub_smart_mix_and_stream_ticket_when_auth_enabled():
    hub = MusicHub(base_url="http://music.test:8002")
    hub._bearer_token = "jwt-test-token"
    respx.get("http://music.test:8002/api/auth/status").mock(return_value=httpx.Response(200, json={"auth_enabled": True}))
    respx.get("http://music.test:8002/api/music/history/smart/flow-state").mock(
        return_value=httpx.Response(200, json=[
            {"track_id": "/volume1/Music/Ambient/Focus.mp3", "artist": "Boards of Canada", "title": "Focus", "album": "Geogaddi"},
        ])
    )
    respx.get("http://music.test:8002/api/auth/stream-ticket").mock(
        return_value=httpx.Response(200, json={"ticket": "hmac-60s-ticket"})
    )

    mix = await hub.get_smart_mix("flow-state")
    assert mix["count"] == 1
    assert mix["tracks"][0]["isYoutube"] is False

    ticket = await hub.mint_stream_ticket("/volume1/Music/Ambient/Focus.mp3")
    assert ticket["auth_enabled"] is True
    assert ticket["ticket"] == "hmac-60s-ticket"


@pytest.mark.asyncio
@respx.mock
async def test_music_hub_refreshes_401_token_and_preserves_cache_on_error(monkeypatch):
    monkeypatch.setenv("MUSIC_PLAYER_API_TOKEN", "")
    monkeypatch.setenv("MUSIC_PLAYER_PASSWORD", "secret-pass")
    hub = MusicHub(base_url="http://music.test:8002")
    hub._bearer_token = "expired-jwt"

    status_route = respx.get("http://music.test:8002/api/auth/status").mock(
        return_value=httpx.Response(200, json={"auth_enabled": True})
    )
    login_route = respx.post("http://music.test:8002/api/auth/login").mock(
        return_value=httpx.Response(200, json={"access_token": "fresh-jwt"})
    )
    tracks_route = respx.get("http://music.test:8002/api/tracks").mock(
        side_effect=[
            httpx.Response(401, json={"detail": "expired"}),
            httpx.Response(200, json=[{"path": "/music/a.mp3", "title": "Track A", "artist": "Art"}]),
            httpx.Response(503, json={"detail": "unavailable"}),
        ]
    )

    tracks = await hub.get_local_tracks(force=True)
    assert len(tracks) == 1
    assert tracks[0]["title"] == "Track A"
    assert login_route.call_count == 1
    assert hub._bearer_token == "fresh-jwt"
    assert status_route.call_count == 1

    # On subsequent failure, stale cache is preserved rather than overwritten with [].
    tracks_after_err = await hub.get_local_tracks(force=True)
    assert len(tracks_after_err) == 1
    assert tracks_after_err[0]["title"] == "Track A"
    assert tracks_route.call_count == 3


@pytest.mark.asyncio
@respx.mock
async def test_music_hub_caches_non_200_auth_status_probe():
    hub = MusicHub(base_url="http://music.test:8002")
    status_route = respx.get("http://music.test:8002/api/auth/status").mock(
        return_value=httpx.Response(502)
    )
    assert await hub._probe_auth_enabled() is False
    assert await hub._probe_auth_enabled() is False
    assert status_route.call_count == 1


@pytest.mark.asyncio
async def test_music_play_rejects_unknown_smart_mix_and_empty_favorites(monkeypatch):
    from app.harness.hooks import HarnessTurnContext
    from app.harness.tools import music_tools

    async def _empty_favs(*, limit=50, force=False):
        return []

    async def _bad_mix(name, limit=30):
        return {"is_error": True, "error": f"Unknown smart mix '{name}'."}

    monkeypatch.setattr(music_tools.music_hub, "get_favorites", _empty_favs)
    monkeypatch.setattr(music_tools.music_hub, "get_smart_mix", _bad_mix)

    ctx = HarnessTurnContext(session_id="sess-music-err", user_message="play chill mix")
    res_mix = await music_tools._music_play(music_tools.MusicPlayArgs(mode="smart_mix", query="chill"), ctx)
    assert res_mix.get("is_error") is True
    assert "chill" in res_mix.get("error", "")

    res_fav = await music_tools._music_play(music_tools.MusicPlayArgs(mode="favorites", query="my favorites"), ctx)
    assert res_fav.get("is_error") is True
    assert not ctx.canvas_mutated


@pytest.mark.asyncio
@respx.mock
async def test_wallgarden_get_library_all_includes_watched_sorted():
    hub = WallgardenHub(base_url="http://wg.test:8007")
    respx.get("http://wg.test:8007/sync/global").mock(
        return_value=httpx.Response(200, json={
            "fields": {
                "queue": [],
                "video_ratings": {},
                "playlists": [],
                "watched": {"vidOld": 100, "vidNew": 500},
                "blocked_channels": {},
            }
        })
    )
    respx.get("http://wg.test:8007/sync/brain/recommendations").mock(
        return_value=httpx.Response(200, json={"recommendations": []})
    )
    lib = await hub.get_library(section="all", limit=10)
    assert [w["video_id"] for w in lib.get("watched", [])] == ["vidNew", "vidOld"]
