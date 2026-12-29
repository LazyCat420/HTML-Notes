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


def test_shared_music_intent_covers_polite_and_library_requests():
    from app.jarvis_intent import parse_music_intent

    assert parse_music_intent("Shuffle my music") == {"mode": "local", "query": ""}
    assert parse_music_intent("Can you play instrumental piano music?")["query"] == "instrumental piano"
    assert main.resolve_music_kind("instrumental piano") == "genre"


@pytest.mark.asyncio
async def test_agent_recipe_filters_dictionary_and_timings():
    from app.harness.hydration import _hydrate_data_card
    text = ("*Prep: 5 min · Total: 10 min*\n## Ingredients\n- 2 cups milk\n- 2 tbsp sugar\n"
            "- 1 cup cream\n- 1 tsp vanilla\n## Steps\n1. Mix the milk and sugar.\n"
            "2. Whisk in the cream and vanilla.\n3. Refrigerate for at least 2 hours.")
    cfg = {"title": "Pudding recipe", "answer": text,
           "items": [{"title": "give", "url": "https://example.org/dictionary/give"}]}
    provider = SimpleNamespace(_data_card_quality_gap=lambda card: False)
    result = await _hydrate_data_card(cfg, "give me a pudding recipe", provider, allow_recipe_synthesis=False)
    assert not result["items"] and "Total: 10 min" not in result["answer"]


@pytest.mark.asyncio
async def test_video_hydration_prefers_recording(monkeypatch):
    from app.harness.hydration import _hydrate_youtube_player
    rows = [{"title": "Landing animation", "id": "sim"}, {"title": "Landing footage", "id": "real"}]
    monkeypatch.setattr(videos.wallgarden_hub, "filter_videos", AsyncMock(return_value=rows))
    provider = SimpleNamespace(search_youtube_videos=AsyncMock(return_value=rows))
    assert (await _hydrate_youtube_player({"query": "rover landing"}, provider))["video_id"] == "real"


@pytest.mark.asyncio
async def test_ticker_intelligence_filters_unrelated_titles(monkeypatch):
    from app.services.hub.trading_hub import trading_hub
    stories = [{"title": f"NVDA results {i}", "url": f"https://example.org/news/{i}"} for i in range(3)]
    rows = stories + [{"title": "Other company", "url": "https://example.org/other"}]
    monkeypatch.setattr(trading_hub, "_fetch_stored_ticker_views",
                        AsyncMock(return_value=({"price": 1}, rows, [], [], {}, [])))
    monkeypatch.setattr(trading_hub, "_supplement_ticker_news", AsyncMock(return_value=rows))
    intel = await trading_hub.get_ticker_intelligence("NVDA", include_chart=False)
    assert [it["title"] for it in intel["news"]] == [it["title"] for it in stories]


@pytest.mark.asyncio
@pytest.mark.parametrize("sym,company,brand", [("JPM", "JPMorgan Chase & Co.", "JPMorgan Chase"),
                                                ("AMZN", "Amazon.com, Inc.", "Amazon")])
async def test_company_suffixes(sym, company, brand):
    rows = [{"title": f"{brand} headline {i}", "url": f"https://example.org/{i}"} for i in range(3)]
    provider = SimpleNamespace(stock_news=AsyncMock(return_value={
        "matches": [{"symbol": sym, "name": company}], "news": rows}))
    assert await _ticker_sources(provider, sym, []) == rows


def test_negation_rejects_recipe_inside_data_card():
    html = ('<div class="widget-container" data-widget-type="data_card"><div class="answer-prose">'
            '<p>Ingredients</p><p>• 1 cup onions</p><p>• 2 cups flour</p>'
            '<p>Steps</p><p>1. Chop the onions.</p><p>2. Add the flour.</p></div></div>')
    result = score_quality("Don't give me a recipe. Why do onions make you cry?", html, "Sulfur",
                           expected_kind="short_answer", expected_entities=("sulfur",))
    assert not next(c for c in result["checks"] if c["name"] == "no_recipe")["passed"]


def test_polite_shuffle_and_ascii_science_answer():
    assert classify("Could you shuffle my music?")["mode"] == "local"
    turn = next(c.turns[0] for c in get_suite("accuracy") if c.id == "accuracy_87")
    assert score_quality(turn.prompt, chat_text="CO2", expected_kind=turn.expected_kind,
                         expected_entities=turn.expected_entities)["passed"]


@pytest.mark.asyncio
async def test_empty_genre_discovery_returns_no_match(monkeypatch):
    monkeypatch.setattr(music_hub, "get_local_tracks", AsyncMock(return_value=[]))
    monkeypatch.setattr(music_hub, "radio_empty", AsyncMock(return_value=True))
    result = await _resolve_music_queue(MusicPlayArgs(query="ambient", kind="genre"))
    assert not result[0] and result[3]["no_match"]


@pytest.mark.asyncio
async def test_stored_company_headline_survives_outage():
    provider = SimpleNamespace(stock_news=AsyncMock(side_effect=TimeoutError),
                               news_search=AsyncMock(side_effect=TimeoutError))
    rows = [{"title": "Apple earnings beat estimates", "url": "https://example.org/a"}]
    assert await _ticker_sources(provider, "AAPL", rows, "Apple Inc.") == rows


def test_no_recipe_also_checks_chat():
    result = score_quality("Don't give me a recipe. Why do onions make you cry?",
                           chat_text="Sulfur compounds.\n## Ingredients\n- 1 onion\n- 2 cups water\n## Steps\n1. Slice onion.",
                           expected_kind="short_answer", expected_entities=("sulfur",))
    assert not next(c for c in result["checks"] if c["name"] == "no_recipe")["passed"]


def test_shared_polite_prefix_whitespace():
    from app.jarvis_intent import parse_music_intent

    assert parse_music_intent("  Can you please shuffle my music?")["mode"] == "local"
    assert parse_music_intent("Could you please play jazz?")["query"] == "jazz"


@pytest.mark.parametrize("separator", ["·", "•"])
def test_rendered_recipe_counts_first_inline_measurement(separator):
    from bench.jarvis.core import _recipe_material

    text = (f"Prep: 2 min · Cook: 8 min\nINGREDIENTS Sauce: 2 tomatoes {separator} 1 tsp salt"
            "\nMETHOD\n1. Chop the tomatoes.\n2. Add the salt.\n3. Mix together.")
    ingredients, steps = _recipe_material({"widget_prose": [text]}, 0)
    assert len(ingredients) == 2 and len(steps) == 3
    assert "2 tomatoes" in ingredients[0] and "1 tsp salt" in ingredients[1]


def test_comparison_with_only_captions_keeps_both_descriptions():
    from app.widgets.versus_normalize import normalize_versus_card_config

    cfg = {"entities": [{"name": "Alpha", "caption": "Minimal core"},
                        {"name": "Beta", "caption": "Built-in tools"}]}
    result = normalize_versus_card_config(cfg)
    assert result["rows"] == [{"label": "Overview", "values": ["Minimal core", "Built-in tools"]}]
    assert normalize_versus_card_config(result) == result
    assert "caption" not in result["entities"][0]
    assert cfg["entities"][0]["caption"] == "Minimal core"
    cfg["entities"][0].pop("caption")
    assert not normalize_versus_card_config(cfg)["rows"]


@pytest.mark.asyncio
@pytest.mark.parametrize("cost", ["$94-102", "$94 – $102", "$100", "USD 105"])
async def test_table_rejects_over_budget_range(cost):
    from app.harness.hydration import hydrate_widget_config

    cfg = {"columns": ["Model", "Price"], "rows": [["X1000", cost]]}
    with pytest.raises(ValueError, match="outside"):
        await hydrate_widget_config("table", cfg, query_hint="wireless ones under $100")
    cfg["rows"][0][1] = "$90 to $100"
    await hydrate_widget_config("table", cfg, query_hint="wireless ones up to $100")


def test_scoreboard_league_name_and_recipe_title_yield():
    from bench.jarvis.gates import _extract_yield_signals, _check_forbidden_terms

    assert _extract_yield_signals({"answer_prose": "Mix well", "text": "Curry (8 servings)"})[0] == 8
    for text, expected in [("butter/ghee → oil", True), ("butter/ghee", False)]:
        results = []
        _check_forbidden_terms(text, ["butter", "ghee"], lambda _, ok, detail, out=results: out.append(ok))
        assert results == [expected]
    q = score_quality("NBA scores", chat_text="National Basketball Association",
                      expected_kind="general", expected_entities=["NBA"])
    assert any(c["name"] == "expected_entities" and c["passed"] for c in q["checks"])
    assert not q["passed"]


def test_tutorial_prefers_explicit_topic_over_generic_series():
    from app.services.youtube_helpers import prefer_footage

    hits = [{"title": "Beginner pottery tutorial"}, {"title": "Pottery bowl tutorial part 1"}]
    assert prefer_footage(hits, "Find a beginner pottery bowl tutorial")[0] == hits[1]
    assert prefer_footage(hits, "Find a beginner pottery tutorial") == hits


@pytest.mark.parametrize("cfg", [
    {"headers": ["Model", "Price"], "rows": [("Z", "$150")]},
    {"columns": [{"key": "usd", "label": "Price"}], "rows": [{"usd": 150}]},
    {"columns": ["model", "price"], "rows": [{"model": "Z", "price": "$99–$150"}]},
])
def test_named_and_legacy_table_budgets(cfg):
    from app.harness.hydration import _check_table_budget

    with pytest.raises(ValueError, match="outside"):
        _check_table_budget(cfg, "models under $100")


@pytest.mark.parametrize("line", ["½ cup milk · ¼ cup sugar · ⅓ cup flour", "Salt · 2 cups flour · 1 cup milk"])
def test_fraction_and_unmeasured_first_ingredient(line):
    from bench.jarvis.core import _recipe_material

    items, _ = _recipe_material({"widget_prose": ["INGREDIENTS: " + line]}, 0)
    assert len(items) == 3 and line.split(" · ")[0] in items[0]


def test_polite_tutorial_ranking():
    from app.services.youtube_helpers import prefer_footage

    hits = [{"title": "Pottery tutorial"}, {"title": "Pottery bowl tutorial"}]
    for phrase in ("Pull up", "Could you play", "Show me a video of"):
        assert prefer_footage(hits, phrase + " a pottery bowl tutorial")[0] == hits[1]


def test_paired_substitutions_with_multiple_words():
    from bench.jarvis.gates import _check_forbidden_terms

    results = []
    _check_forbidden_terms("milk / heavy cream → oat milk", ["milk", "cream"],
                           lambda _, ok, detail: results.append(ok))
    assert results == [True]


def test_doubled_heading_is_not_an_ingredient():
    from bench.jarvis.core import _recipe_material

    for sep in ("•", "·"):
        line = f"Ingredients (doubled) {sep} 2 cups flour {sep} Salt {sep} Pepper {sep} 1 tsp oil"
        items, _ = _recipe_material({"widget_prose": [line]}, 0)
        assert len(items) == 4 and "doubled" not in str(items)
