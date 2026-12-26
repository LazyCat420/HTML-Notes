"""Pure (offline) parsing and timing tests for bench/jarvis."""
from __future__ import annotations

import json
from html import escape as html_escape

from bench.jarvis.run import (
    classify_prompt,
    parse_component_html,
    parse_sse_stream,
    summarize_timings,
)


def test_classify_standard_prompts():
    assert classify_prompt("give me a pizza recipe") == "recipe"
    assert classify_prompt("give me a chicken pot pie recipe") == "recipe"
    assert classify_prompt("how to make chicken pot pie") == "recipe"
    assert classify_prompt("news for the day please") == "news"
    assert classify_prompt("business news") == "news"
    assert classify_prompt("what happened in the news today") == "news"
    assert classify_prompt("show me a chart of bitcoin price") == "chart"
    assert classify_prompt("what is the price of bitcoin") == "chart"
    assert classify_prompt("what is the price of NVDA") == "chart"
    assert classify_prompt("play some jazz") == "music"
    assert classify_prompt("put on rock") == "music"
    assert classify_prompt("what time is it") == "other"
    assert classify_prompt("what is the price of milk") == "other"
    assert classify_prompt("stock news for the day please") == "other"


def test_classify_supported_matrix_and_rejects_non_skill_prompts():
    supported = {
        "top news today": "news",
        "latest news": "news",
        "top stories": "news",
        "what happened in the news about technology": "news",
        "make me a pizza recipe": "recipe",
        "show me a chart of ethereum": "chart",
        "chart of chainlink": "chart",
        "chart of SOL": "chart",
        "chart of LINK": "chart",
        "COIN stock price": "chart",
        "play liked songs": "music",
        "play my workout playlist": "music",
        "play playlist workout": "music",
        "play flow-state": "music",
        "play local jazz": "music",
    }
    for prompt, expected in supported.items():
        assert classify_prompt(prompt) == expected, prompt
    for prompt in [
        "good morning",
        "find me a video",
        "make this recipe gluten-free",
        "edit the bitcoin chart colors",
        "restyle this chart",
        "chart bitcoin and play jazz",
        "chart of my expenses",
        "chart of GDP",
        "chart of coin",
        "chart of link",
        "chart of sol",
        "play playlist",
        "play radio",
        "play music",
        "play smart mix",
    ]:
        assert classify_prompt(prompt) == "other", prompt


def test_classify_prompt_delegates_to_shared_intent_bucket():
    from app.jarvis_intent import classify_prompt_bucket

    for prompt in (
        "make me a pizza recipe",
        "top stories",
        "news for the day please",
        "play some jazz",
        "show me a chart of bitcoin price",
        "what time is it",
    ):
        assert classify_prompt(prompt) == classify_prompt_bucket(prompt), prompt


def test_parse_sse_stream_filters_noise_and_stamps_timestamps():
    timed = [
        (10.0, ""),
        (10.1, ": keep-alive comment"),
        (10.2, "event: message"),
        (10.3, 'data: {"type": "debug", "path": "agent"}'),
        (10.4, "data: not-json"),
        (10.5, 'data: {"type": "status", "message": "thinking"}'),
        (10.6, "data: [1, 2, 3]"),
        (10.7, "data: [DONE]"),
        (10.8, '  data: {"type": "done"}  '),
    ]
    events = parse_sse_stream(timed)
    assert [e["type"] for e in events] == ["debug", "status", "done"]
    assert events[0]["t"] == 10.3
    assert events[1]["t"] == 10.5
    assert events[2]["t"] == 10.8
    assert events[0]["path"] == "agent"


def test_summarize_timings_full_tool_turn():
    t0 = 100.0
    events = [
        {"type": "debug", "t": t0 + 0.05},
        {"type": "status", "phase": "routing", "t": t0 + 0.06},
        {"type": "tool_call", "tool": "web_search", "t": t0 + 0.30},
        {"type": "status", "phase": "tool", "t": t0 + 0.301},
        {"type": "component", "t": t0 + 0.90},
        {"type": "status", "phase": "composing", "t": t0 + 0.95},
        {"type": "chunk", "t": t0 + 1.50},
        {"type": "chunk", "t": t0 + 1.60},
        {"type": "done", "t": t0 + 1.70},
    ]
    t = summarize_timings(events, t0, t_end=t0 + 1.72)
    assert t["first_event_ms"] == 50.0
    assert t["first_tool_call_ms"] == 300.0
    assert t["first_component_ms"] == 900.0
    assert t["first_chunk_ms"] == 1500.0
    assert t["done_ms"] == 1700.0
    assert t["total_ms"] == 1720.0
    assert t["planning_ms"] == 300.0
    assert t["tool_exec_ms"] == 600.0
    assert t["hydration_render_ms"] is None
    assert t["compose_ms"] == 550.0
    assert t["stream_ms"] == 200.0


def test_summarize_timings_direct_answer_without_tools():
    t0 = 50.0
    events = [
        {"type": "status", "phase": "routing", "t": t0 + 0.1},
        {"type": "component", "t": t0 + 0.8},
        {"type": "status", "phase": "composing", "t": t0 + 0.85},
        {"type": "chunk", "t": t0 + 1.2},
        {"type": "done", "t": t0 + 1.3},
    ]
    t = summarize_timings(events, t0, t_end=t0 + 1.31)
    assert t["planning_ms"] == 800.0
    assert t["tool_exec_ms"] is None
    assert t["hydration_render_ms"] is None
    assert t["compose_ms"] == 350.0
    assert t["first_chunk_ms"] == 1200.0
    assert t["total_ms"] == 1310.0


def test_summarize_timings_empty_events_are_unavailable_not_fatal():
    empty = summarize_timings([], 10.0)
    assert all(value is None for value in empty.values())
    elapsed = summarize_timings([], 10.0, t_end=10.5)
    assert elapsed["total_ms"] == 500.0
    assert elapsed["planning_ms"] is None
    assert elapsed["compose_ms"] is None
    assert elapsed["hydration_render_ms"] is None


def test_summarize_timings_fast_path_reports_only_observable_phases():
    t0 = 10.0
    events = [
        {"type": "debug", "path": "jarvis-skill", "t": t0 + 0.01},
        {"type": "status", "phase": "routing", "t": t0 + 0.02},
        {"type": "component", "t": t0 + 0.50},
        {"type": "chunk", "t": t0 + 0.70},
        {"type": "done", "t": t0 + 0.75},
    ]
    t = summarize_timings(events, t0, t_end=t0 + 0.76)
    assert t["planning_ms"] == 500.0
    assert t["first_component_ms"] == 500.0
    assert t["hydration_render_ms"] is None
    assert t["compose_ms"] == 200.0
    assert t["stream_ms"] == 50.0
    assert t["total_ms"] == 760.0


def test_summarize_timings_uses_explicit_rendering_status():
    t0 = 20.0
    events = [
        {"type": "status", "phase": "routing", "t": t0 + 0.1},
        {"type": "status", "phase": "rendering", "t": t0 + 0.8},
        {"type": "component", "t": t0 + 0.9},
        {"type": "status", "phase": "composing", "t": t0 + 0.95},
        {"type": "chunk", "t": t0 + 1.2},
        {"type": "done", "t": t0 + 1.3},
    ]
    t = summarize_timings(events, t0, t_end=t0 + 1.31)
    assert t["hydration_render_ms"] == 100.0
    assert t["compose_ms"] == 250.0
    assert t["stream_ms"] == 100.0


def test_summarize_timings_charges_each_tool_batch_once():
    t0 = 0.0
    events = [
        {"type": "chunk", "t": 1.0},
        {"type": "tool_call", "tool": "web_search", "t": 2.0},
        {"type": "status", "phase": "composing", "t": 3.0},
        {"type": "tool_call", "tool": "web_search", "t": 4.0},
        {"type": "status", "phase": "composing", "t": 9.0},
        {"type": "chunk", "t": 10.0},
        {"type": "done", "t": 11.0},
    ]
    t = summarize_timings(events, t0)
    assert t["planning_ms"] == 1000.0
    assert t["first_chunk_ms"] == 1000.0
    assert t["first_tool_call_ms"] == 2000.0
    assert t["tool_exec_ms"] == 6000.0
    assert t["compose_ms"] == 2000.0
    assert t["stream_ms"] == 1000.0
    assert t["total_ms"] == 11000.0


def test_summarize_timings_failed_tool_batch_not_charged_to_compose():
    t0 = 0.0
    events = [
        {"type": "tool_call", "tool": "web_search", "t": 1.0},
        {"type": "error", "message": "tool failed", "t": 5.0},
        {"type": "done", "t": 5.0},
    ]
    t = summarize_timings(events, t0)
    assert t["tool_exec_ms"] == 4000.0
    assert t["compose_ms"] is None
    assert t["stream_ms"] is None


def test_summarize_timings_chunk_before_tool_uses_earliest_planning_marker():
    t0 = 100.0
    events = [
        {"type": "status", "phase": "routing", "t": t0 + 0.1},
        {"type": "chunk", "t": t0 + 0.2},
        {"type": "tool_call", "tool": "web_search", "t": t0 + 0.5},
        {"type": "status", "phase": "composing", "t": t0 + 0.9},
        {"type": "chunk", "t": t0 + 1.2},
        {"type": "done", "t": t0 + 1.3},
    ]
    t = summarize_timings(events, t0)
    assert t["planning_ms"] == 200.0
    assert t["first_chunk_ms"] == 200.0
    assert t["first_tool_call_ms"] == 500.0
    assert t["tool_exec_ms"] == 400.0
    assert t["compose_ms"] == 300.0
    assert t["stream_ms"] == 100.0

    error_first = summarize_timings(
        [{"type": "error", "t": t0 + 0.1}, {"type": "done", "t": t0 + 0.5}], t0
    )
    assert error_first["planning_ms"] == 100.0


def test_parse_component_html_extracts_widgets_links_prose_and_chart():
    chart_cfg = {
        "type": "line",
        "data": {"labels": ["a", "b"], "datasets": [{"label": "BTC", "data": [1, 2]}]},
    }
    html = f"""
    <div id="recipe-1" class="widget-container data-card" data-widget-type="data_card"
         data-widget-title="Pizza Recipe">
      <div class="answer-prose"><h4>Ingredients</h4><ul><li>Flour</li></ul><p>Yum</p></div>
      <a href="https://example.com/a">A</a>
    </div>
    <div id="chart-1" class="widget-container chart-widget" data-widget-type="chart"
         data-widget-title="Bitcoin">
      <pre class="chart-config-block" style="display:none"><code class="language-chart">{json.dumps(chart_cfg)}</code></pre>
      <a href="https://example.com/a">dup</a>
      <a href="https://example.com/b">B</a>
    </div>
    """
    parsed = parse_component_html(html)
    assert parsed["widgets"] == [
        {"id": "recipe-1", "type": "data_card", "title": "Pizza Recipe"},
        {"id": "chart-1", "type": "chart", "title": "Bitcoin"},
    ]
    assert parsed["links"] == ["https://example.com/a", "https://example.com/b"]
    assert "Ingredients" in parsed["answer_prose"]
    assert "Yum" in parsed["answer_prose"]
    assert len(parsed["chart_configs"]) == 1
    assert '"datasets"' in parsed["chart_configs"][0]
    assert parsed["unordered_items"] == ["Flour"]
    assert "Ingredients" in parsed["text"]
    assert "Flour" in parsed["text"]
    assert '"datasets"' not in parsed["text"]


def test_parse_component_html_uses_shared_classifier_for_legacy_xdata():
    snapshot = {"labels": ["a", "b"], "values": [1, 2]}
    escaped = html_escape(json.dumps(snapshot))
    html = f"""
    <div id="crypto-legacy" class="glass-card"
         x-data="cryptoCardWidget({escaped})"></div>
    <div id="stock-legacy" class="widget-container"
         x-data="stockCardWidget({escaped})"></div>
    <div id="class-normalized" class="GLASS-CARD CRYPTO-CARD"></div>
    """
    parsed = parse_component_html(html)
    assert [w["type"] for w in parsed["widgets"]] == [
        "crypto_card", "stock_card", "crypto_card",
    ]


def test_score_chart_accepts_flat_legacy_configs_and_rejects_malformed_series():
    import json
    from bench.jarvis.core import score_quality

    def score(cfg):
        return score_quality(
            "show me a chart of bitcoin price",
            '<div id="chart-legacy" class="widget-container chart-widget" '
            'data-widget-type="chart"><pre style="display:none"><code '
            f'class="language-chart">{json.dumps(cfg)}</code></pre></div>',
        )

    for cfg in (
        {"labels": ["a", "b"], "values": [1, 2]},
        {"chart": {"labels": ["a"], "values": [0]}},
        {"data": {"labels": ["a"], "datasets": [{"data": [1]}]}},
    ):
        valid = score(cfg)
        assert valid["passed"] is True, cfg
        assert valid["metrics"]["chart_data"] is True

    for cfg in (
        {"labels": [], "values": [1, 2]},
        {"labels": ["a"], "values": ["$50K", None]},
        {"labels": ["a"], "values": [True]},
        {"chart": {"labels": ["a", "b"], "values": [None, None]}},
    ):
        malformed = score(cfg)
        assert malformed["passed"] is False, cfg
        assert malformed["metrics"]["chart_data"] is False
