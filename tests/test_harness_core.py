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
