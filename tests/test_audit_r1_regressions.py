"""Targeted regressions for cross-review hardening across harness, intent, cards, and bench."""
from __future__ import annotations

import asyncio
import json
from unittest.mock import AsyncMock, patch

import pytest

from app.harness.hooks import CommittedWidget, HarnessTurnContext, HookPipeline, ToolExecutionRecord, _widget_fallback_summary
from app.harness.hydration import _is_recipe_request, _synthesize_recipe_card, hydrate_widget_config
from app.harness.jarvis_skills import _chart_range
from app.harness.json_repair import could_be_incomplete_tool_json, is_degenerate_prompt_echo
from app.harness.llm_gateway import LLMGateway
from app.harness.loop import AgentHarness
from app.harness.registry import EmptyToolArgs, ToolRegistry
from app.harness.tools import register_all_tools
from app.harness.tools.trading_tools import CryptoQuoteArgs, _build_briefing_card_cfg, _crypto_quote
from app.jarvis_intent import chart_asset_kind, is_compound_request, is_news_prompt, is_recipe_prompt
from app.recipe_text import _recipe_answer_is_substantive, _recipe_sections, _text_has_cooking_intent
from app.widgets.factory import render_stock_card, render_versus_card
from app.widgets.versus_normalize import normalize_versus_card_config
from bench.jarvis.core import STANDARD_PROMPTS, score_quality
from bench.jarvis.suites import SWEET_SUITE


def test_incomplete_tool_json_and_numeric_answers():
    raw_widget = json.dumps({"widget_type": "data_card", "title": "A" * 145, "config": {}})
    assert could_be_incomplete_tool_json(raw_widget[:170]) is True
    late_keys = json.dumps({"arguments": {"config": {"answer": "x" * 200}, "widget_type": "data_card"}, "name": "canvas_upsert_widget"})
    assert could_be_incomplete_tool_json(late_keys[:180]) is True
    assert could_be_incomplete_tool_json("Here is your summary.") is False

    # Numeric, currency, and percentage answers are substantive, not search-query echoes
    assert is_degenerate_prompt_echo("2 cups of flour.", "How many cups of flour for one loaf?") is False
    assert is_degenerate_prompt_echo("$141.83 per share.", "What is NVDA price per share?") is False
    assert is_degenerate_prompt_echo("75% hydration.", "What hydration for sourdough?") is False


def test_gateway_inline_code_example_followed_by_real_call_and_no_duplicate_preamble():
    gw = object.__new__(LLMGateway)
    for parts in (
        ["Use `to=functions.example", " {}` here. to=functions.web_search {}"],
        ["Use `to=functions.example {}` here. to=functions.web_search {}"],
    ):
        state = dict(
            emitted_any=False, holding_markup=False, saw_dsml=False, saw_harmony=False,
            held_parts=[], pending_tail="", leading_ws="", emitted_text="",
        )
        emitted = [v for p in parts for v in gw._consume_content_delta(p, state, "m", "b")]
        flushed, tools = gw._flush_eof_buffers(state, [], {"web_search"}, "m", "b")
        assert len(tools) == 1 and tools[0]["function"]["name"] == "web_search"
        joined = "".join(v.text for v in emitted + flushed)
        assert "`to=functions.example {}`" in joined
        assert "web_search" not in joined

    state2 = dict(
        emitted_any=False, holding_markup=False, saw_dsml=False, saw_harmony=False,
        held_parts=[], pending_tail="", leading_ws="", emitted_text="",
    )
    e2 = gw._consume_content_delta("Checking now. to=functions.web_search {}", state2, "m", "b")
    f2, t2 = gw._flush_eof_buffers(state2, [], {"web_search"}, "m", "b")
    assert len(t2) == 1
    assert "".join(v.text for v in e2 + f2).strip() == "Checking now."


@pytest.mark.asyncio
async def test_rejected_research_does_not_replenish_canvas_budget():
    reg = ToolRegistry()
    reg.register(name="canvas_upsert_widget", description="", args_model=EmptyToolArgs)(lambda a, c: {"ok": True})
    reg.register(name="web_search", description="", args_model=EmptyToolArgs)(lambda a, c: {"ok": True})
    hooks = HookPipeline(reg)
    ctx = HarnessTurnContext(session_id="s-rej", user_message="research", total_tool_calls=8)

    _, _, rej_canvas = await hooks.pre_tool(ctx, "canvas_upsert_widget", {})
    assert rej_canvas is not None
    _, _, rej_search = await hooks.pre_tool(ctx, "web_search", {})
    assert rej_search is not None
    await hooks.post_tool(ctx, "web_search", {}, rej_search, consumed_budget=False)
    # Canvas budget must remain exhausted after rejected research call
    _, _, rej_canvas_again = await hooks.pre_tool(ctx, "canvas_upsert_widget", {})
    assert rej_canvas_again is not None
    assert ctx.total_tool_calls == 8


def test_intent_outdoor_temp_typographic_apostrophe_and_crypto_five_day():
    assert is_compound_request("Give me a pizza recipe and check the temperature outside") is True
    assert is_recipe_prompt("Give me a pizza recipe and check the temperature outside") is False
    assert is_compound_request("How do I bake a cake and what temperature?") is False

    # Typographic curly apostrophes match negation guards across all domains
    assert chart_asset_kind("Don\u2019t show me an NVDA chart") is None
    assert is_recipe_prompt("I don\u2019t want a recipe, just boiling time") is False
    assert is_news_prompt("Don\u2019t show me any news") is False

    # Explicit 5-day crypto window defers, while 1-week crypto maps to 7d
    assert _chart_range("Bitcoin chart for the last 5 days", "crypto") is None
    assert _chart_range("BTC 5d chart", "crypto") is None
    assert _chart_range("Bitcoin chart over the last week", "crypto") == "7d"


def test_recipe_numbered_headings_duration_exclusion_and_hydration_exclusions():
    numbered = "1. Ingredients\n- 2 eggs\n- 1 cup milk\n2. Instructions\n- Whisk eggs together.\n- Stir in milk."
    ing, stp = _recipe_sections(numbered)
    assert len(ing) == 2 and len(stp) == 2
    assert _recipe_answer_is_substantive(numbered) is True

    steps_only = "- Mix for 2 minutes.\n- Simmer for 5 minutes.\n1. Stir until smooth.\n2. Serve while hot."
    ing2, _ = _recipe_sections(steps_only)
    assert ing2 == []
    assert _recipe_answer_is_substantive(steps_only) is False

    for q in (
        "Why does chicken soup get cloudy?",
        "no recipe, just the ingredients for chicken pot pie",
        "What is a good substitute for cream in chicken curry?",
    ):
        assert _text_has_cooking_intent(q) is False
        assert _is_recipe_request(q, {"title": "Kitchen Answer", "answer": "Explanation."}) is False


@pytest.mark.asyncio
async def test_versus_mixed_rows_briefing_stubs_and_recipe_fallback_speech():
    mixed = normalize_versus_card_config({
        "entities": ["A", "B"],
        "rows": [
            {"metric": "Price", "values": [1, 2], "winner": "A"},
            {"label": "Weight", "left": 3, "right": 4},
        ],
    })
    assert len(mixed["rows"]) == 2
    assert mixed["rows"][0] == {"label": "Price", "values": ["1", "2"], "winner": 0}
    assert mixed["rows"][1] == {"label": "Weight", "values": ["3", "4"]}
    _, hyd = await hydrate_widget_config("versus_card", mixed)
    html = render_versus_card("v-mixed", hyd)
    assert "Price" in html and "Weight" in html

    # Briefing builder strips unresolved Google News stubs on both market and watchlist
    brief = {
        "session_date": "2026-12-26",
        "market_headlines": [
            {"title": "Good market story", "url": "https://reuters.com/mkt", "publisher": "Reuters"},
            {"title": "Stub market story", "url": "https://news.google.com/rss/articles/bad1", "publisher": "Google"},
        ],
        "watchlist_highlights": {
            "headlines": [
                {"title": "Stub watchlist story", "url": "https://news.google.com/rss/articles/bad2", "publisher": "Google"},
            ]
        },
    }
    with patch("app.services.search.resolve_google_news_links", new=AsyncMock(return_value=None)):
        cfg = await _build_briefing_card_cfg(brief, limit=5)
    assert all("news.google.com/" not in (it.get("url") or "") for it in cfg["items"])

    # Synthesized recipe carries overview and fallback speech trims overview instead of reading recipe body
    fake_main = type("M", (), {
        "build_answer_config": AsyncMock(return_value={
            "title": "Classic Pizza",
            "overview": "Crisp Neapolitan pizza baked hot with fresh mozzarella and basil.",
            "answer": "## Ingredients\n- 500g flour\n- 325ml water\n## Steps\n1. Mix dough.\n2. Bake at 500F for 8 minutes.",
        })
    })()
    with patch("app.recipe_extract.build_recipe_card", new=AsyncMock(return_value=None)):
        merged = await _synthesize_recipe_card({"title": "Pizza"}, "give me a pizza recipe", fake_main)
    assert merged and merged.get("overview")
    w = CommittedWidget(widget_id="r1", widget_type="data_card", title="Classic Pizza", config=merged)
    spoken = _widget_fallback_summary(w)
    assert "500g flour" not in spoken and "Neapolitan" in spoken


@pytest.mark.asyncio
async def test_two_widget_cap_enforced_across_prior_commit_crypto_quote_and_errors():
    ctx = HarnessTurnContext(session_id="s-cap", user_message="weather and BTC ETH")
    ctx.canvas_mutated = True
    ctx.record_committed_widget(CommittedWidget(widget_id="weather-seattle", widget_type="weather", title="Seattle"))

    btc = {"coin_id": "bitcoin", "symbol": "BTC", "name": "Bitcoin", "price": 50000.0}
    eth = {"coin_id": "ethereum", "symbol": "ETH", "name": "Ethereum", "price": 2000.0}
    async def fake_fetch(raw, range_):
        return btc if "btc" in raw.lower() else eth
    async def fake_commit(sid, wtype, cfg, widget_id=None, **kw):
        return widget_id, f'data: {{"type":"component","id":"{widget_id}"}}\n\n', wtype, cfg

    with (
        patch("app.harness.tools.trading_tools._resolve_and_fetch_coin", side_effect=fake_fetch),
        patch("app.harness.tools.trading_tools.commit_widget_to_canvas", side_effect=fake_commit),
    ):
        res = await _crypto_quote(CryptoQuoteArgs(coins=["BTC", "ETH"], place_card=True), ctx)
    assert len(res["mounted_widget_ids"]) == 1
    assert len(ctx.committed_widgets) == 2

    # Error after 2nd commit must NOT reopen tools in _select_iter_tools
    ctx.tool_history.append(ToolExecutionRecord(tool="web_search", args={}, result={"is_error": True}, is_error=True))
    harness = AgentHarness(registry=register_all_tools())
    assert harness._select_iter_tools(ctx, [{"function": {"name": "web_search"}}], iteration=2) is None


def test_benchmark_universal_and_domain_gates():
    assert STANDARD_PROMPTS == [c.prompt for c in SWEET_SUITE]

    # Closing DSML tag fails no_tool_leak
    dsml_res = score_quality(
        "play some jazz",
        '<div data-widget-type="mini_music_player" data-hn-config=\'{"genre":"jazz"}\'></div>',
        "</\uff5cDSML\uff5c calls>",
    )
    assert dsml_res["passed"] is False

    # queueLabel-only music widget fails music_payload
    label_only = score_quality(
        "play some jazz",
        '<div data-widget-type="mini_music_player" data-hn-config=\'{"queueLabel":"Jazz"}\'></div>',
    )
    assert label_only["passed"] is False

    # Truncated component answer_prose fails no_truncated_clause
    trunc_prose = score_quality(
        "why does a recipe for pizza dough need cold fermentation?",
        '<div class="answer-prose">Cold fermentation slows yeast activity and gives enzymes more time to break starches down into sugars, improving flavor and the\u2026</div>',
        expected_kind="general",
        expected_entities=("fermentation",),
    )
    assert trunc_prose["passed"] is False

    # Stock card + substantive chat explanation passes general/bare-widget gates
    stock_html = render_stock_card("s-nvda", {"symbol": "NVDA"})
    explained = score_quality(
        "Why did NVDA stock price drop today?",
        stock_html,
        "NVDA shares dropped after the company issued weaker guidance than investors expected, prompting analysts to lower their estimates.",
        expected_kind="general",
        expected_entities=("NVDA",),
        forbid_bare_widgets=("stock_card",),
    )
    assert explained["passed"] is True
