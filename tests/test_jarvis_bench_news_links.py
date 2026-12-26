"""Widget-scoped news story-link and summary scoring regressions."""
from bench.jarvis.core import parse_component_html, score_quality
from tests.test_jarvis_bench import _check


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

    clean_ok = score_quality(
        "news for the day please", _news_html(long_summary, links=3, stubs=0)
    )
    assert clean_ok["passed"] is True
    assert _check(clean_ok, "links_3")["passed"]
    assert _check(clean_ok, "no_stub_links")["passed"]
    assert clean_ok["metrics"]["publisher_link_count"] == 3
    assert clean_ok["metrics"]["stub_link_count"] == 0

    mixed_ok = score_quality(
        "news for the day please", _news_html(long_summary, links=4, stubs=1)
    )
    assert mixed_ok["passed"] is False
    assert _check(mixed_ok, "links_3")["passed"]
    assert not _check(mixed_ok, "no_stub_links")["passed"]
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


def test_score_news_summary_ignores_unrelated_card_prose_and_keeps_chat_fallback():
    long_summary = (
        "Today's top stories cover markets, technology and world events in detail. " * 2
    ).strip()
    story_links = "".join(
        f'<li><a href="https://news.example/{i}">Story {i}</a></li>'
        for i in range(1, 4)
    )
    mixed = (
        '<div id="news-1" class="widget-container data-card" data-widget-type="data_card" '
        f'data-widget-title="News"><ul>{story_links}</ul></div>'
        '<div id="recipe-1" class="widget-container data-card" data-widget-type="data_card" '
        'data-widget-title="Recipe"><div class="answer-prose">'
        f'{"Stir flour and water. " * 10}</div></div>'
    )
    result = score_quality("news for the day please", mixed)
    assert result["passed"] is False
    assert result["metrics"]["summary_chars"] == 0
    assert result["metrics"]["publisher_link_count"] == 3
    assert not _check(result, "summary_120")["passed"]

    chat = score_quality("news for the day please", mixed, chat_text=long_summary)
    assert chat["passed"] is True


def test_news_top_stories_links_survive_multi_card_selection():
    from bench.jarvis.news_links import news_story_links

    for widget in (
        {"type": "data_card", "title": "Top Stories"},
        {"type": "data_card", "title": "Headlines"},
        {"type": "data_card", "id": "top-stories-card", "title": ""},
    ):
        links = news_story_links(
            [widget, {"type": "data_card", "title": "Recipe"}],
            [["https://news.example/a"], ["https://recipe.example/b"]],
        )
        assert links == ["https://news.example/a"], widget

    long_summary = (
        "Today's top stories cover markets, technology and world events in detail. " * 2
    ).strip()
    story_links = "".join(
        f'<li><a href="https://bc.example/{i}">Story {i}</a></li>'
        for i in range(1, 4)
    )
    html = (
        '<div id="data-card-abc" class="widget-container data-card" '
        'data-widget-type="data_card" data-widget-title="Top Stories">'
        f'<div class="answer-prose"><p>{long_summary}</p></div>'
        f"<ul>{story_links}</ul></div>"
        '<div id="recipe-1" class="widget-container data-card" '
        'data-widget-type="data_card" data-widget-title="Recipe">'
        '<div class="answer-prose"><p>Mix flour and water.</p></div></div>'
    )
    result = score_quality("news for the day please", html)
    assert result["passed"] is True
    assert _check(result, "links_3")["passed"]
    assert result["metrics"]["publisher_link_count"] == 3


def test_score_news_ignores_unrelated_bedtime_stories_card_beside_empty_news():
    bedtime = (
        '<div class="data-card" id="news"></div>'
        '<div class="data-card" data-widget-title="Bedtime Stories">'
        '<div class="answer-prose">' + ("Read these tales before bed. " * 6) + "</div>"
        "<ul>"
        + "".join(f'<li><a href="https://books.example/{i}">Book</a></li>' for i in range(3))
        + "</ul></div>"
    )
    result = score_quality("news for the day", bedtime)
    assert result["passed"] is False
    assert not _check(result, "summary_120")["passed"]
    assert not _check(result, "links_3")["passed"]
    assert result["metrics"]["publisher_link_count"] == 0


def test_score_news_keeps_top_stories_beside_daily_news_and_underscore_ids():
    from bench.jarvis.news_links import news_story_links, news_widget_indices

    links = news_story_links(
        [{"type": "data_card", "title": "Daily News"},
         {"type": "data_card", "title": "Top Stories"}],
        [[], ["https://a.com", "https://b.com", "https://c.com"]],
    )
    assert links == ["https://a.com", "https://b.com", "https://c.com"]

    for w in (
        {"type": "data_card", "id": "news_card_1", "title": ""},
        {"type": "data_card", "id": "top_stories_card", "title": ""},
    ):
        assert news_widget_indices([w, {"type": "data_card", "title": "Recipe"}]) == [0]


def test_score_news_excludes_unrelated_recipes_data_feed_beside_empty_news():
    html = (
        '<div class="data-card" id="news"></div>'
        '<div data-widget-type="data_feed" data-widget-title="Recipes">'
        '<div class="answer-prose">' + ("My favorite recipes. " * 8) + "</div>"
        "<ul>"
        + "".join(f'<li><a href="https://recipes.example/{i}">Recipe</a></li>' for i in range(3))
        + "</ul></div>"
    )
    result = score_quality("news for the day", html)
    assert result["passed"] is False
    assert result["metrics"]["publisher_link_count"] == 0
