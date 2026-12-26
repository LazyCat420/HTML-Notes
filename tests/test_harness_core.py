"""Tests for html-notes's in-repo Agentic Harness, LLM gateway, hooks, and guardrails."""
from __future__ import annotations

import json
import pytest
import respx
import httpx

from app.harness.hooks import (
    HarnessTurnContext,
    HookPipeline,
    explicitly_asks_for_images,
    is_informational_question,
)
from app.harness.llm_gateway import LLMGateway, LLMStreamEvent, is_chat_capable_model, reset_caches
from app.harness.loop import AgentHarness
from app.harness.registry import tool_registry
from app.harness.safety import audit_note_html, filter_and_rank_news_items, is_pr_spam_item, validate_widget_html_safety
from app.harness.tools import register_all_tools
from app.harness.ui_controls import try_handle_ui_control


class _FakeGateway:
    """Deterministic local LLM gateway stub emitting scripted tool calls & text turns."""

    def __init__(self, turns):
        self.turns = list(turns)
        self.calls = []

    async def stream_chat(self, messages, **kwargs):
        self.calls.append({"messages": list(messages), "tools": kwargs.get("tools")})
        events = self.turns.pop(0) if self.turns else [LLMStreamEvent(kind="finish", finish_reason="stop")]
        for ev in events:
            yield ev

    async def complete_text(self, messages, **kwargs):
        return "Synthesized grounded fallback answer based on verified tool results."


# ── 1. LLM Gateway Tests ─────────────────────────────────────────────────────

def test_is_chat_capable_model_filters_embeddings():
    assert is_chat_capable_model("DeepSeek-V4.1-Flash-1017")
    assert is_chat_capable_model("nemotron35")
    assert not is_chat_capable_model("embeddinggemma-300m")
    assert not is_chat_capable_model("bge-reranker-v2")
    assert not is_chat_capable_model("")
    assert not is_chat_capable_model(None)


@pytest.mark.asyncio
@respx.mock
async def test_llm_gateway_uses_las_shim_and_dynamic_models():
    reset_caches()
    respx.get("http://las.test:5591/vllm-shim/qwen/v1/models").mock(
        return_value=httpx.Response(200, json={"data": [{"id": "embeddinggemma"}, {"id": "Local-Chat-Model"}]})
    )
    sse_body = (
        'data: {"choices":[{"delta":{"content":"Hello "}}]}\n\n'
        'data: {"choices":[{"delta":{"content":"world!"},"finish_reason":"stop"}]}\n\n'
        'data: [DONE]\n\n'
    )
    chat_route = respx.post("http://las.test:5591/vllm-shim/qwen/v1/chat/completions").mock(
        return_value=httpx.Response(200, text=sse_body, headers={"content-type": "text/event-stream"})
    )

    gw = LLMGateway(las_url="http://las.test:5591", fallback_endpoints=["http://fallback.test:8000"])
    events = [ev async for ev in gw.stream_chat([{"role": "user", "content": "hi"}])]
    text = "".join(ev.text for ev in events if ev.kind == "text_delta")
    assert text == "Hello world!"
    assert chat_route.called
    sent = json.loads(chat_route.calls[0].request.content)
    assert sent["model"] == "Local-Chat-Model"
    assert sent["chat_template_kwargs"] == {"enable_thinking": False, "thinking": False}


@pytest.mark.asyncio
@respx.mock
async def test_llm_gateway_fails_over_to_direct_vllm_when_las_down():
    reset_caches()
    respx.get("http://las.test:5591/vllm-shim/qwen/v1/models").mock(side_effect=httpx.ConnectError("LAS down"))
    respx.get("http://fallback.test:8000/v1/models").mock(
        return_value=httpx.Response(200, json={"data": [{"id": "Direct-Fallback-LLM"}]})
    )
    sse_body = (
        'data: {"choices":[{"delta":{"content":"Fallback OK"},"finish_reason":"stop"}]}\n\n'
        'data: [DONE]\n\n'
    )
    respx.post("http://fallback.test:8000/v1/chat/completions").mock(
        return_value=httpx.Response(200, text=sse_body)
    )

    gw = LLMGateway(las_url="http://las.test:5591", fallback_endpoints=["http://fallback.test:8000"])
    text = await gw.complete_text([{"role": "user", "content": "ping"}])
    assert text == "Fallback OK"


# ── 2. Canonical Tool Registry & Safety Policy Tests ─────────────────────────

def test_canonical_registry_contains_core_and_hub_tools():
    reg = register_all_tools()
    names = set(reg.names())
    expected = {
        "canvas_upsert_widget", "canvas_remove_widget", "canvas_modify_dom", "canvas_read",
        "notes_create", "apps_execute_action", "web_search", "get_news",
        "market_briefing", "stock_analysis", "market_screener", "trading_portfolio", "smart_money_and_macro",
        "wallgarden_library", "wallgarden_discover", "youtube_search", "wallgarden_sync",
        "music_browse", "music_search", "music_play",
    }
    assert expected.issubset(names)
    schemas = reg.openai_tools()
    assert len(schemas) == len(names)
    assert all(s["type"] == "function" and "parameters" in s["function"] for s in schemas)


def test_unified_html_safety_has_zero_contradiction():
    # Valid semantic note passes cleanly
    ok = audit_note_html("<article><h2>Notes</h2><p>Body with <a href='#note_abc'>link</a></p></article>")
    assert ok["is_valid"] is True

    # <button> and onclick are BOTH consistently forbidden (no html_auditor contradiction)
    bad_btn = audit_note_html("<button onclick='alert(1)'>Click</button>")
    assert bad_btn["is_valid"] is False

    # Widget DOM safety rejects <script>, inline on*=, and javascript: URIs
    safe_ok, errs = validate_widget_html_safety("<div class='p-2'><span>Safe</span></div>")
    assert safe_ok and not errs
    for bad in ("<script>alert(1)</script>", "<div onclick='x()'>hi</div>", "<a href='javascript:void(0)'>x</a>"):
        ok_flag, reasons = validate_widget_html_safety(bad)
        assert not ok_flag and reasons


def test_consolidated_pr_spam_filter_never_reinstates_all_spam():
    spam_only = [
        {"title": "5 Best Stocks to Buy Right Now", "publisher": "Motley Fool", "url": "https://fool.com/a"},
        {"title": "Company Announces Partnership", "publisher": "GlobeNewswire", "url": "https://globenewswire.com/b"},
    ]
    assert all(is_pr_spam_item(x) for x in spam_only)
    assert filter_and_rank_news_items(spam_only) == []

    mixed = spam_only + [
        {"title": "Federal Reserve Holds Rates Steady", "publisher": "Reuters", "url": "https://reuters.com/fed"},
    ]
    kept = filter_and_rank_news_items(mixed)
    assert len(kept) == 1
    assert kept[0]["publisher"] == "Reuters"


# ── 3. Console Log Regression Tests (Routing + Guardrails) ───────────────────

@pytest.mark.asyncio
@pytest.mark.parametrize("prompt", [
    "top movies of 2026",
    "list of jackie chan movies please.",
    "tell me more about Mortal Kombat 2",
    "stock news for the day please",
    "what happened in the white house today? did trump announce anything?",
    "play my favorites",
    "find me something good to watch",
])
async def test_content_prompts_are_never_hijacked_by_ui_controls(prompt):
    import app.main as main

    req = main.MessageRequest(session_id="sess-route-test", message=prompt)
    resp = await try_handle_ui_control(req, req_seq=1)
    assert resp is None, f"Prompt {prompt!r} must reach the in-repo agent harness, not a fast-path!"


@pytest.mark.asyncio
async def test_mortal_kombat_image_only_blocked_and_reply_guaranteed():
    reg = register_all_tools()
    hooks = HookPipeline(reg)
    ctx = HarnessTurnContext(session_id="sess-mk2", user_message="tell me more about Mortal Kombat 2")

    assert is_informational_question(ctx.user_message)
    assert not explicitly_asks_for_images(ctx.user_message)

    # Attempting image-only widget before gathering facts must be blocked by pre_tool
    _spec, _args, rejection = await hooks.pre_tool(
        ctx,
        "canvas_upsert_widget",
        {"widget_type": "image", "config": {"title": "Mortal Kombat 2", "images": [{"url": "https://ex.com/a.jpg"}]}},
    )
    assert rejection is not None and rejection.get("is_error") is True
    assert "informational question" in rejection["error"].lower()


@pytest.mark.asyncio
async def test_harness_loop_never_ends_with_empty_chat_reply(monkeypatch):
    reg = register_all_tools()

    # Model places a checklist widget then emits empty text -> post_turn MUST synthesize a real chat reply!
    gw = _FakeGateway([
        [
            LLMStreamEvent(
                kind="tool_call",
                tool_calls=[{
                    "id": "call_1",
                    "type": "function",
                    "function": {
                        "name": "canvas_upsert_widget",
                        "arguments": json.dumps({
                            "widget_type": "checklist",
                            "config": {"title": "Jackie Chan Movies", "items": ["Police Story", "Drunken Master", "Rush Hour"]},
                        }),
                    },
                }],
            ),
            LLMStreamEvent(kind="finish", finish_reason="tool_calls"),
        ],
        [
            # Model returns blank text on turn 2 — harness MUST synthesize a grounded response
            LLMStreamEvent(kind="finish", finish_reason="stop"),
        ],
    ])

    harness = AgentHarness(registry=reg, gateway=gw)
    ctx = HarnessTurnContext(session_id="sess-empty-guard", user_message="list of jackie chan movies please.")
    frames = []
    async for raw in harness.run_turn(ctx):
        if raw.startswith("data: "):
            frames.append(json.loads(raw[6:]))

    types = [f.get("type") for f in frames]
    assert "component" in types, "Checklist widget should commit immediately"
    assert "chunk" in types, "Harness must guarantee non-empty chat text even if model returns empty"
    assert types[-1] == "done"
    chunks = "".join(f.get("content", "") for f in frames if f.get("type") == "chunk")
    assert len(chunks.strip()) > 20


@pytest.mark.asyncio
async def test_destructive_container_action_is_parked_not_executed(monkeypatch):
    reg = register_all_tools()
    called_http = {"flag": False}

    async def _fail_if_called(*a, **kw):
        called_http["flag"] = True
        raise AssertionError("Destructive action must NEVER execute without user confirmation!")

    import app.services.app_actions as aa
    monkeypatch.setattr(aa, "execute_app_action", _fail_if_called)

    gw = _FakeGateway([
        [
            LLMStreamEvent(
                kind="tool_call",
                tool_calls=[{
                    "id": "call_dest",
                    "type": "function",
                    "function": {
                        "name": "apps_execute_action",
                        "arguments": json.dumps({"app_id": "trading-client", "action": "start_cycle", "params": {"trade": True}}),
                    },
                }],
            ),
            LLMStreamEvent(kind="finish", finish_reason="tool_calls"),
        ],
        [
            LLMStreamEvent(kind="text_delta", text="Please click Run on the confirmation card to start the trading cycle."),
            LLMStreamEvent(kind="finish", finish_reason="stop"),
        ],
    ])

    harness = AgentHarness(registry=reg, gateway=gw)
    ctx = HarnessTurnContext(session_id="sess-confirm", user_message="start a live trading cycle")
    frames = [json.loads(raw[6:]) async for raw in harness.run_turn(ctx) if raw.startswith("data: ")]

    assert called_http["flag"] is False
    assert any(w.widget_type == "action_confirm" for w in ctx.committed_widgets)
    assert any(f.get("type") == "component" for f in frames)


@pytest.mark.asyncio
async def test_duplicate_tool_calls_blocked_by_repeat_guard():
    reg = register_all_tools()
    hooks = HookPipeline(reg)
    ctx = HarnessTurnContext(session_id="sess-rep", user_message="test")

    for i in range(2):
        spec, validated, rej = await hooks.pre_tool(ctx, "canvas_read", {})
        assert rej is None and spec is not None and validated is not None
    # 3rd identical call must be rejected
    _spec, _val, rej3 = await hooks.pre_tool(ctx, "canvas_read", {})
    assert rej3 is not None and rej3.get("is_error") is True
    assert "duplicate" in rej3["error"].lower()


@pytest.mark.asyncio
async def test_gateway_honors_explicit_picked_model():
    import respx
    from app.harness import llm_gateway as gw

    gw._MODEL_CACHE.clear()
    gw._ENDPOINT_LAST_FAILURE.clear()
    gateway = gw.LLMGateway(
        las_url="http://10.0.0.16:5591",
        shim_path="/vllm-shim/qwen",
        fallback_endpoints=[],
    )
    chunk = json.dumps({"choices": [{"delta": {"content": "hi"}, "finish_reason": None}]})
    stop = json.dumps({"choices": [{"delta": {}, "finish_reason": "stop"}]})

    with respx.mock(assert_all_mocked=False) as mock:
        mock.get("http://10.0.0.16:5591/vllm-shim/qwen/v1/models").respond(
            200, json={"data": [{"id": "first-model"}, {"id": "picked-model"}]}
        )
        chat_route = mock.post("http://10.0.0.16:5591/vllm-shim/qwen/v1/chat/completions").respond(
            200,
            headers={"content-type": "text/event-stream"},
            text=f"data: {chunk}\n\ndata: {stop}\n\ndata: [DONE]\n\n",
        )
        events = [ev async for ev in gateway.stream_chat([{"role": "user", "content": "hi"}], model="picked-model")]

    assert any(ev.kind == "text_delta" and ev.text == "hi" for ev in events)
    sent = json.loads(chat_route.calls[0].request.content.decode("utf-8"))
    assert sent["model"] == "picked-model", sent


@pytest.mark.asyncio
async def test_gateway_does_not_failover_after_partial_stream(monkeypatch):
    import httpx
    from app.harness import llm_gateway as gw

    gw._MODEL_CACHE.clear()
    gw._ENDPOINT_LAST_FAILURE.clear()
    gateway = gw.LLMGateway(
        las_url="http://10.0.0.16:5591",
        shim_path="/vllm-shim/qwen",
        fallback_endpoints=["http://10.0.0.141:8000"],
    )
    seen_urls: list[str] = []

    class _PartialStream:
        status_code = 200
        async def __aenter__(self): return self
        async def __aexit__(self, *a): return False
        async def aiter_lines(self):
            yield 'data: {"choices": [{"delta": {"content": "Half reply "}, "finish_reason": null}]}'
            raise httpx.ReadTimeout("stream interrupted")

    class _Client:
        def __init__(self, *a, **kw): pass
        async def __aenter__(self): return self
        async def __aexit__(self, *a): return False
        async def get(self, url, **kw):
            return type("_R", (), {"status_code": 200, "json": lambda self: {"data": [{"id": "local-m"}]}})()
        def stream(self, method, url, **kw):
            seen_urls.append(url)
            return _PartialStream()

    monkeypatch.setattr(gw.httpx, "AsyncClient", _Client)
    chunks: list[str] = []
    with pytest.raises(gw.LLMGatewayError):
        async for ev in gateway.stream_chat([{"role": "user", "content": "hi"}]):
            if ev.kind == "text_delta":
                chunks.append(ev.text)
    assert chunks == ["Half reply "]
    assert len(seen_urls) == 1, f"must not fail over after partial output: {seen_urls}"


def test_safety_parser_allows_prose_with_equals_and_rejects_inline_handlers():
    from app.harness.safety import validate_widget_html_safety

    ok, errs = validate_widget_html_safety("<p>Here only = 3 and one=1 are ordinary prose.</p>")
    assert ok is True and errs == []
    ok2, errs2 = validate_widget_html_safety('<div onclick="evil()">bad</div>')
    assert ok2 is False and any("onclick" in e for e in errs2)


@pytest.mark.asyncio
async def test_loop_persists_canvas_mutation_on_mid_turn_gateway_error():
    from app import database
    from app.harness.hooks import HarnessTurnContext
    from app.harness.llm_gateway import LLMGatewayError, LLMStreamEvent
    from app.harness.loop import AgentHarness
    from app.harness.tools import register_all_tools

    sid = "sess-mid-turn-err"
    database.create_chat_session(sid, "Mid Turn Error")
    reg = register_all_tools()

    class _MidFailGateway:
        def __init__(self):
            self.calls = 0
        async def stream_chat(self, messages, **kwargs):
            self.calls += 1
            if self.calls == 1:
                yield LLMStreamEvent(
                    kind="tool_call",
                    tool_calls=[{
                        "id": "call_mid_1",
                        "type": "function",
                        "function": {
                            "name": "canvas_upsert_widget",
                            "arguments": json.dumps({"widget_type": "checklist", "config": {"title": "Saved Before Fail", "items": ["Milk"]}}),
                        },
                    }],
                    finish_reason="tool_calls",
                )
                yield LLMStreamEvent(kind="finish", finish_reason="tool_calls")
            else:
                raise LLMGatewayError("box restarted mid-turn")

    harness = AgentHarness(registry=reg, gateway=_MidFailGateway())
    ctx = HarnessTurnContext(session_id=sid, user_message="make a quick milk checklist")
    frames = [f async for f in harness.run_turn(ctx)]
    assert any('"code": "LLM_UNAVAILABLE"' in f for f in frames)
    history = database.get_session_messages(sid)
    assert any(m["role"] == "assistant" and "Saved Before Fail" in m["content"] for m in history)


@pytest.mark.asyncio
async def test_loop_does_not_duplicate_title_echo_before_fallback_reply():
    from app import database
    from app.harness.hooks import HarnessTurnContext
    from app.harness.llm_gateway import LLMStreamEvent
    from app.harness.loop import AgentHarness
    from app.harness.tools import register_all_tools

    sid = "sess-no-echo-dup"
    database.create_chat_session(sid, "Echo Dedup")
    reg = register_all_tools()

    class _EchoGateway:
        def __init__(self):
            self.calls = 0
        async def stream_chat(self, messages, **kwargs):
            self.calls += 1
            if self.calls == 1:
                yield LLMStreamEvent(
                    kind="tool_call",
                    tool_calls=[{
                        "id": "call_echo_1",
                        "type": "function",
                        "function": {
                            "name": "canvas_upsert_widget",
                            "arguments": json.dumps({"widget_type": "data_card", "config": {"title": "Mortal Kombat 2", "answer": "Sequel details."}}),
                        },
                    }],
                    finish_reason="tool_calls",
                )
                yield LLMStreamEvent(kind="finish", finish_reason="tool_calls")
            else:
                yield LLMStreamEvent(kind="text_delta", text="Mortal Kombat 2.")
                yield LLMStreamEvent(kind="finish", finish_reason="stop")
        async def complete_text(self, messages, **kwargs):
            return "Mortal Kombat 2 is the 2026 theatrical sequel featuring Karl Urban as Johnny Cage."

    harness = AgentHarness(registry=reg, gateway=_EchoGateway())
    ctx = HarnessTurnContext(session_id=sid, user_message="tell me more about Mortal Kombat 2")
    frames = [json.loads(f[6:]) for f in [x async for x in harness.run_turn(ctx)] if f.startswith("data: ")]
    chunks = [f["content"] for f in frames if f.get("type") == "chunk"]
    assert chunks == ["Mortal Kombat 2 is the 2026 theatrical sequel featuring Karl Urban as Johnny Cage."], chunks


def test_filter_and_rank_news_logs_and_applies_fallback_dedupe_on_ranker_error(caplog, monkeypatch):
    import logging
    from app import content_quality
    from app.harness.safety import filter_and_rank_news_items

    def _boom(_items):
        raise RuntimeError("ranker exploded")

    monkeypatch.setattr(content_quality, "rank_and_filter_content_items", _boom)
    rows = [
        {"title": "Fed Holds Rates", "url": "https://reuters.com/fed", "meta": "Reuters"},
        {"title": "Fed Holds Rates", "url": "https://reuters.com/fed", "meta": "Reuters"},
        {"title": "Acme Corp Announces Q3", "url": "https://globenewswire.com/acme", "meta": "GlobeNewswire"},
    ]
    with caplog.at_level(logging.WARNING, logger="html_notes.harness.safety"):
        kept = filter_and_rank_news_items(rows)
    assert len(kept) == 1
    assert kept[0]["title"] == "Fed Holds Rates"
    assert any("content_quality ranking failed" in rec.message for rec in caplog.records)


def test_filter_and_rank_news_works_with_real_content_quality_list_return(caplog):
    import logging
    from app import content_quality
    from app.harness.safety import filter_and_rank_news_items

    content_quality.init_content_quality_tables()
    rows = [
        {"title": "Fed Holds Rates Steady", "url": "https://reuters.com/fed", "meta": "Reuters"},
        {"title": "Acme Corp Announces Q3", "url": "https://globenewswire.com/acme", "meta": "GlobeNewswire"},
    ]
    with caplog.at_level(logging.WARNING, logger="html_notes.harness.safety"):
        kept = filter_and_rank_news_items(rows)
    assert [r["title"] for r in kept] == ["Fed Holds Rates Steady"]
    assert not any("content_quality ranking failed" in rec.message for rec in caplog.records)


def test_history_folded_into_system_summary_without_toolless_assistant_turns():
    from app.harness.hooks import HarnessTurnContext
    from app.harness.loop import _build_initial_messages

    ctx = HarnessTurnContext(session_id="sess-hist", user_message="what is the movie Werwulf about?")
    history = [
        {"role": "user", "content": "stock market news for the day"},
        {"role": "assistant", "content": "SPY flat. [Canvas updated: data_card 'Market'] <!--CANVAS_HTML_START--><div>raw</div><!--CANVAS_HTML_END-->"},
        {"role": "user", "content": "what is the movie Werwulf about?"},
    ]
    msgs, summary = _build_initial_messages(ctx, history)
    assert [m["role"] for m in msgs] == ["system", "user"]
    assert "PRIOR SESSION SUMMARY" in msgs[0]["content"]
    assert "SPY flat." in summary
    assert "[Canvas updated" not in msgs[0]["content"]
    assert "CANVAS_HTML_START" not in msgs[0]["content"]


def test_tool_scope_trims_menu_and_adds_domain_and_followup_tools():
    from app.harness.hooks import HarnessTurnContext
    from app.harness.tool_scope import select_openai_tools
    from app.harness.tools import register_all_tools

    reg = register_all_tools()
    movie_tools = {t["function"]["name"] for t in select_openai_tools(reg, HarnessTurnContext(session_id="s", user_message="what is the movie Werwulf about?"))}
    assert "web_search" in movie_tools and "canvas_upsert_widget" in movie_tools
    assert len(movie_tools) <= 10
    assert "market_briefing" not in movie_tools

    market_tools = {t["function"]["name"] for t in select_openai_tools(reg, HarnessTurnContext(session_id="s", user_message="stock market news for the day"))}
    assert "market_briefing" in market_tools and "stock_analysis" in market_tools

    music_tools = {t["function"]["name"] for t in select_openai_tools(reg, HarnessTurnContext(session_id="s", user_message="play my favorites"))}
    assert "music_play" in music_tools and "music_search" in music_tools

    # App open regex handles 'open wallgarden' and follow-ups inherit prior history domain
    app_tools = {t["function"]["name"] for t in select_openai_tools(reg, HarnessTurnContext(session_id="s", user_message="open wallgarden"))}
    assert "apps_open" in app_tools
    followup_tools = {
        t["function"]["name"]
        for t in select_openai_tools(
            reg,
            HarnessTurnContext(session_id="s", user_message="do that again"),
            history_summary="- User: play my favorites\n- Assistant: Loaded your favorites playlist.",
        )
    }
    assert "music_play" in followup_tools


def test_canvas_upsert_coerces_stringified_json_config():
    from app.harness.tools.canvas_tools import CanvasUpsertWidgetArgs

    args = CanvasUpsertWidgetArgs(
        widget_type="data_card",
        config='{"title": "Werwulf (2026)", "overview": "Robert Eggers folk horror"}',
    )
    assert isinstance(args.config, dict)
    assert args.config["title"] == "Werwulf (2026)"


@pytest.mark.asyncio
async def test_nemotron_hybrid_thinking_and_stop_fast_after_widget_commit(monkeypatch):
    from app import database
    from app.harness.hooks import HarnessTurnContext
    from app.harness.llm_gateway import LLMStreamEvent
    from app.harness.loop import AgentHarness
    from app.harness.tools import register_all_tools, research_tools

    sid = "sess-nemo-hybrid"
    database.create_chat_session(sid, "Nemo Hybrid")
    reg = register_all_tools()

    async def _fake_search(args, ctx):
        return {"query": args.query, "results": [{"title": "Werwulf (2026)", "url": "https://example.com", "snippet": "Robert Eggers 2026 film."}]}

    monkeypatch.setattr(reg.get("web_search"), "handler", _fake_search)

    calls_seen = []

    class _HybridGateway:
        async def stream_chat(self, messages, **kwargs):
            tool_names = [t["function"]["name"] for t in (kwargs.get("tools") or [])]
            calls_seen.append({
                "thinking": kwargs.get("thinking"),
                "max_tokens": kwargs.get("max_tokens"),
                "has_tools": bool(tool_names),
                "tool_names": tool_names,
            })
            step = len(calls_seen)
            if step == 1:
                yield LLMStreamEvent(
                    kind="tool_call",
                    tool_calls=[{"id": "c1", "type": "function", "function": {"name": "web_search", "arguments": '{"query": "Werwulf 2026 movie"}'}}],
                    finish_reason="tool_calls",
                )
                yield LLMStreamEvent(kind="finish", finish_reason="tool_calls")
            elif step == 2:
                yield LLMStreamEvent(
                    kind="tool_call",
                    tool_calls=[{"id": "c2", "type": "function", "function": {"name": "canvas_upsert_widget", "arguments": json.dumps({"widget_type": "data_card", "config": '{"title":"Werwulf (2026)","overview":"Robert Eggers Dec 2026 folk horror."}'})}}],
                    finish_reason="tool_calls",
                )
                yield LLMStreamEvent(kind="finish", finish_reason="tool_calls")
            else:
                yield LLMStreamEvent(kind="text_delta", text="Added a Werwulf (2026) card to your canvas — Robert Eggers' medieval werewolf film hits theaters Christmas Day 2026.")
                yield LLMStreamEvent(kind="finish", finish_reason="stop")

    harness = AgentHarness(registry=reg, gateway=_HybridGateway())
    ctx = HarnessTurnContext(session_id=sid, user_message="what is the movie Werwulf about?", model="nemotron35", provider="vllm")
    frames = [f async for f in harness.run_turn(ctx)]
    assert len(calls_seen) == 3
    # Step 1: fast tool selection (thinking=False)
    assert calls_seen[0]["thinking"] is False and calls_seen[0]["has_tools"] is True
    # Step 2: widget synthesis after search evidence keeps thinking=False with extra token headroom
    assert calls_seen[1]["thinking"] is False and calls_seen[1]["max_tokens"] == 2048 and calls_seen[1]["has_tools"] is True
    # Step 3: post-widget pass strips open-ended research tools to prevent search spirals while allowing a 2nd widget
    assert calls_seen[2]["thinking"] is False
    assert "web_search" not in calls_seen[2]["tool_names"]
    assert "canvas_upsert_widget" in calls_seen[2]["tool_names"]
    assert any('"status": "in-repo (nemotron35)"' in f for f in frames)


@pytest.mark.asyncio
async def test_loop_allows_two_widgets_then_stops_offering_tools():
    from app import database
    from app.harness.hooks import HarnessTurnContext
    from app.harness.llm_gateway import LLMStreamEvent
    from app.harness.loop import AgentHarness
    from app.harness.tools import register_all_tools

    sid = "sess-two-widgets"
    database.create_chat_session(sid, "Two Widgets")
    reg = register_all_tools()
    calls_seen = []

    class _TwoWidgetGateway:
        async def stream_chat(self, messages, **kwargs):
            calls_seen.append({"has_tools": bool(kwargs.get("tools")), "max_tokens": kwargs.get("max_tokens")})
            step = len(calls_seen)
            if step == 1:
                yield LLMStreamEvent(
                    kind="tool_call",
                    tool_calls=[{"id": "w1", "type": "function", "function": {"name": "canvas_upsert_widget", "arguments": json.dumps({"widget_type": "data_card", "config": {"title": "Card One", "overview": "First."}})}}],
                    finish_reason="tool_calls",
                )
                yield LLMStreamEvent(kind="finish", finish_reason="tool_calls")
            elif step == 2:
                yield LLMStreamEvent(
                    kind="tool_call",
                    tool_calls=[{"id": "w2", "type": "function", "function": {"name": "canvas_upsert_widget", "arguments": json.dumps({"widget_type": "checklist", "config": {"title": "Card Two", "items": ["A", "B"]}})}}],
                    finish_reason="tool_calls",
                )
                yield LLMStreamEvent(kind="finish", finish_reason="tool_calls")
            else:
                yield LLMStreamEvent(kind="text_delta", text="Added both cards to your canvas.")
                yield LLMStreamEvent(kind="finish", finish_reason="stop")

    harness = AgentHarness(registry=reg, gateway=_TwoWidgetGateway())
    ctx = HarnessTurnContext(session_id=sid, user_message="show card one and card two")
    _ = [f async for f in harness.run_turn(ctx)]
    assert len(ctx.committed_widgets) == 2
    assert calls_seen[1]["has_tools"] is True and calls_seen[1]["max_tokens"] == 1536
    assert calls_seen[2]["has_tools"] is False and calls_seen[2]["max_tokens"] == 180


def test_llm_gateway_skips_404_nemotron_shim_and_prioritizes_cached_model():
    import time
    from app.harness import llm_gateway as gw_mod

    gw_mod.reset_caches()
    gw = gw_mod.LLMGateway(
        las_url="http://las.test:5591",
        shim_path="/vllm-shim/qwen",
        fallback_endpoints=["http://10.0.0.141:8000", "http://10.0.0.30:8000"],
    )
    gw_mod._MODEL_CACHE["http://10.0.0.30:8000"] = (time.time(), ["nemotron35"])
    bases = gw.candidate_bases(provider="vllm", explicit_model="nemotron35")
    assert all("/vllm-shim/nemotron" not in b for b in bases)
    assert bases[0] == "http://10.0.0.30:8000"
    gw_mod.reset_caches()
