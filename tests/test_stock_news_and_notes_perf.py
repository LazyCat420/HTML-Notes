"""Unit tests for ticker-news fast path, stock_analysis news preservation, TTS trim, vault notes_get, and bench gates."""
from __future__ import annotations

import pytest

import app.main  # noqa: F401 — preload app.main before order-sensitive wildcard imports
import app.harness.jarvis_skills as js
from app.harness.hooks import HarnessTurnContext
from app.harness.tools.notes_apps_tools import NotesGetArgs, _notes_get
from app.presentation.speech import first_sentences
from bench.jarvis.core import score_quality
from bench.jarvis.suites import get_suite


def test_stock_news_skill_matches_single_ticker_news_only():
    sk = js.classify("any news on NVDA stock today?")
    assert sk is not None
    assert sk["skill"] == "stock_news"
    assert sk["ticker"] == "NVDA"

    # Analytical finance must NOT be hijacked by stock_news or chart.
    assert js.classify("Why did NVDA stock price drop today?") is None
    # General market news without a ticker stays deferred.
    assert js.classify("stock news for the day please") is None
    # Negated news stays deferred.
    assert js.classify("don't show me NVDA news, explain its GPU architecture") is None


def test_first_sentences_never_ends_on_dangling_article():
    long_news = (
        "Trump's military strike on Cuba has triggered flight disruptions across the Americas "
        "and a constitutional crisis over Congress's war powers, according to the New York Times "
        "and BBC. A bomb cyclone nor'easter killed multiple people on the East Coast, while a "
        "shooting at a Northern California Sikh temple left one dead and five wounded."
    )
    out = first_sentences(long_news, count=2, limit=280)
    assert not out.endswith(" a…")
    assert not out.endswith(" the…")
    # Fits complete first sentence cleanly without ellipsis!
    assert out.endswith(".")
    assert len(out) <= 280


@pytest.mark.asyncio
async def test_notes_get_falls_back_to_vault_slug(monkeypatch, tmp_path):
    import app.main as main
    import app.routes.notes as notes_route
    from app.domain.notes import service as notes_svc

    vault_dir = tmp_path / "vault"
    vault_dir.mkdir()
    note_file = vault_dir / "weekend-plans.md"
    note_file.write_text(
        "---\ntitle: Weekend Plans\ntags: [personal]\ncreated: 2026-07-21T00:00:00\n---\n- Buy groceries\n- Hike trail\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(main, "OBSIDIAN_VAULT_DIR", str(vault_dir))
    monkeypatch.setattr(notes_route, "OBSIDIAN_VAULT_DIR", str(vault_dir))
    monkeypatch.setattr(notes_svc.notes_service, "get_note", lambda nid: {"is_error": True, "error": "Not found"})

    ctx = HarnessTurnContext(session_id="sess-notes", user_message="what's in weekend-plans?")
    res = await _notes_get(NotesGetArgs(note_id="weekend-plans"), ctx)
    assert not res.get("is_error")
    assert res["source"] == "vault"
    assert res["title"] == "Weekend Plans"
    assert "Buy groceries" in res["content"]


def test_bench_gates_handle_table_widget_and_substitution_note():
    table_html = (
        '<div id="table-1234" class="widget-container" data-widget-type="table" data-widget-title="Keyboards">'
        '<table><tr><th>Keyboard</th><th>Price</th><th>Pros</th></tr>'
        '<tr><td>Keychron V1 Max</td><td>$94</td><td>Tri-mode wireless, gasket mount, QMK/VIA</td></tr>'
        '<tr><td>EPOMAKER AULA F75</td><td>$65.99</td><td>Wireless 2.4GHz and Bluetooth, deep sound</td></tr>'
        '</table></div>'
    )
    res = score_quality(
        "narrow that down to only the wireless ones under $100",
        component_html=table_html,
        chat_text="Narrowed to 2 wireless mechanical keyboards under $100.",
        expected_kind="research",
        expected_entities=("wireless",),
        prev_component_html=table_html.replace("Keychron V1 Max", "Razer Huntsman"),
        must_change_from_prev=True,
        expect_in_place_update=True,
    )
    assert res["passed"], res["checks"]

    recipe_html = (
        '<div id="data-card-1" class="widget-container" data-widget-type="data_card" data-widget-title="Dairy-Free Tikka">'
        '<div class="answer-prose">'
        '<h2>Ingredients</h2><ul>'
        '<li>2 cups coconut yogurt</li><li>4 lbs chicken thighs</li><li>2 cups full-fat coconut milk</li>'
        '</ul><h2>Steps</h2><ol>'
        '<li>Marinate chicken in coconut yogurt and spices for 1 hour.</li>'
        '<li>Cook chicken in oil until browned on all sides.</li>'
        '<li>Simmer crushed tomatoes and coconut milk for 15 minutes.</li>'
        '</ol>'
        '<p>Dairy-free substitutions: Coconut yogurt replaces traditional yogurt, and coconut milk replaces heavy cream.</p>'
        '</div>'
        '<a href="https://a.example/1">Source 1</a><a href="https://b.example/2">Source 2</a>'
        '</div>'
    )
    res_df = score_quality(
        "make it dairy-free and double the servings",
        component_html=recipe_html,
        chat_text="Updated to dairy-free chicken tikka masala.",
        expected_kind="recipe",
        expected_entities=("tikka",),
        required_any_terms=("coconut",),
        forbidden_terms=("heavy cream", "cream", "yogurt"),
    )
    assert res_df["passed"], res_df["checks"]


def test_full_suite_includes_new_categories():
    ids = {c.id for c in get_suite("full")}
    assert {
        "multiturn_keyboards_refinement",
        "notes_vault_recall",
        "trading_market_briefing",
        "timeless_direct_cs",
        "live_sports_nba",
    }.issubset(ids)


@pytest.mark.asyncio
async def test_build_ticker_news_card_end_to_end(monkeypatch):
    import app.llm as llm_mod
    from app.services.hub.trading_hub import trading_hub
    from app.services.ticker_news import build_ticker_news_card

    fake_rows = [
        {"title": "NVDA unveils next-gen Blackwell Ultra rack", "summary": "Nvidia announced faster rack-scale AI servers.", "url": "https://reuters.com/nvda-1", "publisher": "Reuters", "published": "2026-12-28"},
        {"title": "NVDA faces new US export rules for China", "summary": "Export Controls Modernization Act tightens AI chip sales.", "url": "https://bloomberg.com/nvda-2", "publisher": "Bloomberg", "published": "2026-12-28"},
        {"title": "Semiconductor peers react to NVDA guidance", "summary": "AMD and Broadcom traded mixed after Nvidia commentary.", "url": "https://wsj.com/nvda-3", "publisher": "WSJ", "published": "2026-12-28"},
    ]

    async def fake_items(sym, limit=10):
        return fake_rows

    async def fake_llm(instruction, **kwargs):
        return {
            "overview": "Nvidia unveiled Blackwell Ultra racks (Reuters) while facing tighter US China export controls (Bloomberg), moving semiconductor peers (WSJ).",
            "items": [
                {"index": 0, "title": fake_rows[0]["title"], "summary": fake_rows[0]["summary"]},
                {"index": 1, "title": fake_rows[1]["title"], "summary": fake_rows[1]["summary"]},
                {"index": 2, "title": fake_rows[2]["title"], "summary": fake_rows[2]["summary"]},
            ],
        }

    monkeypatch.setattr(trading_hub, "get_ticker_news_items", fake_items)
    monkeypatch.setattr(llm_mod, "fast_llm_json", fake_llm)
    card = await build_ticker_news_card("NVDA", "any news on NVDA stock today?")
    assert card is not None
    assert card["title"] == "NVDA Stock News"
    assert len(card["items"]) == 3
    assert all(it["url"].startswith("https://") for it in card["items"])


def test_in_place_and_budget_and_refusal_gates_fail_on_missing_or_bad_output():
    from bench.jarvis.run import _collect_stream_events

    # Missing prev canvas must fail in_place_update; missing tool_call_count must fail max_tool_calls.
    res_missing = score_quality(
        "narrow that down",
        component_html="",
        chat_text="Short reply.",
        expected_kind="research",
        expect_in_place_update=True,
        max_tool_calls=0,
    )
    by_name = {c["name"]: c["passed"] for c in res_missing["checks"]}
    assert by_name["in_place_update"] is False
    assert by_name["max_tool_calls"] is False

    # Over-budget keyboard row must fail max_price_usd; refusal must fail forbid_refusal.
    over_html = '<div id="t1" class="widget-container" data-widget-type="table"><table><tr><td>Razer</td><td>$149.99</td><td>wireless</td></tr></table></div>'
    res_over = score_quality(
        "narrow under $100",
        component_html=over_html,
        chat_text="Here is a wireless keyboard.",
        expected_kind="research",
        max_price_usd=100.0,
        forbid_refusal=True,
    )
    assert any(c["name"] == "max_price_usd" and not c["passed"] for c in res_over["checks"])

    collected = _collect_stream_events([
        {"type": "debug", "path": "agent", "llm": {"model": "Qwen4-35B-A3B-NVFP4", "endpoint": "http://10.0.0.30:8000", "hedged": True, "failover_reason": None}},
        {"type": "done"},
    ])
    assert collected["routing"]["path"] == "agent"
    assert collected["routing"]["llm_model"] == "Qwen4-35B-A3B-NVFP4"
    assert collected["routing"]["llm_hedged"] is True

    # Sibling-only change while focused widget stays identical must fail in_place_update.
    prev_two = (
        '<div id="w-focus" class="widget-container" data-widget-type="table"><table><tr><td>A</td></tr></table></div>'
        '<div id="w-sib" class="widget-container" data-widget-type="data_card"><div class="answer-prose">Old</div></div>'
    )
    cur_two = (
        '<div id="w-focus" class="widget-container" data-widget-type="table"><table><tr><td>A</td></tr></table></div>'
        '<div id="w-sib" class="widget-container" data-widget-type="data_card"><div class="answer-prose">New sibling text</div></div>'
    )
    res_sib = score_quality(
        "narrow that down",
        component_html=cur_two,
        chat_text="Updated.",
        expected_kind="research",
        prev_component_html=prev_two,
        expect_in_place_update=True,
    )
    assert any(c["name"] == "in_place_update" and not c["passed"] for c in res_sib["checks"])


@pytest.mark.asyncio
async def test_supplement_ticker_news_ranks_resolved_fallback_ahead_of_blank_links(monkeypatch):
    import app.main as main
    from app.services.hub.trading_hub import TradingHub

    hub = TradingHub(base_url="http://127.0.0.1:9")
    stored_blank = [{"title": f"Stored story {i}", "url": "", "publisher": "DB"} for i in range(8)]

    async def fake_stock_news(sym, limit=6):
        return {"news": []}

    async def fake_news_search(query, limit=6, category="", country="us"):
        return [
            {"title": "NVDA live headline 1", "url": "https://reuters.com/nvda-live-1", "snippet": "Detailed live summary 1", "meta": "Reuters", "date": "2026-12-28"},
            {"title": "NVDA live headline 2", "url": "https://bloomberg.com/nvda-live-2", "snippet": "Detailed live summary 2", "meta": "Bloomberg", "date": "2026-12-28"},
            {"title": "NVDA live headline 3", "url": "https://wsj.com/nvda-live-3", "snippet": "Detailed live summary 3", "meta": "WSJ", "date": "2026-12-28"},
        ]

    monkeypatch.setattr(main, "stock_news", fake_stock_news)
    monkeypatch.setattr(main, "news_search", fake_news_search)
    sources: list[str] = []
    out = await hub._supplement_ticker_news("NVDA", stored_blank, sources)
    assert len(out) >= 3
    assert out[0]["url"] == "https://reuters.com/nvda-live-1"
    assert out[0]["summary"] == "Detailed live summary 1"
    assert out[0]["publisher"] == "Reuters"


@pytest.mark.asyncio
async def test_ticker_news_enforces_backfill_deadline_and_uses_shared_normalizer(monkeypatch):
    import asyncio
    import app.llm as llm_mod
    from app.services import ticker_news
    from app.services.hub.trading_hub import trading_hub

    async def fake_items(sym, limit=10):
        return [
            {
                "title": f"{sym} story {i}",
                "summary": f"Provider snippet {i} detailing {sym} revenue and datacenter demand.",
                "url": f"https://reuters.com/{sym.lower()}-{i}",
                "publisher": "Reuters",
                "published": "2026-12-28",
                "related_tickers": [sym],
                "badge": "Watchlist",
            }
            for i in range(1, 5)
        ]

    seen_deadlines = []

    async def fake_summarize(missing, display, deadline=None):
        seen_deadlines.append(deadline)
        return ["" for _ in missing]

    async def fake_fast_json(instruction, **kwargs):
        return None  # simulate editor failure

    monkeypatch.setattr(trading_hub, "get_ticker_news_items", fake_items)
    monkeypatch.setattr(llm_mod, "fast_llm_json", fake_fast_json)
    monkeypatch.setattr(ticker_news, "summarize_sources_individually", fake_summarize)

    t0 = asyncio.get_running_loop().time()
    card = await ticker_news.build_ticker_news_card("NVDA", "latest NVDA stock news")
    assert card is not None
    assert seen_deadlines and seen_deadlines[0] is not None
    assert seen_deadlines[0] <= t0 + 6.0
    assert len(card["items"]) >= 3
    assert "Provider snippet 1" in card["items"][0]["description"]
    assert card["items"][0].get("badge") == "Watchlist"


def test_gates_catch_price_ranges_chat_overbudget_refusals_and_token_filler():
    from bench.jarvis.core import score_quality

    # Price range crossing $100 cap fails
    r_range = score_quality(
        "only wireless under $100",
        component_html='<div id="w-kb" class="widget-container" data-widget-type="table"><table><tr><td>Keychron $89–129 wireless</td></tr></table></div>',
        chat_text="Wireless picks updated.",
        expected_kind="research",
        max_price_usd=100,
    )
    assert any(c["name"] == "max_price_usd" and not c["passed"] for c in r_range["checks"])

    # Over-budget price in chat channel fails even when widget is under budget
    r_chat = score_quality(
        "only wireless under $100",
        component_html='<div id="w-kb" class="widget-container" data-widget-type="table"><table><tr><td>Keychron $89 wireless</td></tr></table></div>',
        chat_text="I also recommend the $149 wireless model.",
        expected_kind="research",
        max_price_usd=100,
    )
    assert any(c["name"] == "max_price_usd" and not c["passed"] for c in r_chat["checks"])

    # Retrieval refusal fails no_service_refusal
    r_ref = score_quality(
        "summarize my newest note",
        component_html="",
        chat_text="I cannot access your saved notes or retrieve your newest note right now. Please paste the contents of your latest journal entry here so I can summarize it for you.",
        expected_kind="general",
        forbid_refusal=True,
    )
    assert any(c["name"] == "no_service_refusal" and not c["passed"] for c in r_ref["checks"])

    # Repeated single-word filler fails substantive_answer
    r_fill = score_quality(
        "explain photosynthesis",
        component_html="",
        chat_text="the " * 120,
        expected_kind="general",
    )
    assert any(c["name"] == "substantive_answer" and not c["passed"] for c in r_fill["checks"])


def test_run_case_focuses_matching_widget_not_first_unrelated_widget(monkeypatch):
    from bench.jarvis import run as bench_run
    from bench.jarvis.suites import BenchCase, BenchTurn

    seen_focus = []

    def fake_run_prompt(base_url, prompt, **kwargs):
        seen_focus.append(kwargs.get("focus_widget_id"))
        return {
            "prompt": prompt,
            "component_html": '<div id="w-unrel"></div><div id="w-kb"></div>',
            "canvas_version": len(seen_focus),
            "widgets": [
                {"id": "w-unrel", "type": "data_card", "title": "Weather", "text": "Sunny 72F"},
                {"id": "w-kb", "type": "table", "title": "Mechanical Keyboards", "text": "Keychron K2 $89"},
            ],
            "quality": {"passed": True, "checks": []},
        }

    monkeypatch.setattr(bench_run, "run_prompt", fake_run_prompt)
    case = BenchCase(
        id="focus_test",
        turns=(
            BenchTurn(prompt="best mechanical keyboards under $150", expected_kind="research"),
            BenchTurn(prompt="only wireless under $100", expected_kind="research", expect_in_place_update=True),
        ),
    )
    bench_run.run_case("http://127.0.0.1:9", case)
    assert seen_focus == [None, "w-kb"]


def test_focus_picker_uses_parsed_widget_texts_and_to_price_range_fails():
    from bench.jarvis.core import parse_component_html, score_quality
    from bench.jarvis.run import _pick_focus_widget_id

    parsed = parse_component_html(
        '<div id="w-a" class="widget-container" data-widget-type="table">Mechanical keyboards under $150</div>'
        '<div id="w-b" class="widget-container" data-widget-type="table">Weather forecast</div>'
    )
    assert _pick_focus_widget_id(
        parsed["widgets"],
        "best mechanical keyboards under $150",
        set(),
        ("keyboard",),
        widget_texts=parsed["widget_texts"],
    ) == "w-a"

    res_to = score_quality(
        "only wireless under $100",
        component_html="",
        chat_text="Wireless options cost $89 to 129.",
        expected_kind="research",
        max_price_usd=100,
    )
    assert any(c["name"] == "max_price_usd" and not c["passed"] for c in res_to["checks"])
