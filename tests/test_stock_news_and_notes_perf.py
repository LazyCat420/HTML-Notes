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
