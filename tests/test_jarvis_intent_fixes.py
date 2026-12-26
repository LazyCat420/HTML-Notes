"""Regression tests for shared JARVIS intent routing fixes."""
from __future__ import annotations

import pytest

import app.jarvis_intent as ji
from app.intent_lexicon import extract_music_genre


@pytest.mark.parametrize("prompt", [
    "play it again",
    "play the next song",
    "play the next track",
    "play previous",
    "play the same song",
    "play something else",
    "play a podcast",
    "play an audiobook",
    "play a video",
    "play a movie",
    "play a trailer",
    "play a clip",
    "play youtube",
])
def test_r1_f14_playback_controls_and_non_music_defer(prompt):
    assert ji.parse_music_intent(prompt) is None
    assert not ji.is_music_prompt(prompt)
    assert ji.classify_prompt_bucket(prompt) != "music"


def test_r1_f15_explicit_music_subjects_preserved():
    assert ji.parse_music_intent("play Take On Me by a-ha") == {
        "mode": "auto", "query": "take on me a-ha"}
    assert ji.parse_music_intent("play the Beatles") == {
        "mode": "auto", "query": "the beatles"}
    assert ji.parse_music_intent("play rock & roll") == {
        "mode": "auto", "query": "rock & roll"}
    # Genre asks still strip request scaffolding.
    assert ji.parse_music_intent("play some jazz")["query"] == "jazz"
    assert ji.parse_music_intent("play jazz radio") == {
        "mode": "radio", "query": "jazz"}
    assert extract_music_genre("play a-ha") == "a-ha"
    assert extract_music_genre("play rock & roll") == "rock & roll"


@pytest.mark.parametrize("prompt,query", [
    ("play the song called My Way by Frank Sinatra", "my way by frank sinatra"),
    ("play the song called Song 2 by Blur", "song 2 by blur"),
    ("play a track named My Way by Frank Sinatra", "my way by frank sinatra"),
    ("play the song named Song 2 by Blur", "song 2 by blur"),
    ("play the song called Dont Stop Me Now", "dont stop me now"),
    ("play music by A Tribe Called Quest", "a tribe called quest"),
    ("play A Tribe Called Quest", "a tribe called quest"),
    ("play Crazy Little Thing Called Love", "crazy little thing called love"),
    ("play A Boy Named Sue", "a boy named sue"),
])
def test_r2_f2_explicit_title_boundary_preserves_title_words(prompt, query):
    assert ji.parse_music_intent(prompt) == {"mode": "auto", "query": query}


@pytest.mark.parametrize("prompt", [
    "play jazz and show BTC price",
    "play jazz and show NVDA stock price",
    "play jazz and compare eth price",
    "play jazz and show a bitcoin chart",
    "play jazz and show TSLA",
])
def test_r1_f16_compound_music_and_finance_defers(prompt):
    assert ji.is_compound_request(prompt)
    assert ji.parse_music_intent(prompt) is None
    assert ji.classify_prompt_bucket(prompt) == "other"


def test_r1_f16_same_domain_comparisons_stay_single_intent():
    assert not ji.is_compound_request("chart of NVDA and SPY price")
    assert not ji.is_compound_request("play jazz and blues")


@pytest.mark.parametrize("prompt", [
    "show a pizza recipe video",
    "pizza recipe youtube",
    "watch a pizza recipe",
    "show me a recipe clip for pasta",
    "pizza recipe trailer",
])
def test_r1_f17_recipe_video_requests_defer(prompt):
    assert not ji.is_recipe_prompt(prompt)
    assert ji.classify_prompt_bucket(prompt) != "recipe"


def test_r1_f17_written_recipe_still_classifies():
    assert ji.is_recipe_prompt("make me a pizza recipe")
    assert ji.classify_prompt_bucket("make me a pizza recipe") == "recipe"


@pytest.mark.parametrize("prompt", [
    "BTC vs ETH chart",
    "compare bitcoin and ethereum price",
    "$BTC vs $ETH chart",
    "NVDA vs Bitcoin price chart",
    "NVDA and Bitcoin price chart",
])
def test_r1_f33_comparison_and_mixed_asset_charts_defer(prompt):
    assert ji.chart_asset_kind(prompt) is None
    assert not ji.is_finance_chart_prompt(prompt)


@pytest.mark.parametrize("prompt,kind", [
    ("show me a chart of bitcoin price", "crypto"),
    ("chart $BTC", "crypto"),
    ("chart of SOL", "crypto"),
    ("chart NVDA", "stock"),
    ("chart of NVDA vs SPY", "stock"),
])
def test_r1_f33_single_asset_charts_still_classify(prompt, kind):
    assert ji.chart_asset_kind(prompt) == kind
    assert ji.is_finance_chart_prompt(prompt)


def test_polite_music_title_boundary_preserves_song_two():
    assert ji.parse_music_intent("play me the song called Song 2 by Blur") == {
        "mode": "auto", "query": "song 2 by blur",
    }
    assert ji.parse_music_intent("play some music called My Way") == {
        "mode": "auto", "query": "my way",
    }


@pytest.mark.asyncio
async def test_three_way_mixed_stock_comparison_defers_and_greeting_comma_resolves(monkeypatch):
    from types import SimpleNamespace
    import app.main as main
    from app.harness import jarvis_skills as js

    seen = []

    async def fake_router(spec, session_id, message):
        seen.append(spec)
        cfg = {"symbol": "NVDA", "labels": ["Jan"], "values": [100.0]}
        if spec.get("range"):
            cfg["range"] = spec["range"]
        return ("stock_card", "stock", cfg)

    monkeypatch.setattr(main, "build_router_widget", fake_router)
    req3 = SimpleNamespace(message="chart NVDA vs MSFT vs Apple", session_id="s1")
    skill3 = js.classify(req3.message)
    assert skill3 is not None
    assert await js._prepare_canvas_skill(skill3, req3) is None
    assert seen == []

    for single in ("Hey Jarvis, chart NVDA", "chart NVDA, 6 months"):
        req = SimpleNamespace(message=single, session_id="s1")
        skill = js.classify(single)
        assert skill is not None, single
        prepared = await js._prepare_canvas_skill(skill, req)
        assert prepared is not None, single
    assert [s["query"] for s in seen] == ["NVDA", "NVDA"]


@pytest.mark.parametrize("prompt", [
    "Don't show me the AAPL stock chart",
    "do not show me a chart of NVDA",
    "stop showing charts of BTC",
    "no chart for AAPL please",
    "explain bitcoin price without a chart",
])
def test_negated_chart_requests_defer(prompt):
    assert ji.is_negated_request(prompt)
    assert ji.chart_asset_kind(prompt) is None
    assert ji.classify_prompt_bucket(prompt) == "other"


@pytest.mark.parametrize("prompt", [
    "I don't want a recipe, just tell me how long to boil eggs",
    "not a recipe, just explain sourdough starter",
    "no recipe please, just tips for boiling eggs",
    "don't give me a pizza recipe",
    "tell me how long to bake chicken without a recipe",
])
def test_negated_recipe_requests_defer(prompt):
    assert ji.is_negated_request(prompt)
    assert not ji.is_recipe_prompt(prompt)
    assert ji.classify_prompt_bucket(prompt) == "other"


@pytest.mark.parametrize("prompt", [
    "don't show me news today",
    "do not give me top headlines",
    "stop the news",
    "no news today",
    "no headlines please",
    "summarize my day without news",
])
def test_negated_news_requests_defer(prompt):
    assert ji.is_negated_request(prompt)
    assert not ji.is_news_prompt(prompt)
    assert ji.classify_prompt_bucket(prompt) == "other"


@pytest.mark.parametrize("prompt", [
    "Why did NVDA stock price drop today?",
    "Should I buy AAPL at this price?",
    "Why is Bitcoin price crashing?",
    "What is the analyst price target for TSLA?",
    "Is MSFT stock worth buying at this price?",
    "Explain why ETH price surged today",
    "NVDA earnings and stock price outlook",
])
def test_analytical_and_advisory_finance_questions_defer(prompt):
    assert ji.chart_asset_kind(prompt) is None
    assert not ji.is_finance_chart_prompt(prompt)
    assert ji.classify_prompt_bucket(prompt) == "other"


@pytest.mark.parametrize("prompt,kind", [
    ("show me a chart of bitcoin price", "crypto"),
    ("NVDA 5d chart", "stock"),
    ("AAPL 5y chart", "stock"),
    ("MSFT 10 years", "stock"),
    ("bitcoin price over the last 30 days", "crypto"),
    ("BTC price", "crypto"),
])
def test_valid_chart_asks_remain_classified(prompt, kind):
    assert ji.chart_asset_kind(prompt) == kind
    assert ji.is_finance_chart_prompt(prompt)


@pytest.mark.parametrize("prompt", [
    "sourdough recipe with hydration ratios and baking temps",
    "sourdough recipe with hydration ratios and baking temperatures",
    "How do I bake a cake and what temperature?",
    "chocolate cake recipe without eggs",
])
def test_cooking_temperature_and_ingredient_exclusions_stay_single_recipe(prompt):
    assert not ji.is_compound_request(prompt)
    assert ji.is_recipe_prompt(prompt)
    assert ji.classify_prompt_bucket(prompt) == "recipe"


def test_real_recipe_plus_weather_stays_compound():
    assert ji.is_compound_request("bake a cake and check the weather forecast")
    assert ji.is_compound_request("play jazz and show me the temperature outside")
