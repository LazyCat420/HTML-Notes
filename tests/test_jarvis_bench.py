"""Pure (offline) tests for bench/jarvis: SSE timing parser + quality scorer."""
from __future__ import annotations

import json
from html import escape as html_escape

import httpx

from bench.jarvis.run import (
    classify_prompt,
    parse_component_html,
    parse_sse_stream,
    run_prompt,
    score_quality,
    summarize_timings,
)
from app.presentation.sse.formatter import SSEFormatter
from app.widgets.factory import render_data_card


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


def _recipe_markdown_html(markdown: str, links: int = 2) -> str:
    anchors = "".join(
        f'<a href="https://recipes.example/{i}">Reference {i}</a>'
        for i in range(1, links + 1)
    )
    return f"""
    <div id="recipe-1" class="widget-container data-card" data-widget-type="data_card"
         data-widget-title="Recipe">
      <div class="answer-prose"><pre>{html_escape(markdown)}</pre></div>
      <div class="data-card-sources">{anchors}</div>
    </div>
    """


def test_score_recipe_uses_shared_qualified_headings_and_rejects_servings():
    markdown = (
        'DOUGH INGREDIENTS (3 pizzas, 30cm/12")\n'
        "• 500 g bread flour\n"
        "• 2 tsp yeast\n\n"
        "METHOD — DOUGH\n"
        "1. Mix flour and yeast in a large bowl.\n"
        "2. Knead five minutes until smooth.\n"
        "3. Rest the dough until doubled.\n"
    )
    result = score_quality("give me a pizza recipe", _recipe_markdown_html(markdown))
    assert result["passed"] is True
    assert result["metrics"]["recipe"] == {"ingredients": 2, "steps": 3}

    only_serving_info = (
        'DOUGH INGREDIENTS (3 pizzas, 30cm/12")\n\n'
        "METHOD — DOUGH\n"
        "1. Mix flour and yeast in a large bowl.\n"
        "2. Knead five minutes until smooth.\n"
        "3. Rest the dough until doubled.\n"
    )
    missing = score_quality(
        "give me a pizza recipe", _recipe_markdown_html(only_serving_info)
    )
    assert missing["passed"] is False
    assert missing["metrics"]["recipe"]["ingredients"] == 0
    assert not _check(missing, "ingredients")["passed"]


def test_score_recipe_rejects_placeholders_from_shared_validator():
    markdown = (
        "Ingredients:\n"
        "- See source\n"
        "- https://recipes.example/a\n\n"
        "Instructions\n"
        "1. Follow the link.\n"
        "2. See recipe below.\n"
        "3. Visit https://recipes.example/b\n"
    )
    result = score_quality("give me a pizza recipe", _recipe_markdown_html(markdown))
    assert result["passed"] is False
    assert result["metrics"]["recipe"] == {"ingredients": 0, "steps": 0}
    assert not _check(result, "ingredients")["passed"]
    assert not _check(result, "steps")["passed"]


def test_score_recipe_ignores_source_rows_when_ingredients_are_missing():
    card = render_data_card("pizza", {
        "answer": (
            "## Instructions\n"
            "1. Preheat the oven to 450 degrees Fahrenheit.\n"
            "2. Shape the dough on a floured surface.\n"
            "3. Bake the pizza until golden brown."
        ),
        "items": [
            {"title": "Serious Eats Pizza Guide", "url": "https://example.com/1"},
            {"title": "King Arthur Baking Recipe", "url": "https://example.com/2"},
        ],
    })
    result = score_quality("give me a pizza recipe", card)
    assert result["passed"] is False
    assert result["metrics"]["recipe"]["ingredients"] == 0
    assert result["metrics"]["recipe"]["steps"] == 3
    assert not _check(result, "ingredients")["passed"]


def test_score_recipe_counts_rendered_bulleted_instructions_as_steps():
    card = render_data_card("pizza", {
        "answer": (
            "## Ingredients\n"
            "- 2 cups bread flour\n"
            "- 1 cup warm water\n"
            "## Instructions\n"
            "- Mix the dough in a large bowl.\n"
            "- Roll the dough out flat.\n"
            "- Bake the pizza until golden."
        ),
        "items": [
            {"title": "Pizza Guide", "url": "https://example.com/pizza"},
            {"title": "Baking Notes", "url": "https://example.com/baking"},
        ],
    })
    result = score_quality("give me a pizza recipe", card)
    assert result["passed"] is True
    assert result["metrics"]["recipe"] == {"ingredients": 2, "steps": 3}
    assert _check(result, "ingredients")["passed"]
    assert _check(result, "steps")["passed"]


def test_score_recipe_does_not_count_bulleted_instructions_as_ingredients():
    card = render_data_card("pizza", {
        "answer": (
            "## Instructions\n"
            "- Preheat the oven to 450 degrees Fahrenheit.\n"
            "- Shape the dough on a floured surface.\n"
            "- Bake the pizza until golden brown."
        ),
        "items": [
            {"title": "Pizza Guide", "url": "https://example.com/pizza"},
            {"title": "Baking Notes", "url": "https://example.com/baking"},
            {"title": "Oven Tips", "url": "https://example.com/oven"},
        ],
    })
    result = score_quality("give me a pizza recipe", card)
    assert result["passed"] is False
    assert result["metrics"]["recipe"]["ingredients"] == 0
    assert result["metrics"]["recipe"]["steps"] == 3
    assert not _check(result, "ingredients")["passed"]


def _news_html(summary="", links=3, wtype="data_card", stubs=0):
    def url(i):
        if i <= stubs:
            return f"https://news.google.com/rss/articles/CBMi{i}"
        return f"https://news.example/{i}"

    items = "".join(
        f'<li><a href="{url(i)}">Story {i}</a>'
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

    # A card with only story rows/titles and no synthesized prose is not a summary.
    list_only = score_quality("news for the day please", _news_html("", links=8))
    assert list_only["passed"] is False
    assert list_only["metrics"]["summary_chars"] == 0
    assert not _check(list_only, "summary_120")["passed"]
    assert _check(list_only, "links_3")["passed"]


def test_score_news_distinguishes_publisher_links_from_google_stubs():
    long_summary = (
        "Today's top stories cover markets, technology and world events in detail. " * 2
    ).strip()

    mixed_ok = score_quality(
        "news for the day please", _news_html(long_summary, links=4, stubs=1)
    )
    assert mixed_ok["passed"] is True
    assert _check(mixed_ok, "links_3")["passed"]
    assert mixed_ok["metrics"]["publisher_link_count"] == 3
    assert mixed_ok["metrics"]["stub_link_count"] == 1

    partial = score_quality(
        "news for the day please", _news_html(long_summary, links=3, stubs=1)
    )
    assert partial["passed"] is False
    assert not _check(partial, "links_3")["passed"]
    assert partial["metrics"]["publisher_link_count"] == 2
    assert partial["metrics"]["stub_link_count"] == 1

    all_stub = score_quality(
        "news for the day please", _news_html(long_summary, links=3, stubs=3)
    )
    assert all_stub["passed"] is False
    assert not _check(all_stub, "links_3")["passed"]
    assert all_stub["metrics"]["publisher_link_count"] == 0
    assert all_stub["metrics"]["stub_link_count"] == 3


def test_score_news_ignores_prose_citations_hidden_and_unrelated_list_links():
    long_summary = (
        "Today's top stories cover markets, technology and world events in detail. " * 2
    ).strip()
    citations = "".join(
        f'<li><a href="https://news.example/{i}">Citation {i}</a></li>'
        for i in range(1, 4)
    )
    prose_only = f"""
    <div id="news-1" class="widget-container data-card" data-widget-type="data_card"
         data-widget-title="News">
      <div class="answer-prose"><p>{long_summary}</p><ul>{citations}</ul></div>
    </div>
    """
    result = score_quality("news for the day please", prose_only)
    assert not _check(result, "links_3")["passed"]
    assert result["metrics"]["publisher_link_count"] == 0

    hidden_and_unrelated = f"""
    <ul>{citations}</ul>
    <div id="news-1" class="widget-container data-card" data-widget-type="data_card"
         data-widget-title="News">
      <div class="answer-prose"><p>{long_summary}</p></div>
      <ul style="display:none">{citations}</ul>
    </div>
    """
    hidden = score_quality("news for the day please", hidden_and_unrelated)
    assert not _check(hidden, "links_3")["passed"]
    assert hidden["metrics"]["publisher_link_count"] == 0




def test_score_news_rejects_hidden_attributes_and_other_widget_links():
    long_summary = (
        "Today's top stories cover markets, technology and world events in detail. " * 2
    ).strip()
    citations = "".join(
        f'<li><a href="https://news.example/{i}">Citation {i}</a></li>'
        for i in range(1, 4)
    )
    for hidden_block in (
        f"<ul hidden>{citations}</ul>",
        f'</div><div data-widget-type="music"><ul>{citations}</ul></div>',
    ):
        card = f"""
        <div id="news-1" class="widget-container data-card" data-widget-type="data_card"
             data-widget-title="News">
          <div class="answer-prose"><p>{long_summary}</p></div>
          {hidden_block}
        </div>
        """
        result = score_quality("news for the day please", card)
        assert not _check(result, "links_3")["passed"], hidden_block
        assert result["metrics"]["publisher_link_count"] == 0, hidden_block


def test_score_news_does_not_pool_story_links_across_data_card_widgets():
    long_summary = (
        "Today's top stories cover markets, technology and world events in detail. " * 2
    ).strip()
    recipe_links = "".join(
        f'<li><a href="https://recipes.example/{i}">Recipe link {i}</a></li>'
        for i in range(1, 4)
    )
    pooled = f"""
    <div id="news-1" class="widget-container data-card" data-widget-type="data_card"
         data-widget-title="News">
      <div class="answer-prose"><p>{long_summary}</p></div>
    </div>
    <div id="recipe-1" class="widget-container data-card" data-widget-type="data_card"
         data-widget-title="Recipes">
      <ul>{recipe_links}</ul>
    </div>
    """
    parsed = parse_component_html(pooled)
    assert parsed["widget_story_links"] == [
        [],
        [f"https://recipes.example/{i}" for i in range(1, 4)],
    ]
    result = score_quality("news for the day please", pooled)
    assert result["passed"] is False
    assert not _check(result, "links_3")["passed"]
    assert result["metrics"]["publisher_link_count"] == 0

    news_links = "".join(
        f'<li><a href="https://news.example/{i}">Story {i}</a></li>'
        for i in range(1, 4)
    )
    valid = f"""
    <div id="news-1" class="widget-container data-card" data-widget-type="data_card"
         data-widget-title="News">
      <div class="answer-prose"><p>{long_summary}</p></div>
      <ul>{news_links}</ul>
    </div>
    """
    ok = score_quality("news for the day please", valid)
    assert ok["passed"] is True
    assert _check(ok, "links_3")["passed"]
    assert ok["metrics"]["publisher_link_count"] == 3


def _chart_html(points=True, wtype="chart", values=None, labels=None, datasets=None):
    if datasets is None:
        datasets = [{"label": "BTC", "data": values if values is not None else ([1, 2] if points else [])}]
    cfg = {
        "type": "line",
        "data": {
            "labels": labels if labels is not None else (["a", "b"] if points else []),
            "datasets": datasets,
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
    assert ok["metrics"]["chart_data"] is True

    no_data = score_quality("show me a chart of bitcoin price", _chart_html(points=False))
    assert no_data["passed"] is False
    assert not _check(no_data, "chart_has_data")["passed"]
    assert no_data["metrics"]["chart_data"] is False

    text_only = score_quality(
        "show me a chart of bitcoin price",
        '<div id="n" class="widget-container data-card" data-widget-type="data_card">'
        "Bitcoin is at $100k.</div>",
    )
    assert text_only["passed"] is False
    assert not _check(text_only, "chart_widget")["passed"]
    assert text_only["metrics"]["chart_data"] is False


def test_score_chart_requires_usable_numeric_observation_per_dataset():
    all_null = score_quality(
        "show me a chart of bitcoin price",
        _chart_html(values=[None, None], labels=["a", "b"]),
    )
    assert all_null["passed"] is False
    assert not _check(all_null, "chart_has_data")["passed"]
    assert all_null["metrics"]["chart_data"] is False

    gaps_and_zero = score_quality(
        "show me a chart of bitcoin price",
        _chart_html(values=[None, 0, 1.5], labels=["a", "b", "c"]),
    )
    assert gaps_and_zero["passed"] is True
    assert gaps_and_zero["metrics"]["chart_data"] is True

    zero_only = score_quality(
        "show me a chart of bitcoin price",
        _chart_html(values=[0], labels=["a"]),
    )
    assert zero_only["passed"] is True
    assert zero_only["metrics"]["chart_data"] is True

    mixed_datasets = score_quality(
        "show me a chart of bitcoin price",
        _chart_html(
            labels=["a", "b"],
            datasets=[{"label": "BTC", "data": [1, 2]}, {"label": "ETH", "data": [None, None]}],
        ),
    )
    assert mixed_datasets["passed"] is False
    assert mixed_datasets["metrics"]["chart_data"] is False

    legacy_null = score_quality(
        "show me a chart of bitcoin price",
        '<div id="chart-2" class="widget-container chart-widget" data-widget-type="chart">'
        '<pre style="display:none"><code class="language-chart">'
        f'{json.dumps({"labels": ["a", "b"], "values": [None, None]})}</code></pre></div>',
    )
    assert legacy_null["passed"] is False
    assert legacy_null["metrics"]["chart_data"] is False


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
    assert result["metrics"]["chart_data"] is True

    legacy = (
        '<div id="crypto-legacy" class="glass-card" '
        f'x-data="cryptoCardWidget({escaped})"></div>'
    )
    legacy_result = score_quality("show me a chart of bitcoin price", legacy)
    assert legacy_result["passed"] is True
    assert _check(legacy_result, "chart_widget")["passed"]
    assert _check(legacy_result, "chart_has_data")["passed"]
    assert legacy_result["metrics"]["chart_data"] is True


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


def test_score_unknown_prompt_never_passes():
    empty = score_quality("what time is it")
    assert empty["kind"] == "other"
    assert empty["passed"] is False
    assert empty["checks"]
    assert not _check(empty, "known_prompt")["passed"]

    valid_looking = score_quality("what time is it", _recipe_html())
    assert valid_looking["kind"] == "other"
    assert valid_looking["passed"] is False
    assert not _check(valid_looking, "known_prompt")["passed"]


def _sse_body(events):
    return "".join(SSEFormatter.format_event(ev) for ev in events)


def _mock_client(body=None, status=200):
    def handler(request):
        return httpx.Response(
            status,
            content=(body or "").encode("utf-8"),
            headers={"content-type": "text/event-stream"},
        )

    return httpx.Client(transport=httpx.MockTransport(handler))


def test_run_prompt_accepts_fast_path_events_and_never_invents_hydration():
    body = _sse_body([
        {"type": "debug", "path": "jarvis-skill"},
        {"type": "status", "phase": "routing", "message": "preparing recipe…"},
        {"type": "component", "content": _recipe_html()},
        {"type": "chunk", "content": "Pizza recipe ready."},
        {"type": "done"},
    ])
    with _mock_client(body) as client:
        result = run_prompt("http://bench.test", "give me a pizza recipe", client=client)
    assert result["http_status"] == 200
    assert result["error"] is None
    assert result["quality"]["passed"] is True
    assert result["timings"]["hydration_render_ms"] is None
    assert result["timings"]["compose_ms"] is not None


def test_run_prompt_records_sse_error_on_http_200():
    body = _sse_body([
        {"type": "error", "code": "LLM_UNAVAILABLE", "message": "Local LLM unavailable"},
        {"type": "done"},
    ])
    with _mock_client(body) as client:
        result = run_prompt("http://bench.test", "give me a pizza recipe", client=client)
    assert result["http_status"] == 200
    assert "LLM_UNAVAILABLE" in (result["error"] or "")
    assert "Local LLM unavailable" in (result["error"] or "")
    assert result["quality"]["passed"] is False


def test_run_prompt_requires_done_and_handles_empty_or_unreachable_stream():
    partial = _sse_body([
        {"type": "debug", "path": "jarvis-skill"},
        {"type": "status", "phase": "routing"},
        {"type": "component", "content": _recipe_html()},
    ])
    with _mock_client(partial) as client:
        missing_done = run_prompt(
            "http://bench.test", "give me a pizza recipe", client=client
        )
    assert missing_done["http_status"] == 200
    assert "done" in (missing_done["error"] or "").lower()
    assert missing_done["quality"]["passed"] is False

    with _mock_client("") as client:
        empty = run_prompt("http://bench.test", "news for the day please", client=client)
    assert empty["http_status"] == 200
    assert "done" in (empty["error"] or "").lower()
    assert empty["event_count"] == 0
    assert empty["timings"]["first_event_ms"] is None
    assert empty["timings"]["compose_ms"] is None

    def refuse(request):
        raise httpx.ConnectError("connection refused")

    with httpx.Client(transport=httpx.MockTransport(refuse)) as client:
        unreachable = run_prompt(
            "http://bench.test", "news for the day please", client=client
        )
    assert unreachable["error"].startswith("request failed:")
    assert unreachable["event_count"] == 0
    assert unreachable["quality"]["passed"] is False
