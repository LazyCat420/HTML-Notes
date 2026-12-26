"""Unit tests for resilient JSON repair, flattened canvas args, gateway failover, and snappy loop."""
from __future__ import annotations

import asyncio
import json

import httpx
import pytest
import respx

from app.harness.hooks import HarnessTurnContext
from app.harness.json_repair import (
    extract_inline_tool_calls,
    looks_like_tool_markup,
    parse_llm_json_object,
)
from app.harness.llm_gateway import LLMGateway, LLMStreamEvent, reset_caches
from app.harness.loop import AgentHarness
from app.harness.tools import register_all_tools
from app.harness.tools.canvas_tools import CanvasUpsertWidgetArgs


def test_parse_llm_json_repairs_fences_newlines_trailing_commas_and_truncation():
    # Code fence + raw newline inside string + trailing comma
    raw = '```json\n{"widget_type": "data_card", "config": {"title": "Pasta",\n"answer": "Line 1\nLine 2",},}\n```'
    parsed, err = parse_llm_json_object(raw)
    assert err is None and parsed is not None
    assert parsed["widget_type"] == "data_card"
    assert parsed["config"]["answer"] == "Line 1\nLine 2"

    # Double-encoded JSON string
    double_encoded = json.dumps(json.dumps({"query": "rust async"}))
    parsed2, err2 = parse_llm_json_object(double_encoded)
    assert err2 is None and parsed2 == {"query": "rust async"}

    # Truncated closing braces near max_tokens
    truncated = '{"widget_type": "data_card", "config": {"title": "Cut Off", "answer": "Complete text"'
    parsed3, err3 = parse_llm_json_object(truncated)
    assert err3 is None and parsed3 == {
        "widget_type": "data_card",
        "config": {"title": "Cut Off", "answer": "Complete text"},
    }

    # Truly invalid non-object input fails cleanly
    parsed4, err4 = parse_llm_json_object("not json at all")
    assert parsed4 is None and err4 is not None


def test_extract_inline_tool_calls_recovers_xml_and_strips_markup():
    raw = (
        'Let me look that up.\n'
        '<tool_call>{"name": "web_search", "arguments": {"query": "best pasta 2026"}}</tool_call>'
    )
    assert looks_like_tool_markup(raw)
    cleaned, calls = extract_inline_tool_calls(raw)
    assert cleaned == "Let me look that up."
    assert len(calls) == 1
    assert calls[0]["function"]["name"] == "web_search"
    assert json.loads(calls[0]["function"]["arguments"]) == {"query": "best pasta 2026"}


def test_canvas_upsert_lifts_flattened_top_level_fields_into_config():
    args = CanvasUpsertWidgetArgs.model_validate({
        "widget_type": "data_card",
        "title": "Dune Messiah",
        "answer": "Directed by Denis Villeneuve.",
        "items": [{"title": "IMDb", "url": "https://example.com"}],
        "spoken_summary": "Added a Dune Messiah card to your canvas. It covers the cast and release window. Extra third sentence.",
    })
    assert args.config["title"] == "Dune Messiah"
    assert args.config["answer"] == "Directed by Denis Villeneuve."
    assert len(args.config["items"]) == 1
    assert args.spoken_summary is not None


def test_registry_validate_args_repairs_malformed_json_and_hints_expected_keys():
    reg = register_all_tools()
    raw = '{"widget_type": "data_card", "title": "Repair Test", "answer": "Line A\nLine B",}'
    validated, err = reg.validate_args("canvas_upsert_widget", raw)
    assert err is None and validated is not None
    assert validated.config["title"] == "Repair Test"
    assert validated.config["answer"] == "Line A\nLine B"

    _bad, bad_err = reg.validate_args("canvas_upsert_widget", {"widget_type": "not_a_widget"})
    assert bad_err is not None
    assert "expected keys:" in bad_err
    assert "spoken_summary" in bad_err


@pytest.mark.asyncio
@respx.mock
async def test_gateway_fails_over_on_empty_length_starved_reasoning_stream():
    reset_caches()
    respx.get("http://las.test:5591/vllm-shim/qwen/v1/models").mock(
        return_value=httpx.Response(200, json={"data": [{"id": "Reasoning-Model"}]})
    )
    respx.get("http://fallback.test:8000/v1/models").mock(
        return_value=httpx.Response(200, json={"data": [{"id": "Fast-Model"}]})
    )
    # First endpoint burns budget in reasoning_content and ends with finish_reason=length, no content
    starved_sse = (
        'data: {"choices":[{"delta":{"reasoning_content":"thinking forever..."}}]}\n\n'
        'data: {"choices":[{"delta":{},"finish_reason":"length"}]}\n\n'
        'data: [DONE]\n\n'
    )
    ok_sse = (
        'data: {"choices":[{"delta":{"content":"Snappy answer."},"finish_reason":"stop"}]}\n\n'
        'data: [DONE]\n\n'
    )
    respx.post("http://las.test:5591/vllm-shim/qwen/v1/chat/completions").mock(
        return_value=httpx.Response(200, text=starved_sse)
    )
    respx.post("http://fallback.test:8000/v1/chat/completions").mock(
        return_value=httpx.Response(200, text=ok_sse)
    )

    gw = LLMGateway(las_url="http://las.test:5591", fallback_endpoints=["http://fallback.test:8000"])
    events = [ev async for ev in gw.stream_chat([{"role": "user", "content": "hi"}])]
    text = "".join(ev.text for ev in events if ev.kind == "text_delta")
    assert text == "Snappy answer."


@pytest.mark.asyncio
@respx.mock
async def test_gateway_recovers_inline_tool_call_without_leaking_xml():
    reset_caches()
    respx.get("http://las.test:5591/vllm-shim/qwen/v1/models").mock(
        return_value=httpx.Response(200, json={"data": [{"id": "Local-Model"}]})
    )
    xml_sse = (
        'data: {"choices":[{"delta":{"content":"<tool_call>{\\"name\\": \\"web_search\\", "}}]}\n\n'
        'data: {"choices":[{"delta":{"content":"\\"arguments\\": {\\"query\\": \\"test\\"}}</tool_call>"},"finish_reason":"stop"}]}\n\n'
        'data: [DONE]\n\n'
    )
    respx.post("http://las.test:5591/vllm-shim/qwen/v1/chat/completions").mock(
        return_value=httpx.Response(200, text=xml_sse)
    )

    gw = LLMGateway(las_url="http://las.test:5591", fallback_endpoints=[])
    tools = [{"type": "function", "function": {"name": "web_search", "parameters": {"type": "object"}}}]
    events = [ev async for ev in gw.stream_chat([{"role": "user", "content": "search"}], tools=tools)]
    assert not any(ev.kind == "text_delta" and "<tool_call" in ev.text for ev in events)
    tc_events = [ev for ev in events if ev.kind == "tool_call"]
    assert len(tc_events) == 1
    assert tc_events[0].tool_calls[0]["function"]["name"] == "web_search"


@pytest.mark.asyncio
async def test_loop_finishes_without_third_llm_pass_when_spoken_summary_provided(monkeypatch):
    from app import database

    sid = "sess-single-pass-finish"
    database.create_chat_session(sid, "Single Pass Finish")
    reg = register_all_tools()

    async def _fake_search(args, ctx):
        return {"query": args.query, "results": [{"title": "Result", "url": "https://example.com", "snippet": "Good info."}]}

    monkeypatch.setattr(reg.get("web_search"), "handler", _fake_search)

    calls = []

    class _TwoPassGateway:
        async def stream_chat(self, messages, **kwargs):
            calls.append(kwargs)
            if len(calls) == 1:
                yield LLMStreamEvent(
                    kind="tool_call",
                    tool_calls=[{"id": "s1", "type": "function", "function": {"name": "web_search", "arguments": '{"query": "python tips"}'}}],
                    finish_reason="tool_calls",
                )
                yield LLMStreamEvent(kind="finish", finish_reason="tool_calls")
            elif len(calls) == 2:
                yield LLMStreamEvent(
                    kind="tool_call",
                    tool_calls=[{
                        "id": "w1",
                        "type": "function",
                        "function": {
                            "name": "canvas_upsert_widget",
                            "arguments": json.dumps({
                                "widget_type": "data_card",
                                "config": {"title": "Python Tips", "answer": "Use list slicing `[::-1]` to reverse a list."},
                                "spoken_summary": "Added a Python Tips card showing how to reverse a list cleanly.",
                            }),
                        },
                    }],
                    finish_reason="tool_calls",
                )
                yield LLMStreamEvent(kind="finish", finish_reason="tool_calls")
            else:
                raise AssertionError("Should not invoke a 3rd LLM pass when spoken_summary was provided!")

    harness = AgentHarness(registry=reg, gateway=_TwoPassGateway())
    ctx = HarnessTurnContext(session_id=sid, user_message="python list reverse tips", provider="vllm")
    frames = [json.loads(raw[6:]) async for raw in harness.run_turn(ctx) if raw.startswith("data: ")]
    assert len(calls) == 2
    assert all(c["thinking"] is False for c in calls)
    chunks = [f["content"] for f in frames if f.get("type") == "chunk"]
    assert chunks == ["Added a Python Tips card showing how to reverse a list cleanly."]
    assert any(f.get("type") == "component" for f in frames)


@pytest.mark.asyncio
async def test_fetch_top_result_page_texts_keeps_fast_url_when_other_hangs(monkeypatch):
    from app.services import page_fetch, search as search_service

    async def _mixed_fetch(item, max_chars=2500):
        if item["url"].endswith("/slow"):
            await asyncio.sleep(5.0)
            return "too slow"
        return "Fast page content"

    monkeypatch.setattr(search_service, "_fetch_news_page_text", _mixed_fetch)
    results = [
        {"url": "https://example.com/fast"},
        {"url": "https://example.com/slow"},
    ]
    texts = await page_fetch.fetch_top_result_page_texts(
        results, limit=2, timeout_s=1.0, per_url_timeout_s=0.15, context_label="test"
    )
    assert texts == ["Fast page content", ""]


@pytest.mark.asyncio
@respx.mock
async def test_fast_llm_json_repairs_raw_newlines_and_trailing_commas(monkeypatch):
    from app import llm as llm_mod

    monkeypatch.setattr(llm_mod, "_configured_vllm_urls", lambda: ["http://vllm.test:8000"])
    llm_mod._fast_model.clear()
    llm_mod._ENDPOINT_LAST_FAILURE.clear()
    respx.get("http://vllm.test:8000/v1/models").mock(
        return_value=httpx.Response(200, json={"data": [{"id": "Local-JSON-Model"}]})
    )
    respx.post("http://vllm.test:8000/v1/chat/completions").mock(
        return_value=httpx.Response(
            200,
            json={
                "choices": [{
                    "message": {
                        "content": '```json\n{"overview": "Line 1\nLine 2", "items": [],}\n```',
                    }
                }]
            },
        )
    )
    data = await llm_mod.fast_llm_json("return json", max_tokens=200)
    assert data == {"overview": "Line 1\nLine 2", "items": []}


@pytest.mark.asyncio
async def test_loop_recovers_inline_tool_call_without_streaming_raw_xml(monkeypatch):
    from app import database

    sid = "sess-inline-xml-loop"
    database.create_chat_session(sid, "Inline XML")
    reg = register_all_tools()

    class _InlineXmlGateway:
        def __init__(self):
            self.calls = 0

        async def stream_chat(self, messages, **kwargs):
            self.calls += 1
            if self.calls == 1:
                yield LLMStreamEvent(
                    kind="text_delta",
                    text='<tool_call>{"name": "canvas_upsert_widget", "arguments": {"widget_type": "checklist", "title": "Groceries", "items": ["Apples", "Milk"], "spoken_summary": "Added your Groceries checklist."}}</tool_call>',
                )
                yield LLMStreamEvent(kind="finish", finish_reason="stop")
            else:
                raise AssertionError("Should finish cleanly after recovering inline tool_call with spoken_summary")

    harness = AgentHarness(registry=reg, gateway=_InlineXmlGateway())
    ctx = HarnessTurnContext(session_id=sid, user_message="make a groceries checklist")
    frames = [json.loads(raw[6:]) async for raw in harness.run_turn(ctx) if raw.startswith("data: ")]
    chunks = [f["content"] for f in frames if f.get("type") == "chunk"]
    assert all("<tool_call" not in c for c in chunks)
    assert chunks == ["Added your Groceries checklist."]
    assert any(f.get("type") == "component" for f in frames)

