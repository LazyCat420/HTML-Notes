"""General-news summary fallbacks: no diagnostics, bounded backfill, pool swaps."""
import asyncio
import time

import app.main  # noqa: F401 — prime app.main before wildcard config_builders import
from app import config_builders as cb
from app import content_quality as cq
from app import main as m


def _row(i, snippet=None):
    return {
        "title": f"Story {i}",
        "url": f"https://ex.com/{i}",
        "image": "",
        "meta": "Example",
        "snippet": snippet if snippet is not None else f"Provider snippet {i}",
        "date": "",
        "category": "us",
        "consensus": 2,
    }


def _wire_news(monkeypatch, rows):
    async def fake_news(topic, limit=8, category="", country=""):
        return [dict(r) for r in rows]

    def identity_rank(items):
        return items

    monkeypatch.setattr(m, "news_search", fake_news, raising=False)
    monkeypatch.setattr(cq, "rank_and_filter_content_items", identity_rank)


def _editor(summary_for):
    async def fake(prompt, **kw):
        assert "HEADLINE:" not in prompt, "unexpected per-source summary call"
        return {
            "overview": "Story 1 and Story 2 happened.",
            "items": [{"index": i, "title": f"Story {i}",
                       "summary": summary_for(i)} for i in range(8)],
        }
    return fake


def test_general_news_rejects_shopping_and_replaces_diagnostic_summary(monkeypatch):
    watch = {
        "title": "7 of the best 2026 watches priced between US$1,000 – US$5,000",
        "url": "https://ex.com/watches",
        "image": "", "meta": "BBC", "date": "", "category": "business",
        "snippet": "The provided text does not contain a coherent news article.",
    }
    rows = [watch] + [_row(i) for i in range(1, 10)]
    _wire_news(monkeypatch, rows)

    diagnostic = ("No factual summary of a news event can be derived from this "
                  "mismatched content.")
    monkeypatch.setattr(m, "fast_llm_json", _editor(
        lambda i: diagnostic if i == 1 else f"Editor summary {i}."), raising=False)

    cfg = asyncio.run(cb.build_news_card("top stories", finance=False, general=True))
    urls = [it["url"] for it in cfg["items"]]
    descriptions = " ".join(it["description"] for it in cfg["items"])

    assert "https://ex.com/watches" not in urls
    assert "No factual summary" not in descriptions
    assert "mismatched content" not in descriptions
    assert "https://ex.com/9" in urls, "the over-fetched candidate replaced the bad story"


def test_general_news_editor_failure_serves_snippets_without_backfill(monkeypatch):
    _wire_news(monkeypatch, [_row(i) for i in range(8)])
    calls = []

    async def dead_editor(prompt, **kw):
        return None

    async def counting_backfill(items, topic, **kw):
        calls.append(len(items))
        return ["" for _ in items]

    monkeypatch.setattr(m, "fast_llm_json", dead_editor, raising=False)
    monkeypatch.setattr(cb, "_summarize_sources_individually",
                        counting_backfill, raising=False)

    cfg = asyncio.run(cb.build_news_card("top stories", finance=False, general=True))

    assert calls == [], "a failed editor pass must not trigger per-source calls"
    assert all(it["description"].startswith("Provider snippet")
               for it in cfg["items"])


def test_general_news_partial_backfill_shares_one_turn_deadline(monkeypatch):
    monkeypatch.setattr(cb, "_NEWS_BACKFILL_BUDGET_S", 0.05)
    long_snippet = "Provider snippet with enough text to summarize. " * 3
    _wire_news(monkeypatch, [_row(i, long_snippet) for i in range(8)])

    async def fake_llm(prompt, **kw):
        if "HEADLINE:" in prompt:
            await asyncio.sleep(5)
            return {"summary": "Too late."}
        return {"overview": "Story 0 happened.",
                "items": [{"index": 0, "title": "Story 0",
                           "summary": "Editor summary."}]}

    monkeypatch.setattr(m, "fast_llm_json", fake_llm, raising=False)

    started = time.monotonic()
    cfg = asyncio.run(cb.build_news_card("top stories", finance=False, general=True))
    elapsed = time.monotonic() - started

    assert elapsed < 1.0, f"backfill exceeded its shared deadline: {elapsed:.2f}s"
    assert cfg["items"][0]["description"] == "Editor summary."
    assert all(it["description"] for it in cfg["items"])


def test_individual_backfill_rejects_diagnostic_prose(monkeypatch):
    async def diagnostic(prompt, **kw):
        return {"summary": "Incoherent text; cannot derive a factual summary."}

    monkeypatch.setattr(m, "fast_llm_json", diagnostic, raising=False)
    monkeypatch.setattr(cb, "fast_llm_json", diagnostic, raising=False)
    item = _row(1, "A detailed article body long enough to be summarized properly. " * 3)
    out = asyncio.run(cb._summarize_sources_individually([item], ""))

    assert out == [None]


def test_real_news_deal_verb_not_treated_as_shopping():
    from app import news_builder_helpers as nbh

    real = {"title": "Top Republicans deal blow to spending bill"}
    assert nbh.is_shopping_deals_story(real) is False
    assert nbh.is_shopping_deals_story(
        {"title": "Top court deals setback to merger bid"}) is False
    assert nbh.is_shopping_deals_story(
        {"title": "Top senators deal with looming shutdown"}) is False
    assert nbh.is_shopping_deals_story(
        {"title": "EU leaders reach deals on migration and defence"}) is False

    for title in (
        "The best deals on laptops this week",
        "Top holiday deals for the whole family",
        "Deals under $50 for home cooks",
        "Deal of the day: noise-cancelling headphones",
        "Black Friday deals start early",
    ):
        assert nbh.is_shopping_deals_story({"title": title}), title


def test_editor_summary_with_incoherent_subject_not_discarded():
    from app import news_builder_helpers as nbh

    summary = "The candidate's incoherent answer drew criticism from allies."
    assert nbh.is_diagnostic_summary(summary) is False
    assert nbh.is_diagnostic_summary(
        "A source described the proposal as incoherent and unworkable.") is False

    for bad in (
        "The source text is incoherent.",
        "This article appears incoherent and unusable.",
        "Incoherent content was provided.",
    ):
        assert nbh.is_diagnostic_summary(bad), bad


def test_retailer_acquisition_and_tech_ma_headlines_not_filtered_as_shopping():
    from app import news_builder_helpers as nbh

    for headline in (
        "Regulators challenge Amazon deal to acquire rival",
        "Walmart deals with supply chain disruption",
        "Tech deals rebound in Q4",
    ):
        assert nbh.is_shopping_deals_story({"title": headline}) is False, headline


def test_apply_news_editor_strips_unresolved_google_stub_when_backup_exhausted():
    from app import news_builder_helpers as nbh

    items = [
        {
            "title": "Stalled Google Story",
            "url": "https://news.google.com/rss/articles/CBMiDeadStub",
            "image": "",
            "meta": "AP",
            "snippet": "Fallback snippet.",
            "date": "",
            "category": "us",
        }
    ]
    data = {
        "overview": "Stalled Google Story happened.",
        "items": [{"index": 0, "title": "Stalled Google Story", "summary": "Clean editor summary."}],
    }

    async def noop_summarize(missing, display, deadline=None):
        return ["" for _ in missing]

    out_items, overview = asyncio.run(nbh.apply_news_editor_and_backfill(
        items, [], data,
        general=True, finance=False, gated=False,
        topic="", display="Top Stories",
        summarize_fn=noop_summarize,
        backfill_budget_s=1.0,
        strip_cites=lambda s: s,
        grounded_fn=lambda o, its: bool(o),
        section_label={"us": "US"},
    ))
    assert out_items[0]["url"] == ""
    assert out_items[0]["title"] == "Stalled Google Story"
    assert out_items[0]["description"] == "Clean editor summary."
    assert overview == "Stalled Google Story happened."

