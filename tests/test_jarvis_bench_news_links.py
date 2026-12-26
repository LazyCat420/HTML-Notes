"""Widget-scoped news story-link scoring regressions."""
from bench.jarvis.core import parse_component_html, score_quality


def _check(result, name):
    return next(c for c in result["checks"] if c["name"] == name)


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
