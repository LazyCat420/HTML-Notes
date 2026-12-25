"""Pure (offline) tests for bench/jarvis: SSE timing parser + quality scorer."""
from __future__ import annotations

import json
from html import escape as html_escape

from bench.jarvis.run import (
    classify_prompt,
    parse_component_html,
    parse_sse_stream,
    score_quality,
    summarize_timings,
)


def test_classify_standard_prompts():
    assert classify_prompt("give me a pizza recipe") == "recipe"
    assert classify_prompt("give me a chicken pot pie recipe") == "recipe"
    assert classify_prompt("news for the day please") == "news"
    assert classify_prompt("show me a chart of bitcoin price") == "chart"
    assert classify_prompt("play some jazz") == "music"
    assert classify_prompt("what time is it") == "other"


def test_parse_sse_stream_filters_noise_and_stamps_timestamps():
    timed = [
        (10.0, ""),
        (10.1, ": keep-alive comment"),
        (10.2, "event: message"),
        (10.3, 'data: {"type": "debug", "path": "agent"}'),
        (10.4, "data: not-json"),
        (10.5, 'data: {"type": "status", "message": "thinking"}'),
        (10.6, 'data: [1, 2, 3]'),
    ]
    events = parse_sse_stream(timed)
    assert [e["type"] for e in events] == ["debug", "status"]
    assert events[0]["t"] == 10.3
    assert events[1]["t"] == 10.5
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
    assert t["hydration_render_ms"] == 50.0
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
    assert t["hydration_render_ms"] == 50.0
    assert t["compose_ms"] == 350.0
    assert t["first_chunk_ms"] == 1200.0
    assert t["total_ms"] == 1310.0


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


def _recipe_html(ingredients=4, steps=4, links=2, step_heading="Instructions"):
    ing = "".join(f"<li>{i} cups ingredient number {i}</li>" for i in range(1, ingredients + 1))
    stp = "".join(
        f"<li>Step {i}: cook the mixture thoroughly for {i} minutes.</li>"
        for i in range(1, steps + 1)
    )
    anchors = "".join(
        f'<a href="https://recipes.example/{i}">Reference {i}</a>' for i in range(1, links + 1)
    )
    heading = f"<h4>{step_heading}</h4>" if step_heading else ""
    return f"""
    <div id="recipe-1" class="widget-container data-card" data-widget-type="data_card"
         data-widget-title="Recipe">
      <div class="answer-prose"><h4>Ingredients</h4><ul>{ing}</ul>{heading}<ol>{stp}</ol></div>
      <div class="data-card-sources">{anchors}</div>
    </div>
    """


def _check(result, name):
    return next(c for c in result["checks"] if c["name"] == name)


def test_score_recipe_pass_and_failures():
    ok = score_quality("give me a pizza recipe", _recipe_html())
    assert ok["passed"] is True
    assert ok["kind"] == "recipe"
    assert _check(ok, "ingredients")["passed"]
    assert _check(ok, "steps")["passed"]
    assert _check(ok, "reference_links")["passed"]
    assert ok["metrics"]["recipe"] == {"ingredients": 4, "steps": 4}

    few_steps = score_quality("give me a pizza recipe", _recipe_html(steps=2))
    assert few_steps["passed"] is False
    assert not _check(few_steps, "steps")["passed"]

    few_links = score_quality("give me a chicken pot pie recipe", _recipe_html(links=1))
    assert few_links["passed"] is False
    assert not _check(few_links, "reference_links")["passed"]


def test_score_recipe_falls_back_to_ordered_list_without_step_heading():
    result = score_quality(
        "give me a chicken pot pie recipe",
        _recipe_html(step_heading=""),
    )
    assert result["passed"] is True
    assert result["metrics"]["recipe"]["steps"] == 4


def _news_html(summary="", links=3, wtype="data_card"):
    items = "".join(
        f'<li><a href="https://news.example/{i}">Story {i}</a>'
        f"<p>Details for story {i}.</p></li>"
        for i in range(1, links + 1)
    )
    answer = f'<div class="answer-prose"><p>{summary}</p></div>' if summary else ""
    return f"""
    <div id="news-1" class="widget-container data-card" data-widget-type="{wtype}"
         data-widget-title="News">
      {answer}<ul>{items}</ul>
    </div>
    """


def test_score_news_pass_and_failures():
    long_summary = (
        "Today's top stories cover markets, technology and world events in detail. " * 2
    ).strip()
    ok = score_quality("news for the day please", _news_html(long_summary, links=3))
    assert ok["passed"] is True
    assert _check(ok, "summary_120")["passed"]
    assert _check(ok, "links_3")["passed"]
    assert _check(ok, "data_card_widget")["passed"]

    short = score_quality("news for the day please", _news_html("Too short.", links=3))
    assert short["passed"] is False
    assert not _check(short, "summary_120")["passed"]

    few_links = score_quality("news for the day please", _news_html(long_summary, links=2))
    assert few_links["passed"] is False
    assert not _check(few_links, "links_3")["passed"]

    wrong_card = score_quality(
        "news for the day please", _news_html(long_summary, links=3, wtype="chart")
    )
    assert wrong_card["passed"] is False
    assert not _check(wrong_card, "data_card_widget")["passed"]

    # Chat summary alone is acceptable when the card answer block is empty.
    chat_only = score_quality("news for the day please", _news_html("", links=3), chat_text=long_summary)
    assert chat_only["passed"] is True


def _chart_html(points=True, wtype="chart"):
    cfg = {
        "type": "line",
        "data": {
            "labels": ["a", "b"] if points else [],
            "datasets": [{"label": "BTC", "data": [1, 2] if points else []}],
        },
    }
    return f"""
    <div id="chart-1" class="widget-container chart-widget" data-widget-type="{wtype}"
         data-widget-title="Bitcoin">
      <pre class="chart-config-block" style="display:none"><code class="language-chart">{json.dumps(cfg)}</code></pre>
    </div>
    """


def test_score_chart_requires_widget_with_data():
    ok = score_quality("show me a chart of bitcoin price", _chart_html(points=True))
    assert ok["passed"] is True
    assert _check(ok, "chart_widget")["passed"]
    assert _check(ok, "chart_has_data")["passed"]

    no_data = score_quality("show me a chart of bitcoin price", _chart_html(points=False))
    assert no_data["passed"] is False
    assert not _check(no_data, "chart_has_data")["passed"]

    text_only = score_quality(
        "show me a chart of bitcoin price",
        '<div id="n" class="widget-container data-card" data-widget-type="data_card">'
        "Bitcoin is at $100k.</div>",
    )
    assert text_only["passed"] is False
    assert not _check(text_only, "chart_widget")["passed"]


def test_score_chart_accepts_html_escaped_crypto_card_x_data():
    snapshot = {"labels": ["a", "b"], "values": [1, 2]}
    escaped = html_escape(json.dumps(snapshot))
    card = (
        '<div id="crypto-1" class="widget-container crypto-widget" data-widget-type="crypto_card" '
        f'x-data="cryptoCardWidget({escaped})"></div>'
    )
    result = score_quality("show me a chart of bitcoin price", card)
    assert result["passed"] is True
    assert _check(result, "chart_widget")["passed"]
    assert _check(result, "chart_has_data")["passed"]


def test_score_music_requires_mini_music_player():
    player = (
        '<div id="music-1" class="widget-container" data-widget-type="mini_music_player"'
        ' data-widget-title="Jazz"></div>'
    )
    ok = score_quality("play some jazz", player)
    assert ok["passed"] is True
    assert _check(ok, "mini_music_player_widget")["passed"]

    wrong = (
        '<div id="n" class="widget-container data-card" data-widget-type="data_card">'
        "Jazz is great.</div>"
    )
    bad = score_quality("play some jazz", wrong)
    assert bad["passed"] is False
    assert not _check(bad, "mini_music_player_widget")["passed"]
