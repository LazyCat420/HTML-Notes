"""Pure (offline) quality-scoring and suite runner tests for bench/jarvis."""
from __future__ import annotations

import json
from html import escape as html_escape

import httpx

from bench.jarvis.run import (
    FULL_SUITE,
    SWEET_SUITE,
    get_suite,
    run_case,
    run_prompt,
    score_quality,
)
from app.presentation.sse.formatter import SSEFormatter
from app.widgets.factory import render_data_card, render_versus_card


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


def test_score_recipe_tips_and_notes_do_not_count_as_steps():
    explicit = (
        '<div class="answer-prose"><h4>Ingredients</h4><ul><li>Flour</li><li>Salt</li></ul>'
        "<h4>Steps</h4><ol><li>Mix everything together</li></ol>"
        "<h4>Tips</h4><ol><li>Use fresh yeast</li><li>Use good flour</li></ol></div>"
        '<a href="https://a.example">A</a><a href="https://b.example">B</a>'
    )
    result = score_quality("give me a pizza recipe", explicit)
    assert result["passed"] is False
    assert result["metrics"]["recipe"]["steps"] == 0
    assert not _check(result, "steps")["passed"]

    headingless = (
        '<div class="answer-prose"><h4>Ingredients</h4>'
        "<ul><li>2 cups flour</li><li>1 cup water</li></ul>"
        "<ol><li>Mix the flour and water thoroughly.</li>"
        "<li>Knead the dough until smooth.</li>"
        "<li>Bake until golden brown.</li></ol>"
        "<h4>Notes</h4><ol><li>Use fresh yeast always.</li>"
        "<li>Use good flour only.</li></ol></div>"
        '<a href="https://a.example">A</a><a href="https://b.example">B</a>'
    )
    boundary = score_quality("give me a pizza recipe", headingless)
    assert boundary["metrics"]["recipe"] == {"ingredients": 2, "steps": 3}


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


def test_score_recipe_enforces_bake_completeness_and_measurements():
    missing_oven = (
        "Ingredients:\n"
        "- 2 cups bread flour\n"
        "- 1 cup warm water\n\n"
        "Instructions:\n"
        "1. Mix flour and water in a bowl.\n"
        "2. Knead the dough until smooth.\n"
        "3. Bake the pizza until golden brown.\n"
    )
    bad_bake = score_quality("give me a pizza recipe", _recipe_markdown_html(missing_oven))
    assert bad_bake["passed"] is False
    assert not _check(bad_bake, "bake_complete")["passed"]

    no_measurements = (
        "Ingredients:\n"
        "- bread flour\n"
        "- warm water\n"
        "- olive oil\n\n"
        "Instructions:\n"
        "1. Mix flour and water in a bowl.\n"
        "2. Knead the dough until smooth.\n"
        "3. Simmer the sauce for 10 minutes.\n"
    )
    bad_qty = score_quality("give me a pizza recipe", _recipe_markdown_html(no_measurements))
    assert bad_qty["passed"] is False
    assert not _check(bad_qty, "ingredient_measurements")["passed"]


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
            "3. Bake the pizza at 450°F for 12 minutes until golden brown."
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
            "- Bake the pizza at 450°F for 12 minutes until golden."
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
            "- Bake the pizza at 450°F for 12 minutes until golden brown."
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


def test_score_recipe_reference_links_require_visible_selected_widget_links():
    base = _recipe_html(links=0)
    anchors = (
        '<a href="https://a.example">A</a><a href="https://b.example">B</a>'
    )
    variants = [
        base + f"<div hidden>{anchors}</div>",
        base.replace("</ol></div>", f"</ol>{anchors}</div>"),
        base + f'<div id="news-1" class="widget-container data-card" '
        f'data-widget-type="data_card" data-widget-title="News">{anchors}</div>',
    ]
    for card in variants:
        result = score_quality("give me a pizza recipe", card)
        assert result["passed"] is False
        assert not _check(result, "reference_links")["passed"]


def _news_html(summary: str, stories: list[tuple[str, str]]) -> str:
    rows = "".join(f'<li><a href="{url}">{title}</a></li>' for title, url in stories)
    return (
        '<div id="news-1" class="widget-container data-card" data-widget-type="data_card"'
        ' data-widget-title="Top News">'
        f'<div class="answer-prose"><p>{summary}</p></div>'
        f"<ul>{rows}</ul></div>"
    )


def test_score_news_rejects_stubs_diagnostic_refusals_and_shopping_listicles():
    summary = (
        "Global markets steadied today as central banks signaled patience on rate cuts, "
        "while semiconductor earnings beat consensus across cloud and AI infrastructure."
    )
    clean_stories = [
        ("Fed signals patience on rate cuts", "https://reuters.com/fed"),
        ("Chipmakers beat revenue forecasts", "https://bloomberg.com/chips"),
        ("Energy stocks rally on supply data", "https://wsj.com/energy"),
    ]
    ok = score_quality("news for the day please", _news_html(summary, clean_stories))
    assert ok["passed"] is True
    assert _check(ok, "no_stub_links")["passed"]
    assert _check(ok, "no_diagnostic_refusal")["passed"]
    assert _check(ok, "no_shopping_listicle")["passed"]

    with_stub = clean_stories + [("Redirect story", "https://news.google.com/rss/articles/abc")]
    bad_stub = score_quality("news for the day please", _news_html(summary, with_stub))
    assert bad_stub["passed"] is False
    assert not _check(bad_stub, "no_stub_links")["passed"]

    diag = (
        "The provided text does not contain a coherent news article to summarize, "
        "so no factual summary can be derived from the source material."
    )
    bad_diag = score_quality("news for the day please", _news_html(diag, clean_stories))
    assert bad_diag["passed"] is False
    assert not _check(bad_diag, "no_diagnostic_refusal")["passed"]

    with_deals = clean_stories + [
        ("7 of the best 2026 watches priced between US$1,000 - US$5,000", "https://example.com/w"),
    ]
    bad_deals = score_quality("news for the day please", _news_html(summary, with_deals))
    assert bad_deals["passed"] is False
    assert not _check(bad_deals, "no_shopping_listicle")["passed"]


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

    gaps_and_zero = score_quality(
        "show me a chart of bitcoin price",
        _chart_html(values=[None, 0, 1.5], labels=["a", "b", "c"]),
    )
    assert gaps_and_zero["passed"] is True

    zero_only = score_quality(
        "show me a chart of bitcoin price",
        _chart_html(values=[0], labels=["a"]),
    )
    assert zero_only["passed"] is True

    mixed_datasets = score_quality(
        "show me a chart of bitcoin price",
        _chart_html(
            labels=["a", "b"],
            datasets=[{"label": "BTC", "data": [1, 2]}, {"label": "ETH", "data": [None, None]}],
        ),
    )
    assert mixed_datasets["passed"] is False

    legacy_null = score_quality(
        "show me a chart of bitcoin price",
        '<div id="chart-2" class="widget-container chart-widget" data-widget-type="chart">'
        '<pre style="display:none"><code class="language-chart">'
        f'{json.dumps({"labels": ["a", "b"], "values": [None, None]})}</code></pre></div>',
    )
    assert legacy_null["passed"] is False


def test_score_chart_finance_snapshot_and_legacy_configs():
    bad_json = json.dumps({"labels": ["Dec"], "values": ["$50K"]})
    unrelated = (
        '<div class="widget-container data-card" data-widget-type="data_card">'
        '{"labels": ["x"], "values": [1, 2]}</div>'
    )
    bad_card = (
        '<div id="crypto-1" class="crypto-card" '
        f"x-data='cryptoCardWidget({bad_json})'></div>{unrelated}"
    )
    assert score_quality("show me a chart of bitcoin price", bad_card)["passed"] is False

    good_json = json.dumps({"labels": ["Dec"], "values": [50000]})
    good_card = (
        '<div id="crypto-1" class="widget-container crypto-widget" '
        'data-widget-type="crypto_card" '
        f"x-data='cryptoCardWidget({good_json})'></div>"
    )
    assert score_quality("show me a chart of bitcoin price", good_card)["passed"] is True

    stock_json = json.dumps({"labels": ["Jan", "Feb"], "values": [10.5, None]})
    stock_card = (
        '<div id="stock-1" class="widget-container stock-card" '
        'data-widget-type="stock_card" '
        f"data-hn-config='{stock_json}'></div>"
    )
    assert score_quality("show me a chart of NVDA", stock_card)["passed"] is True

    escaped = html_escape(json.dumps({"labels": ["a", "b"], "values": [1, 2]}))
    legacy = f'<div id="crypto-legacy" class="glass-card" x-data="cryptoCardWidget({escaped})"></div>'
    assert score_quality("show me a chart of bitcoin price", legacy)["passed"] is True


def test_score_music_requires_mini_music_player_and_payload():
    jazz_cfg = html_escape(json.dumps({"genre": "jazz", "autoplay": True, "tracks": [{"path": "/music/jazz.mp3", "isYoutube": False}]}))
    player = (
        f'<div id="music-1" class="widget-container" data-widget-type="mini_music_player"'
        f' data-widget-title="Jazz" data-hn-config="{jazz_cfg}"></div>'
    )
    ok = score_quality("play some jazz", player)
    assert ok["passed"] is True
    assert _check(ok, "mini_music_player_widget")["passed"]
    assert _check(ok, "music_payload")["passed"]

    title_only = (
        '<div id="music-title-only" class="widget-container" data-widget-type="mini_music_player"'
        ' data-widget-title="Jazz"></div>'
    )
    bad_title_only = score_quality("play some jazz", title_only)
    assert bad_title_only["passed"] is False
    assert not _check(bad_title_only, "music_payload")["passed"]

    empty_cfg = html_escape(json.dumps({"genre": "", "tracks": []}))
    empty_player = (
        f'<div id="music-2" class="widget-container" data-widget-type="mini_music_player" '
        f'data-hn-config="{empty_cfg}"></div>'
    )
    bad_payload = score_quality("play some jazz", empty_player)
    assert bad_payload["passed"] is False
    assert not _check(bad_payload, "music_payload")["passed"]

    wrong = (
        '<div id="n" class="widget-container data-card" data-widget-type="data_card">'
        "Jazz is great.</div>"
    )
    bad = score_quality("play some jazz", wrong)
    assert bad["passed"] is False
    assert not _check(bad, "mini_music_player_widget")["passed"]


def test_score_universal_gates_and_decoupled_expected_kind():
    leak = score_quality(
        "any news on NVDA stock today?",
        "",
        'to=functions.web_search (commentary) code:\n{"query":"NVDA news"}',
        expected_kind="news",
    )
    assert leak["passed"] is False
    assert not _check(leak, "no_tool_leak")["passed"]

    degen = score_quality("give me a pizza recipe", _recipe_html(), chat_text="continue")
    assert degen["passed"] is False
    assert not _check(degen, "no_degenerate_reply")["passed"]

    trunc = score_quality(
        "give me a pizza recipe",
        _recipe_html(),
        chat_text="Here is a classic pizza recipe and a…",
    )
    assert trunc["passed"] is False
    assert not _check(trunc, "no_truncated_clause")["passed"]

    bare_stock = (
        '<div id="s1" class="widget-container stock-card" data-widget-type="stock_card" '
        f"data-hn-config='{json.dumps({'labels': ['10:00'], 'values': [120.0]})}'></div>"
    )
    hijacked = score_quality(
        "Why did NVDA stock price drop today?",
        bare_stock,
        "NVDA is at $120.",
        expected_kind="general",
        expected_entities=("NVDA",),
        forbid_bare_widgets=("stock_card", "crypto_card", "chart"),
    )
    assert hijacked["passed"] is False
    assert not _check(hijacked, "no_bare_widget_hijack")["passed"]

    negated_music = score_quality(
        "don't play music, tell me about the history of jazz in New Orleans",
        '<div id="m1" class="widget-container" data-widget-type="mini_music_player" data-widget-title="Jazz"></div>',
        "Jazz began in New Orleans in the late nineteenth century with brass bands, blues, ragtime, and Congo Square rhythms.",
        expected_kind="negation",
        expected_entities=("jazz", "New Orleans"),
        forbidden_widgets=("mini_music_player",),
    )
    assert negated_music["passed"] is False
    assert not _check(negated_music, "no_forbidden_widget")["passed"]

    wrong_ticker = (
        '<div id="stock-aapl" class="widget-container stock-card" data-widget-type="stock_card" '
        'data-widget-title="AAPL" '
        f"data-hn-config='{json.dumps({'symbol': 'AAPL', 'range': '5d', 'labels': ['d1'], 'values': [210.0]})}'></div>"
    )
    bad_chart_entity = score_quality(
        "NVDA 5d chart", wrong_ticker, "Here is your NVDA chart.",
        expected_kind="chart", expected_entities=("NVDA",), expected_range="5d",
    )
    assert bad_chart_entity["passed"] is False
    assert not _check(bad_chart_entity, "expected_entities")["passed"]

    wrong_range = wrong_ticker.replace("AAPL", "NVDA").replace('"5d"', '"1mo"')
    bad_chart_range = score_quality(
        "NVDA 5d chart", wrong_range, expected_kind="chart", expected_entities=("NVDA",), expected_range="5d",
    )
    assert bad_chart_range["passed"] is False
    assert not _check(bad_chart_range, "expected_range")["passed"]

    right_ticker = wrong_ticker.replace("AAPL", "NVDA")
    assert score_quality(
        "NVDA 5d chart", right_ticker, expected_kind="chart", expected_entities=("NVDA",), expected_range="5d",
    )["passed"] is True

    off_topic_news = _news_html(
        "European central banks kept rates unchanged while retail sales slowed across several major cities today.",
        [
            ("ECB holds rates steady", "https://reuters.com/ecb"),
            ("Retail sales dip in Q4", "https://bloomberg.com/retail"),
            ("Auto output edges higher", "https://wsj.com/autos"),
        ],
    )
    bad_news_entity = score_quality(
        "any news on NVDA stock today?", off_topic_news, expected_kind="news", expected_entities=("NVDA",)
    )
    assert bad_news_entity["passed"] is False
    assert not _check(bad_news_entity, "expected_entities")["passed"]


def test_score_comparison_and_unknown_prompt():
    versus_ok = render_versus_card("cmp-1", {
        "title": "FastAPI vs Litestar",
        "entities": [{"name": "FastAPI"}, {"name": "Litestar"}],
        "rows": [
            {"label": "SSE Support", "values": ["StreamingResponse", "Built-in ServerSentEvent"], "winner": 1},
            {"label": "Validation", "values": ["Pydantic v2", "Msgspec or Pydantic"], "winner": 1},
            {"label": "Ecosystem", "values": ["Largest Python ASGI ecosystem", "Growing"], "winner": 0},
        ],
        "verdict": "Choose Litestar for lower-overhead native SSE streaming and FastAPI for ecosystem breadth.",
    })
    ok = score_quality(
        "compare FastAPI vs Litestar for a high-throughput SSE streaming backend",
        versus_ok,
        expected_kind="comparison",
        expected_entities=("FastAPI", "Litestar"),
    )
    assert ok["passed"] is True

    # Long custom verdict-only fallback must fail comparison_substance
    verdict_only = render_versus_card("cmp-2", {
        "title": "FastAPI vs Litestar",
        "entities": [],
        "rows": [],
        "verdict": "Choose Litestar for this project. It is the best choice for your specific application and the framework I would recommend to your engineering team.",
    })
    assert score_quality(
        "compare FastAPI vs Litestar", verdict_only,
        expected_kind="comparison", expected_entities=("FastAPI", "Litestar"),
    )["passed"] is False

    # Unrelated card with matching chat ack must fail comparison_entities
    unrelated_card = '<div id="cmp-3" data-widget-type="data_card" class="widget-container data-card">' + ("A description of Django and Flask. " * 6) + "</div>"
    assert score_quality(
        "compare FastAPI vs Litestar", unrelated_card, "Here is FastAPI vs Litestar.",
        expected_kind="comparison", expected_entities=("FastAPI", "Litestar"),
    )["passed"] is False

    empty = score_quality("what time is it")
    assert empty["kind"] == "other"
    assert empty["passed"] is False
    assert not _check(empty, "known_prompt")["passed"]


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


def test_run_prompt_and_multiturn_suite_runner():
    assert len(SWEET_SUITE) == 5
    assert len(FULL_SUITE) == 19
    assert get_suite("sweet") == SWEET_SUITE
    assert get_suite("full") == FULL_SUITE

    body = _sse_body([
        {"type": "debug", "path": "jarvis-skill"},
        {"type": "status", "phase": "routing", "message": "preparing recipe…"},
        {"type": "component", "content": _recipe_html(), "version": 42},
        {"type": "chunk", "content": "Pizza recipe ready."},
        {"type": "done"},
    ])
    with _mock_client(body) as client:
        result = run_prompt("http://bench.test", "give me a pizza recipe", client=client)
    assert result["http_status"] == 200
    assert result["error"] is None
    assert result["quality"]["passed"] is True
    assert result["timings"]["hydration_render_ms"] is None

    tikka_t1 = (
        '<div id="recipe-1" class="widget-container data-card" data-widget-type="data_card" data-widget-title="Chicken Tikka Masala">'
        '<div class="answer-prose"><h4>Ingredients</h4><ul><li>2 lbs chicken thighs</li><li>1 cup heavy cream</li><li>1 cup plain yogurt</li></ul>'
        '<h4>Instructions</h4><ol><li>Marinate the chicken in yogurt.</li><li>Simmer the sauce with cream for 15 minutes.</li><li>Serve hot over rice.</li></ol></div>'
        '<a href="https://recipes.example/1">Ref 1</a><a href="https://recipes.example/2">Ref 2</a></div>'
    )
    tikka_t2_df = (
        '<div id="recipe-1" class="widget-container data-card" data-widget-type="data_card" data-widget-title="Dairy-Free Chicken Tikka Masala (Doubled)">'
        '<div class="answer-prose"><h4>Ingredients</h4><ul><li>4 lbs chicken thighs</li><li>2 cups full-fat coconut milk</li><li>2 cups coconut yogurt</li></ul>'
        '<h4>Instructions</h4><ol><li>Marinate the chicken in coconut yogurt.</li><li>Simmer the sauce with coconut milk for 20 minutes.</li><li>Serve hot over rice.</li></ol></div>'
        '<a href="https://recipes.example/1">Ref 1</a><a href="https://recipes.example/2">Ref 2</a></div>'
    )
    seen_payloads = []
    def multi_handler(request):
        idx = len(seen_payloads)
        seen_payloads.append(json.loads(request.content.decode("utf-8")))
        html_out = tikka_t1 if idx == 0 else tikka_t2_df
        turn_body = _sse_body([
            {"type": "component", "content": html_out, "version": 42 + idx},
            {"type": "chunk", "content": "Tikka masala ready."},
            {"type": "done"},
        ])
        return httpx.Response(200, content=turn_body.encode("utf-8"), headers={"content-type": "text/event-stream"})

    multi_case = next(c for c in FULL_SUITE if c.id == "multiturn_tikka_dairy_free")
    with httpx.Client(transport=httpx.MockTransport(multi_handler)) as client:
        turns = run_case("http://bench.test", multi_case, client=client)
    assert len(turns) == 2
    assert turns[0]["session_id"] == turns[1]["session_id"]
    assert seen_payloads[0]["canvas_version"] == 0
    assert seen_payloads[1]["canvas_version"] == 42
    assert turns[0]["quality"]["passed"] is True
    assert turns[1]["quality"]["passed"] is True

    # Unchanged dairy recipe on Turn 2 must FAIL
    unchanged = score_quality(
        multi_case.turns[1].prompt, tikka_t1,
        expected_kind="recipe",
        expected_entities=multi_case.turns[1].expected_entities,
        prev_component_html=tikka_t1,
        must_change_from_prev=True,
        required_any_terms=multi_case.turns[1].required_any_terms,
        forbidden_terms=multi_case.turns[1].forbidden_terms,
    )
    assert unchanged["passed"] is False


def test_run_prompt_error_and_missing_done_handling():
    # Empty HTTP 200 stream fails cleanly without done event
    with _mock_client("") as client:
        empty_res = run_prompt("http://bench.test", "give me a pizza recipe", client=client)
    assert empty_res["http_status"] == 200
    assert "done" in (empty_res["error"] or "").lower()
    assert empty_res["quality"]["passed"] is False
    err_body = _sse_body([
        {"type": "error", "code": "LLM_UNAVAILABLE", "message": "Local LLM unavailable"},
        {"type": "done"},
    ])
    with _mock_client(err_body) as client:
        result = run_prompt("http://bench.test", "give me a pizza recipe", client=client)
    assert result["http_status"] == 200
    assert "LLM_UNAVAILABLE" in (result["error"] or "")
    assert result["quality"]["passed"] is False

    partial = _sse_body([{"type": "component", "content": _recipe_html()}])
    with _mock_client(partial) as client:
        missing_done = run_prompt("http://bench.test", "give me a pizza recipe", client=client)
    assert "done" in (missing_done["error"] or "").lower()
    assert missing_done["quality"]["passed"] is False

    def refuse(request):
        raise httpx.ConnectError("connection refused")

    with httpx.Client(transport=httpx.MockTransport(refuse)) as client:
        unreachable = run_prompt("http://bench.test", "news for the day please", client=client)
    assert unreachable["error"].startswith("request failed:")
    assert unreachable["event_count"] == 0
