"""The in-flight progress channel: what the browser is told while a slow agent
turn is still working.

A research turn takes 30-120s. Everything prism knows about that time — which
tool is running, what it was asked for, how far through the agentic loop it is —
already arrives on the SSE stream; the proxy used to discard nearly all of it,
so the canvas drew a fake asymptotic creep and read as stuck.

The invariants these tests hold down:

1. `tool_call` carries the ARGS, not just the name. "html_notes_web_search" is
   not a progress report; "searching: nvidia q3 earnings" is. The browser has
   always read this field — it was the server that never sent it.
2. Args are SUMMARIZED, never passed through. This frame now rides on every tool
   call, down the same stream as the canvas HTML, and a canvas_add_widget
   `config` runs to several KB.
3. `phase` is a closed vocabulary the client keys off, so a status line can be
   reworded without changing what the canvas shows — and a status carrying NO
   phase (a `thinking` event) leaves the phase where it was rather than bouncing
   the card backwards.
4. Prism's `iteration_progress` becomes a `progress` frame with a real
   denominator. That is the whole point: a bar with a true fraction, instead of
   a timer pretending to be one.
"""
import json
import os

import pytest
from unittest.mock import patch

os.environ.setdefault("DATABASE_URL", "data/test_notes.db")

import app.main as m
from app.main import (_MAX_DETAIL_CHARS, _MAX_RESEARCH_CALLS, _PHASE_COMPOSING,
                      _PHASE_READING, _PHASE_RESEARCHING, _PHASE_ROUTING,
                      _TOOL_PHASES, _phase_for_tool, _summarize_tool_args, app)
from app import database
from fastapi.testclient import TestClient

client = TestClient(app)


# ─── tool arg summarization ────────────────────────────────────────────────

def test_summary_keeps_the_argument_that_says_what_is_happening():
    assert _summarize_tool_args({"query": "nvidia q3 earnings"}) == {
        "query": "nvidia q3 earnings"}
    assert _summarize_tool_args({"url": "https://reuters.com/x"}) == {
        "url": "https://reuters.com/x"}


def test_summary_drops_plumbing():
    """A widget config is the reason this function exists — several KB of HTML
    on a frame that now fires on every single tool call."""
    out = _summarize_tool_args({
        "query": "solar output",
        "widget_id": "data-abc123",
        "config": {"html": "x" * 5000},
        "limit": 6,
    })
    assert out == {"query": "solar output"}


def test_summary_truncates_a_long_value():
    assert len(_summarize_tool_args({"query": "n" * 500})["query"]) == _MAX_DETAIL_CHARS


def test_summary_never_sends_more_than_two_values():
    out = _summarize_tool_args({"query": "a", "url": "b", "topic": "c",
                                "ticker": "d", "location": "e"})
    assert len(out) <= 2


def test_summary_survives_junk():
    """Args come off the wire — whatever prism sent, not a typed model."""
    assert _summarize_tool_args(None) == {}
    assert _summarize_tool_args("not a dict") == {}
    assert _summarize_tool_args([1, 2]) == {}
    assert _summarize_tool_args({"query": None, "url": 42, "topic": "   "}) == {}


# ─── phase derivation ──────────────────────────────────────────────────────

def test_phase_reads_through_the_mcp_prefix():
    assert _phase_for_tool(
        "mcp__lazy-agent-service__html_notes_read_page") == _PHASE_READING
    # The fork serves some tools unprefixed; both forms must key the same.
    assert _phase_for_tool("html_notes_read_page") == _PHASE_READING


def test_canvas_mutators_are_composing():
    for tool in ("canvas_add_widget", "canvas_modify_dom",
                 "create_widget", "update_widget"):
        assert _phase_for_tool(tool) == _PHASE_COMPOSING, tool


def test_unknown_tool_defaults_to_researching():
    """Safe by construction, not merely likely: everything that ISN'T research
    is a mutator, and every mutator is named in the table."""
    assert _phase_for_tool("some_future_tool") == _PHASE_RESEARCHING
    assert _phase_for_tool("") == _PHASE_RESEARCHING
    assert _phase_for_tool(None) == _PHASE_RESEARCHING


def test_search_tools_are_not_miscategorised_as_composing():
    for tool in ("html_notes_web_search", "html_notes_news",
                 "html_notes_stock_history"):
        assert _phase_for_tool(tool) == _PHASE_RESEARCHING, tool


def test_every_mapped_phase_is_in_the_vocabulary():
    """The client renders a label per phase and ignores what it does not know —
    a typo here would silently blank the card's headline."""
    known = {_PHASE_ROUTING, _PHASE_RESEARCHING, _PHASE_READING, _PHASE_COMPOSING}
    assert set(_TOOL_PHASES.values()) <= known

