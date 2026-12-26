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
from app.harness.tools.canvas_tools import CanvasUpsertWidgetArgs, _trim_spoken_summary
from tests.test_harness_core import _FakeGateway
from tests.test_research_iterations import _tool_events


def test_parse_llm_json_repairs_fences_newlines_trailing_commas_and_truncation():
    raw = '```json\n{"widget_type": "data_card", "config": {"title": "Pasta",\n"answer": "Line 1\nLine 2",},}\n```'
    parsed, err = parse_llm_json_object(raw)
    assert err is None and parsed is not None
    assert parsed["widget_type"] == "data_card"
    assert parsed["config"]["answer"] == "Line 1\nLine 2"

    double_encoded = json.dumps(json.dumps({"query": "rust async"}))
    parsed2, err2 = parse_llm_json_object(double_encoded)
    assert err2 is None and parsed2 == {"query": "rust async"}

    # Missing outer brace after nested object must keep trailing fields (R1-F1)
    nested_truncated = '{"items":[{"title":"A"}],"answer":"Important text" '
    parsed3, err3 = parse_llm_json_object(nested_truncated, allow_truncated_strings=False)
    assert err3 is None and parsed3 == {"items": [{"title": "A"}], "answer": "Important text"}

    # Unterminated string is rejected when allow_truncated_strings=False (R1-F2)
    cut_str = '{"note_id":"n1","rendered_html":"<p>First paragraph'
    parsed_bad, err_bad = parse_llm_json_object(cut_str, allow_truncated_strings=False)
    assert parsed_bad is None and err_bad is not None and "Truncated" in err_bad

    parsed4, err4 = parse_llm_json_object("not json at all")
    assert parsed4 is None and err4 is not None


def test_extract_inline_tool_calls_ignores_fenced_examples_and_disallowed_tools():
    raw = (
        'Let me look that up.\n'
        '<tool_call>{"name": "web_search", "arguments": {"query": "best pasta 2026"}}</tool_call>'
    )
    assert looks_like_tool_markup(raw)
    cleaned, calls = extract_inline_tool_calls(raw, allowed_names={"web_search"})
    assert cleaned == "Let me look that up."
    assert len(calls) == 1
    assert calls[0]["function"]["name"] == "web_search"
    assert json.loads(calls[0]["function"]["arguments"]) == {"query": "best pasta 2026"}

    # Code-fenced documentation example must NOT execute (R1-F4)
    example = 'Example:\n```xml\n<tool_call>{"name":"canvas_remove_widget","arguments":{"widget_id":"groceries"}}</tool_call>\n```'
    ex_clean, ex_calls = extract_inline_tool_calls(example, allowed_names={"canvas_remove_widget"})
    assert ex_calls == []
    assert "<tool_call>" in ex_clean

    # Unoffered tool name must NOT execute
    _c2, disallowed = extract_inline_tool_calls(raw, allowed_names={"canvas_read"})
    assert disallowed == []


def test_canvas_upsert_lifts_flattened_fields_and_preserves_malformed_nested_config():
    args = CanvasUpsertWidgetArgs.model_validate({
        "widget_type": "data_card",
        "title": "Dune Messiah",
        "answer": "Directed by Denis Villeneuve.",
        "items": [{"title": "IMDb", "url": "https://example.com"}],
        "spoken_summary": "Dr. Vance added a U.S. box office card. Second sentence stays. Third sentence drops.",
        "turn_complete": True,
    })
    assert args.config["title"] == "Dune Messiah"
    assert args.config["answer"] == "Directed by Denis Villeneuve."
    assert args.turn_complete is True

    # Malformed nested config combined with flattened title must fail validation (R1-F5)
    with pytest.raises(Exception):
        CanvasUpsertWidgetArgs.model_validate({
            "widget_type": "checklist",
            "title": "Groceries",
            "config": "{not valid json",
        })

    # Stringified JSON array config (valid or trailing-comma) must fail validation (R2-F1, R3-F1)
    for bad_array in ('[{"title":"Milk"},{"title":"Bread"}]', '[{"title":"Milk"},{"title":"Bread"},]'):
        with pytest.raises(Exception):
            CanvasUpsertWidgetArgs.model_validate({
                "widget_type": "checklist",
                "title": "Shopping",
                "config": bad_array,
            })


def test_trim_spoken_summary_respects_abbreviations_and_word_boundaries():
    abbrev = "Dr. Smith visited the U.S. capital today. He met with St. Jude staff. Third sentence omitted."
    trimmed = _trim_spoken_summary(abbrev)
    assert "Dr. Smith" in trimmed and "U.S. capital" in trimmed and "Third sentence" not in trimmed

    long_one = " ".join(f"word{i}" for i in range(40))
    clamped = _trim_spoken_summary(long_one)
    assert len(clamped.rstrip("…").split()) == 25
    assert clamped.endswith("…")


def test_registry_validate_args_repairs_and_rejects_truncated_write_strings():
    reg = register_all_tools()
    raw = '{"widget_type": "data_card", "title": "Repair Test", "answer": "Line A\nLine B",}'
    validated, err = reg.validate_args("canvas_upsert_widget", raw)
    assert err is None and validated is not None
    assert validated.config["title"] == "Repair Test"
    assert validated.config["answer"] == "Line A\nLine B"

    # Truncated string on write tool notes_update must be rejected (R1-F2)
    _val_trunc, trunc_err = reg.validate_args("notes_update", '{"note_id":"n1","rendered_html":"<p>Half')
    assert trunc_err is not None and "Truncated" in trunc_err

    _bad, bad_err = reg.validate_args("canvas_upsert_widget", {"widget_type": "not_a_widget"})
    assert bad_err is not None and "expected keys:" in bad_err and "spoken_summary" in bad_err


@pytest.mark.asyncio
@respx.mock
async def test_gateway_fails_over_on_empty_or_whitespace_reasoning_stream():
    reset_caches()
    respx.get("http://las.test:5591/vllm-shim/qwen/v1/models").mock(
        return_value=httpx.Response(200, json={"data": [{"id": "Reasoning-Model"}]})
    )
    respx.get("http://fallback.test:8000/v1/models").mock(
        return_value=httpx.Response(200, json={"data": [{"id": "Fast-Model"}]})
    )
    # Reasoning + whitespace-only content ending in length must still fail over (R1-F11)
    starved_sse = (
        'data: {"choices":[{"delta":{"reasoning_content":"thinking forever..."}}]}\n\n'
        'data: {"choices":[{"delta":{"content":"\\n  "},"finish_reason":"length"}]}\n\n'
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
    assert "".join(ev.text for ev in events if ev.kind == "text_delta") == "Snappy answer."


@pytest.mark.asyncio
@respx.mock
async def test_gateway_recovers_split_inline_tool_call_and_drops_unclosed_markup():
    reset_caches()
    respx.get("http://las.test:5591/vllm-shim/qwen/v1/models").mock(
        return_value=httpx.Response(200, json={"data": [{"id": "Local-Model"}]})
    )
    # Tag split across deltas AFTER prose started (R1-F10)
    xml_sse = (
        'data: {"choices":[{"delta":{"content":"Checking now. <to"}}]}\n\n'
        'data: {"choices":[{"delta":{"content":"ol_call>{\\"name\\": \\"web_search\\", "}}]}\n\n'
        'data: {"choices":[{"delta":{"content":"\\"arguments\\": {\\"query\\": \\"test\\"}}</tool_call>"},"finish_reason":"stop"}]}\n\n'
        'data: [DONE]\n\n'
    )
    respx.post("http://las.test:5591/vllm-shim/qwen/v1/chat/completions").mock(
        return_value=httpx.Response(200, text=xml_sse)
    )

    gw = LLMGateway(las_url="http://las.test:5591", fallback_endpoints=[])
    tools = [{"type": "function", "function": {"name": "web_search", "parameters": {"type": "object"}}}]
    events = [ev async for ev in gw.stream_chat([{"role": "user", "content": "search"}], tools=tools)]
    text_out = "".join(ev.text for ev in events if ev.kind == "text_delta")
    assert "<to" not in text_out and "<tool_call" not in text_out
    tc_events = [ev for ev in events if ev.kind == "tool_call"]
    assert len(tc_events) == 1
    assert tc_events[0].tool_calls[0]["function"]["name"] == "web_search"

    # Fenced Markdown example streamed through gateway must NOT execute as tool call (R1-F4)
    fenced_sse = (
        'data: {"choices":[{"delta":{"content":"Example:\\n```xml\\n"}}]}\n\n'
        'data: {"choices":[{"delta":{"content":"<tool_call>{\\"name\\":\\"canvas_remove_widget\\",\\"arguments\\":{\\"widget_id\\":\\"groceries\\"}}</tool_call>\\n```"},"finish_reason":"stop"}]}\n\n'
        'data: [DONE]\n\n'
    )
    respx.post("http://las.test:5591/vllm-shim/qwen/v1/chat/completions").mock(
        return_value=httpx.Response(200, text=fenced_sse)
    )
    rm_tools = [{"type": "function", "function": {"name": "canvas_remove_widget", "parameters": {"type": "object"}}}]
    fenced_events = [ev async for ev in gw.stream_chat([{"role": "user", "content": "show example"}], tools=rm_tools)]
    assert not any(ev.kind == "tool_call" for ev in fenced_events)

    # Truncated/unclosed <tool_call> tail on tool-less pass must be stripped, never leaked (R1-F10)
    trunc_sse = (
        'data: {"choices":[{"delta":{"content":"Done. <tool_call>{\\"name\\":\\"web_search\\""},"finish_reason":"stop"}]}\n\n'
        'data: [DONE]\n\n'
    )
    respx.post("http://las.test:5591/vllm-shim/qwen/v1/chat/completions").mock(
        return_value=httpx.Response(200, text=trunc_sse)
    )
    trunc_events = [ev async for ev in gw.stream_chat([{"role": "user", "content": "hi"}], tools=None)]
    trunc_text = "".join(ev.text for ev in trunc_events if ev.kind == "text_delta")
    assert trunc_text.strip() == "Done." and "<tool_call" not in trunc_text


@pytest.mark.asyncio
async def test_loop_fast_finish_and_canonical_repaired_history_and_two_card_safety(monkeypatch):
    from app import database

    sid = "sess-single-pass-finish"
    database.create_chat_session(sid, "Single Pass Finish")
    reg = register_all_tools()

    async def _fake_search(args, ctx):
        return {"query": args.query, "results": [{"title": "Result", "url": "https://example.com", "snippet": "Good info."}]}

    monkeypatch.setattr(reg.get("web_search"), "handler", _fake_search)

    # Pass 1 sends malformed JSON with trailing comma; reuse _tool_events (R1-F14) and verify canonical history (R1-F3)
    malformed_search = _tool_events("s1", "web_search", {"query": "python tips"})
    malformed_search[0].tool_calls[0]["function"]["arguments"] = '{"query": "python tips",}'
    widget_finish = _tool_events(
        "w1",
        "canvas_upsert_widget",
        {
            "widget_type": "data_card",
            "config": {"title": "Python Tips", "answer": "Use list slicing `[::-1]` to reverse a list."},
            "spoken_summary": "Added a Python Tips card showing how to reverse a list cleanly.",
            "turn_complete": True,
        },
    )
    gw = _FakeGateway([malformed_search, widget_finish])
    harness = AgentHarness(registry=reg, gateway=gw)
    ctx = HarnessTurnContext(session_id=sid, user_message="python list reverse tips", provider="vllm")
    frames = [json.loads(raw[6:]) async for raw in harness.run_turn(ctx) if raw.startswith("data: ")]

    assert len(gw.calls) == 2
    assert not any(f.get("type") == "error" for f in frames)
    # Assistant tool_calls sent to Pass 2 must be valid json.loads-parseable JSON (R1-F3)
    assistant_msgs = [m for m in gw.calls[1]["messages"] if m.get("role") == "assistant" and m.get("tool_calls")]
    assert json.loads(assistant_msgs[0]["tool_calls"][0]["function"]["arguments"]) == {"query": "python tips", "limit": 6}
    chunks = [f["content"] for f in frames if f.get("type") == "chunk"]
    assert chunks == ["Added a Python Tips card showing how to reverse a list cleanly."]

    # Two sequential widgets with spoken_summary where first has turn_complete=False must NOT stop early (R1-F6)
    card1 = _tool_events("c1", "canvas_upsert_widget", {
        "widget_type": "data_card",
        "config": {"title": "Card 1", "answer": "First."},
        "spoken_summary": "Added card one.",
        "turn_complete": False,
    })
    card2 = _tool_events("c2", "canvas_upsert_widget", {
        "widget_type": "checklist",
        "config": {"title": "Card 2", "items": ["A", "B"]},
        "spoken_summary": "Added both cards to your canvas.",
        "turn_complete": True,
    })
    gw2 = _FakeGateway([card1, card2])
    ctx2 = HarnessTurnContext(session_id=sid, user_message="show two cards")
    frames2 = [json.loads(raw[6:]) async for raw in AgentHarness(registry=reg, gateway=gw2).run_turn(ctx2) if raw.startswith("data: ")]
    assert len(gw2.calls) == 2 and len(ctx2.committed_widgets) == 2
    assert [f["content"] for f in frames2 if f.get("type") == "chunk"] == ["Added both cards to your canvas."]

    # Rejected call with valid JSON preserves arguments in retry history (R2-F2)
    bad_type = _tool_events("bad1", "canvas_upsert_widget", {
        "widget_type": "invalid_type",
        "config": {"title": "Detailed Recipe", "answer": "Ingredients and steps."},
    })
    fixed_card = _tool_events("ok1", "canvas_upsert_widget", {
        "widget_type": "data_card",
        "config": {"title": "Detailed Recipe", "answer": "Ingredients and steps."},
        "spoken_summary": "Added your Detailed Recipe card.",
        "turn_complete": True,
    })
    gw3 = _FakeGateway([bad_type, fixed_card])
    ctx3 = HarnessTurnContext(session_id=sid, user_message="show detailed recipe")
    _ = [f async for f in AgentHarness(registry=reg, gateway=gw3).run_turn(ctx3)]
    retry_assistant = [m for m in gw3.calls[1]["messages"] if m.get("role") == "assistant" and m.get("tool_calls")]
    preserved = json.loads(retry_assistant[0]["tool_calls"][0]["function"]["arguments"])
    assert preserved["config"]["title"] == "Detailed Recipe"

    # Buffered finalization strips dangling <tool_call>{ tail before emitting chunk (R1-F10)
    gw4 = _FakeGateway([[
        LLMStreamEvent(kind="text_delta", text="Done. <tool_call>{"),
        LLMStreamEvent(kind="finish", finish_reason="stop"),
    ]])
    ctx4 = HarnessTurnContext(session_id=sid, user_message="say done")
    frames4 = [json.loads(raw[6:]) async for raw in AgentHarness(registry=reg, gateway=gw4).run_turn(ctx4) if raw.startswith("data: ")]
    chunks4 = [f["content"] for f in frames4 if f.get("type") == "chunk"]
    assert chunks4 == ["Done."] and all("<tool_call" not in c for c in chunks4)


@pytest.mark.asyncio
async def test_fenced_tool_examples_are_never_executed_or_stripped_and_incomplete_tag_stripped(monkeypatch):
    from app import database

    sid = "sess-fenced-examples"
    database.create_chat_session(sid, "Fenced Examples")
    reg = register_all_tools()
    removed_called = {"flag": False}

    async def _fail_if_removed(args, ctx):
        removed_called["flag"] = True
        return {"success": True}

    monkeypatch.setattr(reg.get("canvas_remove_widget"), "handler", _fail_if_removed)

    # Truncated unclosed fenced example must NOT execute canvas_remove_widget (R3-F2)
    truncated_fenced = 'Example:\n```xml\n<tool_call>{"name":"canvas_remove_widget","arguments":{"widget_id":"groceries"}}</tool_call>'
    gw_trunc = _FakeGateway([[
        LLMStreamEvent(kind="text_delta", text=truncated_fenced),
        LLMStreamEvent(kind="finish", finish_reason="length"),
    ]])
    ctx_trunc = HarnessTurnContext(session_id=sid, user_message="show example of removing a widget")
    _ = [f async for f in AgentHarness(registry=reg, gateway=gw_trunc).run_turn(ctx_trunc)]
    assert removed_called["flag"] is False

    # Complete fenced example + following prose must reach user unchanged (R3-F3)
    full_fenced = truncated_fenced + "\n```\nAfter the example."
    gw_full = _FakeGateway([[
        LLMStreamEvent(kind="text_delta", text=full_fenced),
        LLMStreamEvent(kind="finish", finish_reason="stop"),
    ]])
    ctx_full = HarnessTurnContext(session_id=sid, user_message="show tool call format")
    frames_full = [json.loads(raw[6:]) async for raw in AgentHarness(registry=reg, gateway=gw_full).run_turn(ctx_full) if raw.startswith("data: ")]
    chunks_full = "".join(f["content"] for f in frames_full if f.get("type") == "chunk")
    assert chunks_full == full_fenced and removed_called["flag"] is False

    # Length-truncated incomplete opening tag `<tool_cal` is stripped at end of stream (R3-F4)
    gw_inc = _FakeGateway([[
        LLMStreamEvent(kind="text_delta", text="Done. <tool_cal"),
        LLMStreamEvent(kind="finish", finish_reason="length"),
    ]])
    ctx_inc = HarnessTurnContext(session_id=sid, user_message="finish cleanly")
    frames_inc = [json.loads(raw[6:]) async for raw in AgentHarness(registry=reg, gateway=gw_inc).run_turn(ctx_inc) if raw.startswith("data: ")]
    assert [f["content"] for f in frames_inc if f.get("type") == "chunk"] == ["Done."]


@pytest.mark.asyncio
@respx.mock
async def test_closing_check_edge_cases_for_inline_backticks_tilde_fences_live_flush_and_prefixed_arrays():
    from app import database

    # Prose-prefixed JSON array must be rejected instead of collapsing to first object (R4-F3)
    parsed, err = parse_llm_json_object('Here is the config: [{"title":"Milk"},{"title":"Bread"},]', allow_truncated_strings=False)
    assert parsed is None and err is not None

    # Gateway preserves inline-backtick and tilde-fenced examples and strips `<tool_` at EOF (R4-F1, R4-F4)
    reset_caches()
    respx.get("http://las.test:5591/vllm-shim/qwen/v1/models").mock(
        return_value=httpx.Response(200, json={"data": [{"id": "Local-Model"}]})
    )
    gw = LLMGateway(las_url="http://las.test:5591", fallback_endpoints=[])
    rm_tools = [{"type": "function", "function": {"name": "canvas_remove_widget", "parameters": {"type": "object"}}}]

    for sample in (
        'Example: `<tool_call>{"name":"canvas_remove_widget","arguments":{"widget_id":"groceries"}}</tool_call>`',
        '~~~xml\n<tool_call>{"name":"canvas_remove_widget","arguments":{"widget_id":"groceries"}}</tool_call>\n~~~',
    ):
        sse = f'data: {json.dumps({"choices": [{"delta": {"content": sample}, "finish_reason": "stop"}]})}\n\ndata: [DONE]\n\n'
        respx.post("http://las.test:5591/vllm-shim/qwen/v1/chat/completions").mock(return_value=httpx.Response(200, text=sse))
        evs = [ev async for ev in gw.stream_chat([{"role": "user", "content": "example"}], tools=rm_tools)]
        assert not any(ev.kind == "tool_call" for ev in evs)

    short_trunc_sse = 'data: {"choices":[{"delta":{"content":"Done. <tool_"},"finish_reason":"length"}]}\n\ndata: [DONE]\n\n'
    respx.post("http://las.test:5591/vllm-shim/qwen/v1/chat/completions").mock(return_value=httpx.Response(200, text=short_trunc_sse))
    short_evs = [ev async for ev in gw.stream_chat([{"role": "user", "content": "hi"}], tools=rm_tools)]
    assert "".join(ev.text for ev in short_evs if ev.kind == "text_delta").strip() == "Done."

    # Live streaming across buffer-flush threshold preserves fenced <tool_call> example (R4-F2)
    sid = "sess-live-flush-fence"
    database.create_chat_session(sid, "Live Flush Fence")
    reg = register_all_tools()
    intro = ("Introductory explanation sentence. " * 7) + "\n```xml\n"
    tag_chunk = '<tool_call>{"name":"canvas_remove_widget","arguments":{"widget_id":"groceries"}}</tool_call>\n```'
    gw_live = _FakeGateway([[
        LLMStreamEvent(kind="text_delta", text=intro),
        LLMStreamEvent(kind="text_delta", text=tag_chunk),
        LLMStreamEvent(kind="finish", finish_reason="stop"),
    ]])
    ctx_live = HarnessTurnContext(session_id=sid, user_message="show long fenced example")
    frames_live = [json.loads(raw[6:]) async for raw in AgentHarness(registry=reg, gateway=gw_live).run_turn(ctx_live) if raw.startswith("data: ")]
    streamed_text = "".join(f["content"] for f in frames_live if f.get("type") == "chunk")
    assert tag_chunk in streamed_text


@pytest.mark.asyncio
async def test_loop_recovers_inline_tool_call_using_shared_fake_gateway():
    from app import database

    sid = "sess-inline-xml-loop"
    database.create_chat_session(sid, "Inline XML")
    reg = register_all_tools()

    gw = _FakeGateway([[
        LLMStreamEvent(
            kind="text_delta",
            text='<tool_call>{"name": "canvas_upsert_widget", "arguments": {"widget_type": "checklist", "title": "Groceries", "items": ["Apples", "Milk"], "spoken_summary": "Added your Groceries checklist.", "turn_complete": true}}</tool_call>',
        ),
        LLMStreamEvent(kind="finish", finish_reason="stop"),
    ]])
    ctx = HarnessTurnContext(session_id=sid, user_message="make a groceries checklist")
    frames = [json.loads(raw[6:]) async for raw in AgentHarness(registry=reg, gateway=gw).run_turn(ctx) if raw.startswith("data: ")]
    assert len(gw.calls) == 1
    assert not any(f.get("type") == "error" for f in frames)
    chunks = [f["content"] for f in frames if f.get("type") == "chunk"]
    assert chunks == ["Added your Groceries checklist."]
    assert any(f.get("type") == "component" for f in frames)


@pytest.mark.asyncio
async def test_fetch_top_result_page_texts_and_read_web_page_timeout_bounds(monkeypatch):
    from app.harness.tools import research_tools
    from app.services import page_fetch, search as search_service

    async def _mixed_fetch(item, max_chars=2500):
        if item["url"].endswith("/slow"):
            await asyncio.sleep(5.0)
            return "too slow"
        return "Fast page content"

    monkeypatch.setattr(search_service, "_fetch_news_page_text", _mixed_fetch)
    texts = await page_fetch.fetch_top_result_page_texts(
        [{"url": "https://example.com/fast"}, {"url": "https://example.com/slow"}],
        limit=2,
        timeout_s=1.0,
        per_url_timeout_s=0.15,
        context_label="test",
    )
    assert texts == ["Fast page content", ""]

    # Direct read_web_page tool enforces wall-clock timeout cleanly (R1-F17)
    import app.main as main

    async def _stalled_read(url, max_chars=8000, offset=0):
        await asyncio.sleep(5.0)
        return {"url": url, "content": "late"}

    monkeypatch.setattr(main, "read_web_page", _stalled_read)
    monkeypatch.setattr(research_tools, "_READ_WEB_PAGE_TIMEOUT_S", 0.1)
    res = await research_tools._read_web_page(
        research_tools.ReadWebPageArgs(url="https://example.com/slow"),
        HarnessTurnContext(session_id="s-slow", user_message="read recipe"),
    )
    assert res.get("is_error") is True and "Timed out reading" in res["error"]

    # _backfill_snippets reuses fetch_top_result_page_texts and updates thin snippets (R2-F3)
    thin_rows = [{"url": "https://example.com/fast", "snippet": "tiny"}]
    await search_service._backfill_snippets(thin_rows, top_n=1, min_len=80)
    assert thin_rows[0]["snippet"] == "Fast page content"


@pytest.mark.asyncio
@respx.mock
async def test_fast_llm_json_and_multimodal_json_repair_with_scoped_caches(monkeypatch):
    from app import llm as llm_mod

    monkeypatch.setattr(llm_mod, "_configured_vllm_urls", lambda: ["http://vllm.test:8000"])
    monkeypatch.setattr(llm_mod, "VLLM_URL", "http://vllm.test:8000")
    monkeypatch.setattr(llm_mod, "_fast_model", {"name": None})
    monkeypatch.setattr(llm_mod, "_ENDPOINT_LAST_FAILURE", {})

    respx.get("http://vllm.test:8000/v1/models").mock(
        return_value=httpx.Response(200, json={"data": [{"id": "Local-JSON-Model"}]})
    )
    chat_route = respx.post("http://vllm.test:8000/v1/chat/completions").mock(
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

    mm_data = await llm_mod._fast_multimodal_json([{"type": "text", "text": "judge image"}], max_tokens=120)
    assert mm_data == {"overview": "Line 1\nLine 2", "items": []}
    mm_sent = json.loads(chat_route.calls[-1].request.content)
    assert mm_sent["chat_template_kwargs"] == dict(llm_mod.NO_THINKING)
