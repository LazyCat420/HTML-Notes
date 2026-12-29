from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

import app.main as main
from app.harness.jarvis_skills import classify, _music_reply, _prepare_canvas_skill
from app.harness.live_results import performance_card, score_summary
from app.harness.tools import wallgarden_tools as videos
from app.harness.tools.music_tools import MusicPlayArgs, _resolve_music_queue, music_hub
from app.services.hub.genre_queue import genre_queue
from app.services.ticker_news import _ticker_sources
from bench.jarvis.core import score_quality
from bench.jarvis.suites import get_suite


def test_genre_uses_tags_and_album_not_song_title():
    title = {"genre": "Hip-Hop", "title": "Classical (Intro)"}
    tagged = {"genre": "Classical", "title": "Overture"}
    assert genre_queue([title, tagged], "classical") == [tagged]
    assert genre_queue([title], "hip") == [title]
    assert not genre_queue([title], "hopeless")
    assert genre_queue([{"album": "Bossa nova classics"}], "bossa nova")


@pytest.mark.asyncio
async def test_radio_starts_with_local_genre_and_shuffle_has_real_tracks(monkeypatch):
    tracks = [{"genre": "Jazz", "path": "/a"}, {"genre": "Pop", "path": "/b"}]
    monkeypatch.setattr(music_hub, "get_local_tracks", AsyncMock(return_value=tracks))
    for prompt, size in [("Play jazz radio", 1), ("Shuffle my music", 2),
                         ("Play some music from my local library", 2)]:
        sk = classify(prompt)
        args = MusicPlayArgs(mode=sk["mode"], query=sk["query"], kind=sk["kind"])
        assert len((await _resolve_music_queue(args))[0]) == size
    assert "No tracks" in _music_reply({"label": "ambient"})
    assert "Queued" in _music_reply({"first_track": {"title": "A"}})


@pytest.mark.asyncio
async def test_comparison_uses_requested_period(monkeypatch):
    sk = classify("compare NVDA and AMD stock performance over 6 months")
    assert sk["range"] == "6mo"
    async def snapshot(symbol, range_):
        return dict(symbol=symbol, range=range_, values=[10, 12 if symbol == "AMD" else 9])
    monkeypatch.setattr(main, "stock_snapshot", snapshot)
    cfg = await performance_card(sk["symbols"], sk["range"])
    assert cfg["rows"][-1]["values"] == ["-10.00%", "+20.00%"]
    monkeypatch.setattr(main, "stock_snapshot", AsyncMock(return_value={"is_error": True}))
    assert await performance_card(sk["symbols"], sk["range"]) is None


@pytest.mark.asyncio
async def test_scores_use_provider_events_or_no_card(monkeypatch):
    sk = classify("what are the latest NBA scores?")
    assert sk["skill"] == "scores"
    assert classify("don't show NBA scores") is None
    monkeypatch.setattr(main, "sports_scores", AsyncMock(return_value={"events": []}))
    assert await _prepare_canvas_skill(sk, None) is None
    game = {"state": "post", "home": {"name": "Home", "score": 2}, "away": {"name": "Away", "score": 0}}
    assert score_summary({"events": [game]}) == "Away 0, Home 2."
    assert "no live" in score_summary({"events": [dict(game, state="pre")]})


@pytest.mark.asyncio
async def test_prefer_footage_unless_animation_requested(monkeypatch):
    rows = [{"title": "Landing animation"}, {"title": "Landing footage"}]
    monkeypatch.setattr(main, "search_youtube_videos", AsyncMock(return_value=rows))
    monkeypatch.setattr(videos.wallgarden_hub, "filter_videos", AsyncMock(return_value=rows))
    args = videos.YouTubeSearchArgs(query="rover landing", auto_play=False)
    for prompt, first in [("show the landing", 1), ("show landing animation", 0)]:
        result = await videos._youtube_search(args, SimpleNamespace(user_message=prompt))
        assert result["videos"][0] == rows[first]


@pytest.mark.asyncio
async def test_news_discards_unrelated_feed_items_and_duplicate_links():
    rows = [{"title": f"Nvidia headline {i}", "url": f"https://example.org/news/{i}"} for i in range(3)]
    provider = SimpleNamespace(stock_news=AsyncMock(return_value={
        "matches": [{"name": "Nvidia Corporation", "symbol": "NVDA"}], "news": rows}))
    result = await _ticker_sources(provider, "NVDA", [{"title": "Other", "url": "https://example.org/x"}])
    assert result == rows


def test_benchmark_ground_truth():
    assert sum(len(case.turns) for case in get_suite("accuracy")) == 100
    for answer, expected in [("408", True), ("4080", False)]:
        assert score_quality("17 times 24?", chat_text=answer, expected_kind="short_answer",
                             expected_entities=("408",))["passed"] is expected


@pytest.mark.asyncio
async def test_unverified_benchmark_numbers_rejected():
    from app.harness.hydration import hydrate_widget_config

    cfg = {"entities": [{"name": "A"}, {"name": "B"}],
           "rows": [{"label": "Latency", "values": ["1ms", "2ms"]}]}
    with pytest.raises(ValueError, match="qualitative"):
        await hydrate_widget_config("versus_card", cfg, query_hint="Compare two backend frameworks")


def test_radio_query_is_not_a_track():
    html = """<div class="widget-container" data-widget-type="mini_music_player"
              data-hn-config='{"genre":"jazz","autoplay":true}'></div>"""
    assert not score_quality("play jazz", html, expected_kind="music")["passed"]
