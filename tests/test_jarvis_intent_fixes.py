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
