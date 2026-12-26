"""Regression tests for round-3 closing-check findings."""
from __future__ import annotations

import json
from unittest.mock import AsyncMock, patch

import pytest

from app.harness.hooks import HarnessTurnContext
from app.harness.tools.music_tools import MusicPlayArgs, _music_play
from app.jarvis_intent import is_compound_request, is_recipe_prompt
from app.widgets.factory import render_stock_card, render_versus_card
from app.widgets.versus_normalize import normalize_versus_card_config
from bench.jarvis.core import score_quality
from bench.jarvis.gates import _extract_yield_signals, _track_has_resource, check_followup_gates


def test_r3_city_temperature_for_seattle_vs_oven_temperature_for_baking():
    city_q = "Give me a pizza recipe and the temperature for Seattle"
    assert is_compound_request(city_q) is True
    assert is_recipe_prompt(city_q) is False

    bake_q = "Give me a chicken recipe and the oven temperature for baking"
    assert is_compound_request(bake_q) is False
    assert is_recipe_prompt(bake_q) is True

    food_q = "Give me a chicken recipe and the safe temperature for chicken"
    assert is_compound_request(food_q) is False
    assert is_recipe_prompt(food_q) is True


def test_r3_canonical_versus_rows_preserve_top_level_winner_idempotently():
    raw = {"entities": ["A", "B"], "rows": [{"label": "Price", "values": [1, 2]}], "winner": "A"}
    n1 = normalize_versus_card_config(raw)
    n2 = normalize_versus_card_config(n1)
    assert len(n1["rows"]) == 2 and n1["rows"][-1]["winner"] == 0
    assert len(n2["rows"]) == 2
    html = render_versus_card("v-win", n1)
    assert "Overall" in html and "Winner" in html

    # Category winner must NOT suppress a different overall winner
    diff_win = {"entities": ["A", "B"], "rows": [{"label": "Price", "values": [1, 2], "winner": 0}], "winner": "B"}
    d1 = normalize_versus_card_config(diff_win)
    d2 = normalize_versus_card_config(d1)
    assert len(d1["rows"]) == 2 and d1["rows"][0]["winner"] == 0 and d1["rows"][1]["winner"] == 1
    assert len(d2["rows"]) == 2


def test_r3_empty_stock_snapshot_defaults_fail_comparison_substance():
    s1 = render_stock_card("s-nvda", {"symbol": "NVDA"})
    s2 = render_stock_card("s-amd", {"symbol": "AMD"})
    res = score_quality("compare NVDA and AMD", s1 + s2, expected_kind="comparison")
    assert res["passed"] is False


def test_r3_music_track_resource_matches_widgets_js():
    assert _track_has_resource("Jazz") is False
    assert _track_has_resource({"url": "song.mp3"}) is False
    assert _track_has_resource({"title": "Jazz"}) is False
    assert _track_has_resource({"path": "song.mp3"}) is False
    assert _track_has_resource({"video_id": "abc"}) is False
    assert _track_has_resource({"isYoutube": False, "youtubeId": "abc"}) is False
    assert _track_has_resource({"path": "/music/jazz.mp3", "isYoutube": False}) is True
    assert _track_has_resource({"id": "abc123"}) is True
    assert _track_has_resource({"youtubeId": "dQw4w9WgXcQ"}) is True
    assert _track_has_resource({"track_id": "youtube://dQw4w9WgXcQ"}) is True


def test_r3_doubled_yield_strict_servings_and_fractional_quantities():
    checks = []
    p = lambda n: {"answer_prose": f"Serves {n}", "unordered_items": ["2 cups chicken"]}
    check_followup_gates(p(3), "", p(2), True, True, [], [], lambda n, ok, d: checks.append((n, ok)))
    assert ("doubled_yield", False) in checks

    # Tripling (2 -> 6) must also fail bounded doubling check
    checks_triple = []
    check_followup_gates(p(6), "", p(2), True, True, [], [], lambda n, ok, d: checks_triple.append((n, ok)))
    assert ("doubled_yield", False) in checks_triple

    # Labelled "Servings: 3" overrides doubled ingredient quantities
    checks_lbl = []
    pl = lambda n, q: {"answer_prose": f"Servings: {n}", "unordered_items": [f"{q} cups chicken"]}
    check_followup_gates(pl(3, 4), "", pl(2, 2), True, True, [], [], lambda n, ok, d: checks_lbl.append((n, ok)))
    assert ("doubled_yield", False) in checks_lbl

    checks_ok = []
    check_followup_gates(p(4), "", p(2), True, True, [], [], lambda n, ok, d: checks_ok.append((n, ok)))
    assert ("doubled_yield", True) in checks_ok

    # Fractional and spaced mixed quantities parse accurately without serving labels
    assert _extract_yield_signals({"unordered_items": ["1/2 cup milk"]}) == (None, 0.5)
    assert _extract_yield_signals({"unordered_items": ["1 cup milk"]}) == (None, 1.0)
    assert _extract_yield_signals({"unordered_items": ["1 1/2 cups flour"]}) == (None, 1.5)
    assert _extract_yield_signals({"unordered_items": ["1 1 / 2 cups flour"]}) == (None, 1.5)
    checks_frac = []
    check_followup_gates(
        {"answer_prose": "Doubled", "unordered_items": ["1 cup coconut milk"]},
        "",
        {"answer_prose": "Original", "unordered_items": ["1/2 cup milk"]},
        True, True, [], [],
        lambda n, ok, d: checks_frac.append((n, ok)),
    )
    assert ("doubled_yield", True) in checks_frac


@pytest.mark.asyncio
async def test_r3_music_mount_uses_shared_claim_and_commit_releasing_slot_on_error():
    ctx = HarnessTurnContext(session_id="s-r3-m", user_message="play jazz")
    with (
        patch("app.harness.tools.music_tools._resolve_music_queue", new=AsyncMock(return_value=([], "", "radio", None))),
        patch("app.harness.tools.music_tools.commit_widget_to_canvas", new=AsyncMock(side_effect=RuntimeError("boom"))),
    ):
        with pytest.raises(RuntimeError):
            await _music_play(MusicPlayArgs(query="jazz", mode="radio"), ctx)
    assert "music-player" not in ctx.claimed_widget_ids
