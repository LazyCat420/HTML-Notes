"""Regression tests for round-2 cross-review fixes across harness, intent, cards, and bench."""
from __future__ import annotations

from unittest.mock import AsyncMock, patch

import pytest

from app.harness.hooks import CommittedWidget, HarnessTurnContext
from app.harness.hydration import claim_and_commit_widget, hydrate_widget_config
from app.harness.jarvis_skills import _chart_range
from app.harness.llm_gateway import LLMGateway
from app.harness.tools.notes_apps_tools import AppsExecuteActionArgs, _park_destructive_action
from app.jarvis_intent import is_compound_request, is_recipe_prompt
from app.widgets.factory import render_versus_card
from app.widgets.versus_normalize import normalize_versus_card_config
from bench.jarvis import core as bench_core
from bench.jarvis import gates as bench_gates
from bench.jarvis.core import score_quality
from bench.jarvis.suites import FULL_SUITE


@pytest.mark.asyncio
async def test_versus_normalize_idempotent_with_items_through_hydration_and_render():
    raw = {"entities": ["A", "B"], "items": [{"label": "Price", "values": [1, 2]}]}
    n1 = normalize_versus_card_config(raw)
    n2 = normalize_versus_card_config(n1)
    n3 = normalize_versus_card_config(n2)
    assert [len(x["rows"]) for x in (n1, n2, n3)] == [1, 1, 1]
    _, hyd = await hydrate_widget_config("versus_card", raw)
    assert len(hyd["rows"]) == 1
    html = render_versus_card("v-idem", hyd)
    assert html.count("Price") == 1


@pytest.mark.asyncio
async def test_destructive_action_rejects_when_widget_budget_full():
    ctx = HarnessTurnContext(session_id="s-dest", user_message="restart app")
    ctx.record_committed_widget(CommittedWidget(widget_id="w1", widget_type="data_card", title="One"))
    ctx.record_committed_widget(CommittedWidget(widget_id="w2", widget_type="data_card", title="Two"))
    with patch("app.services.app_actions.park_pending_action") as park_mock:
        res = await _park_destructive_action(AppsExecuteActionArgs(app_id="demo", action="restart", params={}), ctx)
    assert res.get("is_error") is True
    assert "confirmation_required" not in res
    park_mock.assert_not_called()


@pytest.mark.asyncio
async def test_claim_and_commit_releases_slot_on_exception_and_keeps_concurrent_claim():
    ctx = HarnessTurnContext(session_id="s-exc", user_message="two cards")
    assert ctx.try_claim_widget_slot("shared-id") is True
    with patch("app.harness.hydration.commit_widget_to_canvas", new=AsyncMock(side_effect=RuntimeError("boom"))):
        with pytest.raises(RuntimeError):
            await claim_and_commit_widget(ctx, "data_card", {"title": "A"}, widget_id="fail-id")
    assert "fail-id" not in ctx.claimed_widget_ids
    assert "shared-id" in ctx.claimed_widget_ids

    # Concurrent claim on same ID stays alive if one caller fails
    with patch("app.harness.hydration.commit_widget_to_canvas", new=AsyncMock(side_effect=RuntimeError("boom"))):
        with pytest.raises(RuntimeError):
            await claim_and_commit_widget(ctx, "data_card", {"title": "S"}, widget_id="shared-id")
    assert "shared-id" in ctx.claimed_widget_ids


def test_gateway_leading_whitespace_does_not_duplicate_prose_prefix():
    gw = object.__new__(LLMGateway)
    state = dict(
        emitted_any=False, holding_markup=False, saw_dsml=False, saw_harmony=False,
        held_parts=[], pending_tail="", leading_ws="", emitted_text="",
    )
    emitted = (
        gw._consume_content_delta("  Try `to=functions.example", state, "m", "b")
        + gw._consume_content_delta(" {}` here.", state, "m", "b")
    )
    flushed, tools = gw._flush_eof_buffers(state, [], {"web_search"}, "m", "b")
    assert tools == []
    joined = "".join(v.text for v in emitted + flushed)
    assert joined.count("Try `") == 1
    assert "`to=functions.example {}`" in joined


def test_cooking_oven_temperature_for_baking_and_spaced_five_day_crypto():
    q = "Give me a chicken recipe and the oven temperature for baking"
    assert is_compound_request(q) is False
    assert is_recipe_prompt(q) is True
    assert is_compound_request("Give me a pizza recipe and the temperature in Seattle") is True

    # Spaced "5 d" defers for crypto just like "5d" and "5 days"
    assert _chart_range("BTC 5 d chart", "crypto") is None
    assert _chart_range("BTC 5d chart", "crypto") is None
    assert _chart_range("BTC 1 week chart", "crypto") == "7d"


def test_bench_duration_bullets_followup_yield_empty_cards_music_track_and_shared_helpers():
    # Single source of truth for _clean_inline and _load_news_helpers
    assert bench_core._clean_inline is bench_gates._clean_inline
    assert bench_core._load_news_helpers is bench_gates._load_news_helpers

    # Duration-only step bullets must NOT count as measured ingredients in benchmark
    steps_only_html = (
        '<div id="r1" class="widget-container data-card" data-widget-type="data_card">'
        '<div class="answer-prose"><ul><li>Mix for 2 minutes.</li><li>Simmer for 5 minutes.</li></ul>'
        '<ol><li>Stir until smooth.</li><li>Cook on medium heat.</li><li>Serve while hot.</li></ol></div>'
        '<a href="https://a.example">A</a><a href="https://b.example">B</a></div>'
    )
    assert score_quality("give me a soup recipe", steps_only_html, expected_kind="recipe")["passed"] is False

    # Identical HTML must fail changed_from_prev
    same_html = "<h2>Tikka</h2><div class=answer-prose>Use coconut milk.</div>"
    same_res = score_quality("revise", same_html, prev_component_html=same_html, must_change_from_prev=True)
    assert any(c["name"] == "changed_from_prev" and not c["passed"] for c in same_res["checks"])

    # Dairy-free but undoubled revision must fail doubled_yield
    turn2 = next(c for c in FULL_SUITE if c.id == "multiturn_tikka_dairy_free").turns[1]
    base_html = (
        "<div class=answer-prose>Chicken tikka serves 2<h4>Ingredients</h4>"
        "<ul><li>2 cups chicken</li><li>1 cup milk</li></ul><h4>Instructions</h4>"
        "<ol><li>Mix the ingredients thoroughly.</li><li>Simmer for ten minutes.</li>"
        "<li>Serve hot over rice.</li></ol></div>"
        "<a href=https://a.com>A</a><a href=https://b.com>B</a>"
    )
    undoubled = score_quality(
        turn2.prompt,
        base_html.replace("milk", "coconut milk"),
        prev_component_html=base_html,
        expected_kind=turn2.expected_kind,
        expected_entities=turn2.expected_entities,
        must_change_from_prev=turn2.must_change_from_prev,
        expect_doubled_yield=turn2.expect_doubled_yield,
        required_any_terms=turn2.required_any_terms,
        forbidden_terms=turn2.forbidden_terms,
    )
    assert undoubled["passed"] is False
    assert any(c["name"] == "doubled_yield" and not c["passed"] for c in undoubled["checks"])

    # Empty stock_card shells must fail comparison_substance
    empty_cards = score_quality(
        "compare NVDA and AMD",
        "<div data-widget-type=stock_card>NVDA</div><div data-widget-type=stock_card>AMD</div>",
        expected_kind="comparison",
    )
    assert empty_cards["passed"] is False

    # Title-only track without path/id must fail music_payload
    title_track = score_quality(
        "play some jazz",
        "<div data-widget-type=mini_music_player data-hn-config='{\"tracks\":[{\"title\":\"Jazz\"}]}'></div>",
    )
    assert title_track["passed"] is False
