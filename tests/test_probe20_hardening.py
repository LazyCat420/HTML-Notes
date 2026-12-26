"""Unit tests for the 20-question hardening fixes in html-notes."""
from __future__ import annotations

import asyncio
from unittest.mock import AsyncMock, patch

import httpx
import pytest

import app.main as app_main
from app.harness.hedging import run_hedged_attempts
from app.harness.hooks import CommittedWidget, HarnessTurnContext, ToolExecutionRecord, _needs_fallback_synthesis
from app.harness.hydration import _hydrate_checklist, _hydrate_crypto_card, _sanitize_data_card_items
from app.harness.json_repair import (
    clean_spoken_reply,
    is_degenerate_prompt_echo,
    looks_like_tool_markup,
    strip_dangling_tool_markup,
)
from app.harness.llm_gateway import LLMGateway, LLMGatewayError, LLMStreamEvent, _RetryableEndpointError, _split_safe_streaming_prefix
from app.harness.loop import _fast_finish_spoken
from app.harness.registry import EmptyToolArgs
from app.harness.tool_scope import select_tool_names_for_turn
from app.harness.tools import register_all_tools
from app.harness.tools.canvas_tools import resolve_or_reserve_widget_id
from app.harness.tools.notes_apps_tools import NotesSearchArgs, _notes_list, _notes_search
from app.harness.tools.trading_tools import CryptoQuoteArgs, _crypto_quote
from app.services.hub.trading_hub import TradingHub


def test_dsml_markup_detection_and_stripping():
    dsml = "</｜DSML｜ parameter>\n</｜DSML｜ invoke>\n</｜DSML｜ calls>"
    assert looks_like_tool_markup(dsml) is True
    assert strip_dangling_tool_markup(dsml) == ""
    assert strip_dangling_tool_markup("Here are the scores.<｜DSML｜function_calls>") == "Here are the scores."
    assert strip_dangling_tool_markup("Hello <｜DSM") == "Hello"
    assert strip_dangling_tool_markup("Hello </｜DS") == "Hello"
    safe, tail = _split_safe_streaming_prefix("Hello </｜DSML｜ parameter>")
    assert safe == "Hello "
    assert tail.startswith("</｜DSML｜")


def test_dsml_after_prose_preamble_and_partial_opener_rejected():
    assert strip_dangling_tool_markup("Let me check.<｜DSML｜function_calls>") == "Let me check."
    assert strip_dangling_tool_markup("Hello <｜DSM") == "Hello"
    gw = LLMGateway(las_url="http://las:5591", fallback_endpoints=[])
    state = {"emitted_any": False, "holding_markup": False, "saw_dsml": False, "held_parts": [], "pending_tail": "", "leading_ws": "", "emitted_text": ""}
    gw._consume_content_delta("Let me check.<｜DSML｜function_calls>", state, "DeepSeek", "http://dell2")
    assert state["saw_dsml"] is True
    assert state["holding_markup"] is True


def test_degenerate_prompt_echo_detection_preserves_valid_answers_and_clarifications():
    # Corrupted prompt-echoes & hallucinated unrelated questions -> True
    assert is_degenerate_prompt_echo("'s the weather in Seattle today and this week?", "What is the weather in Seattle today and this week?") is True
    assert is_degenerate_prompt_echo("me a full breakdown of NVDA stock right now.", "Give me a full breakdown of NVDA stock right now") is True
    assert is_degenerate_prompt_echo("-hosted apps and services do I have available?", "What self-hosted apps and services do I have available?") is True
    assert is_degenerate_prompt_echo("What's the weather in Tokyo?", "Show me my trading bot portfolio performance") is True
    assert is_degenerate_prompt_echo("favorites", "What playlists and favorites do I have in my music player library?") is True
    # Valid short answers & clarification questions -> False
    assert is_degenerate_prompt_echo("Paris.", "Is the capital of France Paris or Berlin?") is False
    assert is_degenerate_prompt_echo("What city are you in?", "Show me local weather") is False
    assert is_degenerate_prompt_echo("Seattle is 40°F and overcast today with rain expected this week.", "What is the weather in Seattle today and this week?") is False
    assert is_degenerate_prompt_echo("Yes, US markets are closed today for the holiday.", "Is the stock market open?") is False


def test_needs_fallback_synthesis_catches_final_pass_echo_and_dsml():
    ctx = HarnessTurnContext(session_id="s1", user_message="What is the weather in Seattle today?")
    ctx.tool_history.append(ToolExecutionRecord(tool="get_weather", args={}, result={"temp": 40}))
    assert _needs_fallback_synthesis("'s the weather in Seattle today?", ctx) is True
    assert _needs_fallback_synthesis("</｜DSML｜ calls>", ctx) is True
    assert _needs_fallback_synthesis("Seattle is 40°F and overcast today.", ctx) is False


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
async def test_buffered_stream_disconnect_converts_to_retryable_error():
    gw = LLMGateway(las_url="http://las:5591", fallback_endpoints=[])

    async def broken_stream(client, base, model, payload):
        yield LLMStreamEvent(kind="text_delta", text="Partial ", model=model, endpoint=base)
        raise LLMGatewayError("mid-stream disconnect")

    gw._stream_single_base = broken_stream
    async with httpx.AsyncClient() as client:
        with pytest.raises(_RetryableEndpointError):
            await gw._collect_validated_attempt(client, "http://dell2", "DeepSeek", {"tools": [{"type": "function"}]}, "hi")


@pytest.mark.asyncio
async def test_ordered_attempts_single_discovery_pass_and_distinct_model_promotion():
    gw = LLMGateway(
        las_url="http://las:5591",
        shim_path="/vllm-shim/qwen",
        fallback_endpoints=["http://dead:8000", "http://dell2:8888", "http://jetson:8000"],
    )
    fake_models = {
        "http://las:5591/vllm-shim/qwen": ["DeepSeek-V4.1-Flash-1214"],
        "http://dead:8000": [],
        "http://dell2:8888": ["DeepSeek-V4.1-Flash-1214"],
        "http://jetson:8000": ["Qwen4-35B-A3B-NVFP4"],
    }
    mock_disc = AsyncMock(side_effect=lambda b, client=None: fake_models.get(b, []))
    gw.discover_models = mock_disc
    async with httpx.AsyncClient() as client:
        attempts = await gw._ordered_attempts(list(fake_models.keys()), None, client=client)
    assert mock_disc.await_count == 4
    assert attempts[0] == ("http://las:5591/vllm-shim/qwen", "DeepSeek-V4.1-Flash-1214")
    assert attempts[1] == ("http://jetson:8000", "Qwen4-35B-A3B-NVFP4")


def test_same_turn_widget_reservation_and_fast_finish_on_replacement():
    ctx = HarnessTurnContext(session_id="s1", user_message="NVDA stock")
    # Parallel batch reservation before hydration completes
    id1 = resolve_or_reserve_widget_id(ctx, "stock_card", {"symbol": "NVDA"})
    id2 = resolve_or_reserve_widget_id(ctx, "stock_card", {"symbol": "nvda"})
    assert id1 == "stock-nvda"
    assert id2 == id1

    # Record auto-mounted widget then replace in place with spoken_summary + turn_complete
    ctx.record_committed_widget(
        CommittedWidget(widget_id="stock-nvda", widget_type="stock_card", title="NVDA", config={"symbol": "NVDA"})
    )
    prev_len = len(ctx.committed_widgets)
    ctx.record_committed_widget(
        CommittedWidget(
            widget_id="stock-nvda",
            widget_type="stock_card",
            title="NVDA",
            config={"symbol": "NVDA"},
            spoken_summary="NVDA is trading at $141.83 today.",
            turn_complete=True,
        )
    )
    assert len(ctx.committed_widgets) == prev_len
    ctx.tool_history.append(
        ToolExecutionRecord(
            tool="canvas_upsert_widget",
            args={"widget_type": "stock_card"},
            result={"success": True, "widget_id": "stock-nvda"},
        )
    )
    assert _fast_finish_spoken(ctx, [{"function": {"name": "canvas_upsert_widget"}}], prev_len) == "NVDA is trading at $141.83 today."


@pytest.mark.asyncio
async def test_crypto_quote_dedupes_aliases_mounts_up_to_two_and_reports_errors():
    ctx = HarnessTurnContext(session_id="s-crypto", user_message="Price of Bitcoin and Ethereum")

    async def fake_build_crypto(raw: str, range_: str = "30d"):
        mapping = {
            "btc": ("bitcoin", "Bitcoin", "BTC", "coingecko_live"),
            "bitcoin": ("bitcoin", "Bitcoin", "BTC", "coingecko_live"),
            "eth": ("ethereum", "Ethereum", "ETH", "coingecko_live"),
            "ethereum": ("ethereum", "Ethereum", "ETH", "coingecko_live"),
            "sol": ("solana", "Solana", "SOL", "coingecko_live"),
            "micro": ("dexs:sol:abc", "Micro", "MIC", "dexscreener"),
        }
        entry = mapping.get(raw.lower())
        if not entry:
            return None
        cid, name, sym, src = entry
        return {
            "is_error": False,
            "coin_id": cid,
            "source": src,
            "name": name,
            "symbol": sym,
            "price": 1000.0,
            "price_str": "$1,000",
            "change_pct": 2.5,
        }

    async def fake_commit(sid, wtype, cfg, widget_id=None, **kw):
        return widget_id or "crypto-x", 'data: {"type":"component"}\n\n', wtype, cfg

    with (
        patch.object(app_main, "build_crypto_card_config", side_effect=fake_build_crypto),
        patch("app.harness.tools.trading_tools.commit_widget_to_canvas", side_effect=fake_commit),
    ):
        # Aliases "bitcoin" + "BTC" + "ETH" deduplicate to 2 assets -> mounts 2 cards cleanly
        res2 = await _crypto_quote(CryptoQuoteArgs(coins=["bitcoin", "BTC", "ETH"]), ctx)
        assert res2["mounted_widget_ids"] == ["crypto-bitcoin", "crypto-ethereum"]
        assert len(ctx.committed_widgets) == 2
        # Subsequent symbol-only canvas lookup resolves to existing bitcoin card
        assert resolve_or_reserve_widget_id(ctx, "crypto_card", {"symbol": "BTC"}) == "crypto-bitcoin"

        # 3 distinct coins -> no individual card spam
        ctx3 = HarnessTurnContext(session_id="s-crypto3", user_message="BTC ETH SOL")
        res3 = await _crypto_quote(CryptoQuoteArgs(coins=["BTC", "ETH", "SOL"]), ctx3)
        assert res3["mounted_widget_ids"] == []
        assert len(res3["quotes"]) == 3

        # DexScreener source preserved
        ctx_dex = HarnessTurnContext(session_id="s-dex", user_message="micro")
        res_dex = await _crypto_quote(CryptoQuoteArgs(coins=["micro"]), ctx_dex)
        assert res_dex["source"] == "dexscreener"

        # All failed -> top-level is_error=True
        ctx_err = HarnessTurnContext(session_id="s-err", user_message="unknown")
        res_err = await _crypto_quote(CryptoQuoteArgs(coins=["doesnotexist"]), ctx_err)
        assert res_err["is_error"] is True


@pytest.mark.asyncio
async def test_hydrate_crypto_card_snapshot_wins_over_null_placeholders():
    fake_snap = {"is_error": False, "coin_id": "bitcoin", "symbol": "BTC", "price": 50000.0, "values": [49000, 50000]}
    with patch.object(app_main, "build_crypto_card_config", new=AsyncMock(return_value=fake_snap)):
        hydrated = await _hydrate_crypto_card({"coin_id": "bitcoin", "price": None, "values": []}, app_main)
    assert hydrated["price"] == 50000.0
    assert hydrated["values"] == [49000, 50000]


@pytest.mark.asyncio
async def test_notes_search_and_list_use_real_sqlite_contract_and_vault(tmp_path, monkeypatch):
    md = tmp_path / "weekend-plans.md"
    md.write_text("---\ntitle: Weekend Plans\ntags: [personal]\n---\nGo camping by the lake.\n", encoding="utf-8")
    monkeypatch.setattr("app.routes.notes.OBSIDIAN_VAULT_DIR", str(tmp_path))

    sqlite_note = {"id": "note_1", "title": "Trading Plan", "tags": ["finance"]}
    ctx = HarnessTurnContext(session_id="s-notes", user_message="search notes")
    with (
        patch("app.database.search_notes", side_effect=lambda q: [sqlite_note] if "trading" in q.lower() else []),
        patch("app.database.list_all_notes", return_value=[sqlite_note]),
    ):
        # SQLite-only match via real NotesDomainService.search_notes (returns {"results": ...})
        j_hit = await _notes_search(NotesSearchArgs(query="trading"), ctx)
        assert j_hit["match_count"] == 1
        assert j_hit["journal_matches"][0]["title"] == "Trading Plan"

        # Vault-only match
        v_hit = await _notes_search(NotesSearchArgs(query="camping"), ctx)
        assert v_hit["match_count"] == 1
        assert v_hit["vault_matches"][0]["slug"] == "weekend-plans"

        # Zero match returns both available stores
        miss = await _notes_search(NotesSearchArgs(query="nonexistent"), ctx)
        assert miss["match_count"] == 0
        assert miss["total_notes_count"] == 2
        assert miss["available_notes_truncated"] is False

        listed = await _notes_list(EmptyToolArgs(), ctx)
        assert listed["total_notes_count"] == 2
        assert listed["truncated"] is False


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


def test_tool_scope_includes_crypto_aliases_and_notes_list():
    reg = register_all_tools()
    assert reg.get("crypto_quote") is not None
    assert reg.get("notes_list") is not None
    assert "crypto_quote" in select_tool_names_for_turn(HarnessTurnContext(session_id="s", user_message="What is the price of DOGE?"))
    assert "crypto_quote" in select_tool_names_for_turn(HarnessTurnContext(session_id="s", user_message="Compare cryptocurrency prices"))
    assert "notes_list" in select_tool_names_for_turn(HarnessTurnContext(session_id="s", user_message="List my notes"))


@pytest.mark.asyncio
async def test_trading_hub_screener_exact_cache_key_and_invalidation(monkeypatch):
    hub = TradingHub(base_url="http://127.0.0.1:9")
    calls = 0

    async def fake_get_json(path, params=None, timeout=10.0):
        nonlocal calls
        calls += 1
        if path == "/api/v1/screener/snapshot":
            return {"as_of": "2026-12-25", "total": 1, "rows": [{"ticker": f"CALL{calls}"}]}
        return {}

    monkeypatch.setattr(hub, "_get_json", fake_get_json)
    r1 = await hub.screen_market(sector="Technology", min_market_cap_b=0.0)
    r2 = await hub.screen_market(sector="Technology", min_market_cap_b=0.0)
    r3 = await hub.screen_market(sector="Technology", min_market_cap_b=0.004)
    assert r1["rows"] == r2["rows"]
    assert r3["rows"] != r1["rows"]
    assert calls == 2

    hub.invalidate_cache()
    r4 = await hub.screen_market(sector="Technology", min_market_cap_b=0.0)
    assert r4["rows"] != r1["rows"]
    assert calls == 3

    hub.invalidate_cache()
    monkeypatch.setattr(hub, "_get_json", AsyncMock(return_value=None))
    fb = await hub.screen_market(sector="Energy")
    assert fb["fallback_used"] is True


@pytest.mark.asyncio
async def test_round2_hardening_regressions():
    from app.harness.hooks import _synthesize_fallback_reply

    # R2-codex-3 & R2-codex-4: exact 2-word echo rejected; short missing-info clarifications preserved
    assert is_degenerate_prompt_echo("Bitcoin price", "Bitcoin price") is True
    assert is_degenerate_prompt_echo("What time?", "Remind me to call Mom") is False
    assert is_degenerate_prompt_echo("Which date?", "Schedule my dentist appointment") is False

    # R1-F22: fallback synthesis rejects echoed LLM reply and falls back to clean widget summary
    ctx = HarnessTurnContext(session_id="s-fb", user_message="What is the weather in Seattle today?")
    ctx.record_committed_widget(
        CommittedWidget(
            widget_id="weather-seattle",
            widget_type="weather",
            title="Seattle",
            config={"overview": "Seattle is 40°F and overcast."},
            spoken_summary="'s the weather in Seattle today?",
        )
    )
    fake_gw = AsyncMock()
    fake_gw.complete_text = AsyncMock(return_value="'s the weather in Seattle today?")
    reply = await _synthesize_fallback_reply(ctx, llm_gateway=fake_gw)
    assert reply == "Seattle is 40°F and overcast."

    # R2-codex-1: explicit model preserved on non-strict pass even when discovery returns empty
    gw = LLMGateway(las_url="http://las:5591", fallback_endpoints=[])
    gw.discover_models = AsyncMock(return_value=[])
    async with httpx.AsyncClient() as client:
        attempts = await gw._ordered_attempts(["http://las:5591/vllm-shim/qwen"], "Qwen4-35B-A3B-NVFP4", client=client)
    assert attempts == [("http://las:5591/vllm-shim/qwen", "Qwen4-35B-A3B-NVFP4")]

    # R2-codex-6 & R2-codex-7: distinct tokens sharing ticker do not collide; Base58 Solana ref preserves case
    ctx_tok = HarnessTurnContext(session_id="s-tok", user_message="Compare two tokens")
    id_a = resolve_or_reserve_widget_id(ctx_tok, "crypto_card", {"coin_id": "dexs:solana:AbC123XyZ", "symbol": "PEPE"})
    id_b = resolve_or_reserve_widget_id(ctx_tok, "crypto_card", {"coin_id": "dexs:ethereum:0x999", "symbol": "PEPE"})
    assert id_a != id_b

    async def fake_sol_snap(raw: str, range_: str = "30d"):
        return {
            "is_error": False,
            "coin_id": "dexs:solana:So11111111111111111111111111111111111111112",
            "source": "dexscreener",
            "name": "Wrapped SOL",
            "symbol": "SOL",
            "price": 150.0,
            "price_str": "$150",
            "change_pct": 1.2,
        }

    async def fake_commit(sid, wtype, cfg, widget_id=None, **kw):
        return widget_id or "crypto-x", 'data: {"type":"component"}\n\n', wtype, cfg

    with (
        patch.object(app_main, "build_crypto_card_config", side_effect=fake_sol_snap),
        patch("app.harness.tools.trading_tools.commit_widget_to_canvas", side_effect=fake_commit),
    ):
        sol_res = await _crypto_quote(CryptoQuoteArgs(coins=["So11111111111111111111111111111111111111112"]), ctx_tok)
    assert sol_res["quotes"][0]["coin_id"] == "dexs:solana:So11111111111111111111111111111111111111112"

    # R2-codex-9: shared CRYPTO_WORD_RE covers Monero, BONK, Uniswap, DAI, Polygon in fresh chat
    for prompt in ("What is the price of Monero?", "Check BONK price", "Uniswap DAI Polygon"):
        assert "crypto_quote" in select_tool_names_for_turn(HarnessTurnContext(session_id="s", user_message=prompt))


@pytest.mark.asyncio
async def test_round3_hardening_regressions():
    from app.harness.hooks import _widget_fallback_summary
    from app.harness.tools.canvas_tools import CanvasUpsertWidgetArgs, _canvas_upsert_widget, canonical_crypto_ref

    # R3-F1: widget answer/overview echoed text is rejected in _widget_fallback_summary
    ctx = HarnessTurnContext(session_id="s-r3", user_message="Show me my trading bot portfolio performance")
    w = CommittedWidget(
        widget_id="dc-1",
        widget_type="data_card",
        title="Portfolio",
        config={"overview": "Show me my trading bot portfolio performance"},
    )
    assert _widget_fallback_summary(w, ctx=ctx) == "Updated your canvas with Portfolio."

    # R3-F2 & R3-F3: unrelated factual question rejected; short clarifications preserved; </|DS stripped
    assert is_degenerate_prompt_echo("What is the capital of France?", "Show me my trading bot portfolio performance") is True
    assert is_degenerate_prompt_echo("What time?", "Remind me to call Mom") is False
    assert strip_dangling_tool_markup("Done </|DS") == "Done"

    # R3-F4: _canvas_upsert_widget hydrates exactly once (passes already_hydrated=True to commit)
    hydrate_calls = 0

    async def fake_hydrate(wtype, cfg, query_hint=""):
        nonlocal hydrate_calls
        hydrate_calls += 1
        return wtype, {**cfg, "coin_id": "bitcoin", "price": 50000.0}

    seen_already_hydrated = []

    async def fake_commit(sid, wtype, cfg, widget_id=None, req_seq=0, user_message="", already_hydrated=False):
        seen_already_hydrated.append(already_hydrated)
        return widget_id or "crypto-bitcoin", 'data: {"type":"component"}\n\n', wtype, cfg

    with (
        patch("app.harness.hydration.hydrate_widget_config", side_effect=fake_hydrate),
        patch("app.harness.tools.canvas_tools.commit_widget_to_canvas", side_effect=fake_commit),
    ):
        await _canvas_upsert_widget(CanvasUpsertWidgetArgs(widget_type="crypto_card", config={"symbol": "BTC"}), ctx)
    assert hydrate_calls == 1
    assert seen_already_hydrated == [True]
    assert canonical_crypto_ref({"coin_id": "dexs:solana:AbC123"}) == "dexs:solana:AbC123"


def test_closing_check_regressions():
    from app.harness.hooks import _widget_fallback_summary

    # R4-F1: missing-parameter clarifications preserved while unrelated trivia rejected
    assert is_degenerate_prompt_echo("What is the ticker symbol?", "Show me a stock chart") is False
    assert is_degenerate_prompt_echo("What is the due date?", "Remind me to pay rent") is False
    assert is_degenerate_prompt_echo("What is the capital of France?", "Show me my trading bot portfolio performance") is True

    # R4-F2: dangling partial DSML opening/closing tags stripped from widget fallback candidates
    ctx = HarnessTurnContext(session_id="s-r4", user_message="Show me the weather in Seattle")
    w_close = CommittedWidget(widget_id="w1", widget_type="weather", title="Seattle", config={"overview": "Seattle is rainy today. </|DS"})
    assert _widget_fallback_summary(w_close, ctx=ctx) == "Seattle is rainy today."
    w_open = CommittedWidget(widget_id="w2", widget_type="weather", title="Seattle", config={"overview": "Seattle is rainy today. <｜DSM"})
    assert _widget_fallback_summary(w_open, ctx=ctx) == "Seattle is rainy today."



