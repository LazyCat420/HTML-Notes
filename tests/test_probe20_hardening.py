"""Unit tests for the 20-question hardening fixes in html-notes."""
from __future__ import annotations

import asyncio
from unittest.mock import AsyncMock, patch

import httpx
import pytest

import app.main as app_main
from app.harness.hedging import run_hedged_attempts
from app.harness.hooks import CommittedWidget, HarnessTurnContext
from app.harness.hydration import _hydrate_checklist, _sanitize_data_card_items
from app.harness.json_repair import (
    clean_spoken_reply,
    is_degenerate_prompt_echo,
    looks_like_tool_markup,
    strip_dangling_tool_markup,
)
from app.harness.llm_gateway import LLMGateway, _split_safe_streaming_prefix
from app.harness.tools import register_all_tools
from app.harness.tools.canvas_tools import _resolve_same_turn_widget_id
from app.harness.tools.notes_apps_tools import _notes_list, _notes_search, NotesSearchArgs
from app.harness.tools.trading_tools import CryptoQuoteArgs, _crypto_quote
from app.harness.registry import EmptyToolArgs
from app.harness.tool_scope import select_tool_names_for_turn
from app.services.hub.trading_hub import TradingHub


def test_dsml_markup_detection_and_stripping():
    dsml = "</｜DSML｜ parameter>\n</｜DSML｜ invoke>\n</｜DSML｜ calls>"
    assert looks_like_tool_markup(dsml) is True
    assert strip_dangling_tool_markup(dsml) == ""
    assert strip_dangling_tool_markup("Here are the scores.<｜DSML｜function_calls>") == "Here are the scores."
    safe, tail = _split_safe_streaming_prefix("Hello </｜DSML｜ parameter>")
    assert safe == "Hello "
    assert tail.startswith("</｜DSML｜")


def test_degenerate_prompt_echo_detection():
    assert is_degenerate_prompt_echo("'s the weather in Seattle today and this week?", "What is the weather in Seattle today and this week?") is True
    assert is_degenerate_prompt_echo("me a full breakdown of NVDA stock right now.", "Give me a full breakdown of NVDA stock right now") is True
    assert is_degenerate_prompt_echo("-hosted apps and services do I have available?", "What self-hosted apps and services do I have available?") is True
    assert is_degenerate_prompt_echo("What's the weather in Tokyo?", "Show me my trading bot portfolio performance") is True
    assert is_degenerate_prompt_echo("favorites", "What playlists and favorites do I have in my music player library?") is True
    assert is_degenerate_prompt_echo("Seattle is 40°F and overcast today with rain expected this week.", "What is the weather in Seattle today and this week?") is False
    assert is_degenerate_prompt_echo("Yes, US markets are closed today for the holiday.", "Is the stock market open?") is False


def test_clean_spoken_reply_strips_unbalanced_quotes():
    assert clean_spoken_reply('"Now playing Sun Ra from your local library."') == "Now playing Sun Ra from your local library."
    assert clean_spoken_reply('"Now playing — Sun Ra, starting with "\'Round Midnight," with 30 tracks.') == 'Now playing — Sun Ra, starting with "\'Round Midnight," with 30 tracks.'
    assert clean_spoken_reply('Playing "Lofi Girl" now.') == 'Playing "Lofi Girl" now.'


@pytest.mark.asyncio
async def test_hedged_attempts_fast_primary_wins_without_hedging():
    called = []

    async def runner(base: str, model: str):
        called.append((base, model))
        return [f"ok:{model}"]

    outcome = await run_hedged_attempts(
        [("http://dell2", "DeepSeek"), ("http://jetson", "Qwen4")],
        runner,
        RuntimeError,
        hedge_delay_s=0.5,
    )
    assert outcome.winning_model == "DeepSeek"
    assert outcome.hedged is False
    assert called == [("http://dell2", "DeepSeek")]


@pytest.mark.asyncio
async def test_hedged_attempts_immediate_failover_on_retryable_error():
    async def runner(base: str, model: str):
        if model == "DeepSeek":
            raise RuntimeError("degenerate prompt-echo")
        return [f"ok:{model}"]

    outcome = await run_hedged_attempts(
        [("http://dell2", "DeepSeek"), ("http://jetson", "Qwen4")],
        runner,
        RuntimeError,
        hedge_delay_s=5.0,
    )
    assert outcome.winning_model == "Qwen4"
    assert outcome.hedged is True
    assert "prompt-echo" in outcome.failover_reason


@pytest.mark.asyncio
async def test_hedged_attempts_slow_primary_loses_to_backup():
    cancelled = False

    async def runner(base: str, model: str):
        nonlocal cancelled
        if model == "DeepSeek":
            try:
                await asyncio.sleep(2.0)
                return ["late"]
            except asyncio.CancelledError:
                cancelled = True
                raise
        await asyncio.sleep(0.02)
        return ["fast_qwen"]

    outcome = await run_hedged_attempts(
        [("http://dell2", "DeepSeek"), ("http://jetson", "Qwen4")],
        runner,
        RuntimeError,
        hedge_delay_s=0.05,
    )
    assert outcome.winning_model == "Qwen4"
    assert outcome.hedged is True
    assert cancelled is True


@pytest.mark.asyncio
async def test_ordered_attempts_promotes_distinct_model_for_hedging():
    gw = LLMGateway(
        las_url="http://las:5591",
        shim_path="/vllm-shim/qwen",
        fallback_endpoints=["http://dell2:8888", "http://jetson:8000"],
    )
    fake_models = {
        "http://las:5591/vllm-shim/qwen": ["DeepSeek-V4.1-Flash-1214"],
        "http://dell2:8888": ["DeepSeek-V4.1-Flash-1214"],
        "http://jetson:8000": ["Qwen4-35B-A3B-NVFP4"],
    }
    gw.discover_models = AsyncMock(side_effect=lambda b, client=None: fake_models.get(b, []))
    async with httpx.AsyncClient() as client:
        attempts = await gw._ordered_attempts(list(fake_models.keys()), None, client=client)
    assert attempts[0] == ("http://las:5591/vllm-shim/qwen", "DeepSeek-V4.1-Flash-1214")
    assert attempts[1] == ("http://jetson:8000", "Qwen4-35B-A3B-NVFP4")


def test_same_turn_widget_deduplication():
    ctx = HarnessTurnContext(session_id="s1", user_message="NVDA stock")
    ctx.committed_widgets.append(
        CommittedWidget(widget_id="stock-nvda", widget_type="stock_card", title="NVDA", config={"symbol": "NVDA"})
    )
    assert _resolve_same_turn_widget_id(ctx, "stock_card", {"symbol": "nvda"}, None) == "stock-nvda"
    assert _resolve_same_turn_widget_id(ctx, "stock_card", {"symbol": "AAPL"}, None) is None
    assert _resolve_same_turn_widget_id(ctx, "stock_card", {"symbol": "NVDA"}, "custom-id") == "custom-id"


@pytest.mark.asyncio
async def test_crypto_quote_mounts_up_to_two_cards_and_summarizes_three_plus():
    ctx = HarnessTurnContext(session_id="s-crypto", user_message="Price of Bitcoin and Ethereum")

    async def fake_resolve(raw: str):
        mapping = {"btc": "bitcoin", "bitcoin": "bitcoin", "eth": "ethereum", "ethereum": "ethereum", "sol": "solana"}
        return {"coin_id": mapping.get(raw.lower(), raw.lower())}

    async def fake_snap(coin_id: str, range_: str = "30d"):
        return {
            "is_error": False,
            "coin_id": coin_id,
            "name": coin_id.title(),
            "symbol": coin_id[:3].upper(),
            "price": 1000.0,
            "price_str": "$1,000",
            "change_pct": 2.5,
        }

    async def fake_commit(sid, wtype, cfg, widget_id=None, **kw):
        return widget_id or "crypto-x", 'data: {"type":"component"}\n\n', wtype, cfg

    with (
        patch("app.crypto.resolve_crypto", side_effect=fake_resolve),
        patch.object(app_main, "_crypto_snapshot", side_effect=fake_snap),
        patch("app.harness.tools.trading_tools.commit_widget_to_canvas", side_effect=fake_commit),
    ):
        res2 = await _crypto_quote(CryptoQuoteArgs(coins=["BTC", "ETH"]), ctx)
        assert res2["mounted_widget_ids"] == ["crypto-bitcoin", "crypto-ethereum"]
        assert len(ctx.committed_widgets) == 2

        ctx3 = HarnessTurnContext(session_id="s-crypto3", user_message="BTC ETH SOL")
        res3 = await _crypto_quote(CryptoQuoteArgs(coins=["BTC", "ETH", "SOL"]), ctx3)
        assert res3["mounted_widget_ids"] == []
        assert len(res3["quotes"]) == 3


@pytest.mark.asyncio
async def test_notes_search_and_list_include_vault_markdown(tmp_path, monkeypatch):
    md = tmp_path / "weekend-plans.md"
    md.write_text("---\ntitle: Weekend Plans\ntags: [personal]\n---\nGo camping by the lake.\n", encoding="utf-8")
    monkeypatch.setattr("app.routes.notes.OBSIDIAN_VAULT_DIR", str(tmp_path))

    ctx = HarnessTurnContext(session_id="s-notes", user_message="search notes")
    with (
        patch("app.domain.notes.service.notes_service.search_notes", return_value={"notes": []}),
        patch("app.database.list_all_notes", return_value=[]),
    ):
        found = await _notes_search(NotesSearchArgs(query="camping"), ctx)
        assert found["match_count"] == 1
        assert found["vault_matches"][0]["slug"] == "weekend-plans"

        miss = await _notes_search(NotesSearchArgs(query="trading"), ctx)
        assert miss["match_count"] == 0
        assert miss["total_notes_count"] == 1
        assert miss["available_notes"][0]["title"] == "Weekend Plans"

        listed = await _notes_list(EmptyToolArgs(), ctx)
        assert listed["total_notes_count"] == 1
        assert listed["vault_notes"][0]["slug"] == "weekend-plans"


def test_hydration_sanitizes_data_card_urls_and_normalizes_checklist():
    cfg = _sanitize_data_card_items({
        "title": "Portfolio",
        "items": [
            {"title": "Total Value", "url": "99948.73"},
            {"title": "Congress", "url": "#"},
            {"title": "Valid Link", "url": "https://example.com/a"},
        ],
    })
    assert "url" not in cfg["items"][0] and cfg["items"][0]["description"] == "99948.73"
    assert "url" not in cfg["items"][1] and "description" not in cfg["items"][1]
    assert cfg["items"][2]["url"] == "https://example.com/a"

    cl = _hydrate_checklist({"title": "Camp", "items": ["Tent", {"text": "Water", "checked": True}]})
    assert cl["items"][0] == {"text": "Tent", "done": False, "checked": False}
    assert cl["items"][1] == {"text": "Water", "done": True, "checked": True}


def test_tool_scope_includes_crypto_quote_and_notes_list():
    reg = register_all_tools()
    assert reg.get("crypto_quote") is not None
    assert reg.get("notes_list") is not None
    assert "crypto_quote" in select_tool_names_for_turn(HarnessTurnContext(session_id="s", user_message="What is Bitcoin price?"))
    assert "notes_list" in select_tool_names_for_turn(HarnessTurnContext(session_id="s", user_message="List my notes"))


@pytest.mark.asyncio
async def test_trading_hub_screener_caches_and_marks_fallback(monkeypatch):
    hub = TradingHub(base_url="http://127.0.0.1:9")
    hub._screener_cache.clear()
    calls = 0

    async def fake_get_json(path, params=None, timeout=10.0):
        nonlocal calls
        calls += 1
        if path == "/api/v1/screener/snapshot":
            return {"as_of": "2026-12-25", "total": 1, "rows": [{"ticker": "NVDA"}]}
        return {}

    monkeypatch.setattr(hub, "_get_json", fake_get_json)
    r1 = await hub.screen_market(sector="Technology")
    r2 = await hub.screen_market(sector="Technology")
    assert r1["rows"] == [{"ticker": "NVDA"}]
    assert r2["rows"] == [{"ticker": "NVDA"}]
    assert calls == 1

    hub._screener_cache.clear()
    monkeypatch.setattr(hub, "_get_json", AsyncMock(return_value=None))
    fb = await hub.screen_market(sector="Energy")
    assert fb["fallback_used"] is True
