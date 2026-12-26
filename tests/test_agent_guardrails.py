"""Guardrails on the in-repo harness: image verification, data-card stacking,
multi-ticker comparison, and non-conversion protection.
"""
import pytest

from app import main as m
from tests._sources import (
    BUILDERS_SRC,
    HARNESS_HOOKS_SRC,
    HARNESS_HYDRATION_SRC,
    HARNESS_PROMPT_SRC,
)


def test_image_hydration_always_resources_and_verifies():
    assert '"image": _hydrate_image' in HARNESS_HYDRATION_SRC
    assert "build_image_config" in HARNESS_HYDRATION_SRC
    assert 'k not in ("image_query", "query", "images")' in HARNESS_HYDRATION_SRC


def test_harness_prompt_and_hooks_ban_image_only_informational_answers():
    assert "image" in HARNESS_PROMPT_SRC.lower()
    assert "never" in HARNESS_PROMPT_SRC.lower()
    assert "image" in HARNESS_HOOKS_SRC


# ── Stacking in-place updates (bounded accumulation, not hard replace) ───────

def _stack(session, wid, cfg, prev=None, on_canvas=True):
    m._session_widget_configs.pop(session, None)
    if prev is not None:
        m._remember_widget_config(session, wid, prev)
    return m._stack_data_card_update(session, wid, "data_card", cfg, on_canvas)


def test_update_stacks_previous_answer_under_new():
    out = _stack("s", "w1", {"answer": "New hardware deals: drills and saws."},
                 prev={"answer": "Costco July deals: tacos, roses, batteries."})
    assert out["answer"].startswith("New hardware deals")
    assert "Costco July deals" in out["answer"]
    assert "---" in out["answer"]


def test_stacking_respects_the_word_budget():
    prev = {"answer": " ".join(f"old{i}" for i in range(400))}
    new = {"answer": " ".join(f"new{i}" for i in range(120))}
    out = _stack("s", "w1", new, prev=prev)
    assert len(out["answer"].split()) <= m._STACK_WORD_BUDGET + 25
    assert "new0" in out["answer"] and "old0" in out["answer"]


def test_no_stacking_when_new_answer_fills_the_budget():
    out = _stack("s", "w1", {"answer": "big " * 850}, prev={"answer": "old news"})
    assert "**Earlier**" not in out["answer"], "no room → clean replace"


def test_no_stacking_when_model_already_included_history():
    prev = {"answer": "Costco July deals: tacos, roses, batteries and more items."}
    new = {"answer": "Costco July deals: tacos, roses, batteries and more items. "
                     "Plus new hardware: drills."}
    out = _stack("s", "w1", new, prev=prev)
    assert out["answer"].count("tacos") == 1, "history the model kept must not duplicate"


def test_new_widgets_and_other_types_replace():
    out = _stack("s", "w1", {"answer": "fresh"}, prev={"answer": "old"}, on_canvas=False)
    assert "old" not in out["answer"]
    m._remember_widget_config("s", "w2", {"location": "Tokyo"})
    out2 = m._stack_data_card_update("s", "w2", "weather", {"location": "Paris"}, True)
    assert out2 == {"location": "Paris"}


def test_items_accumulate_and_dedupe():
    prev = {"answer": "old", "items": [{"title": "A", "url": "http://a"}, {"title": "B", "url": "http://b"}]}
    new = {"answer": "new", "items": [{"title": "C", "url": "http://c"}, {"title": "A2", "url": "http://a"}]}
    out = _stack("s", "w1", new, prev=prev)
    urls = [i["url"] for i in out["items"]]
    assert urls[0] == "http://c", "newest sources first"
    assert "http://b" in urls, "older sources kept"
    assert urls.count("http://a") == 1, "deduped by url"


# ── Multi-ticker comparison ("NVDA vs SPY vs TSM" = ONE chart) ───────────────

def test_compare_ticker_extraction():
    ex = m._extract_compare_tickers
    assert ex("NVDA vs SPY vs TSM") == ["NVDA", "SPY", "TSM"]
    assert ex("compare XLP vs SPY") == ["XLP", "SPY"]
    assert ex("$NVDA versus $AMD chart") == ["NVDA", "AMD"]
    assert ex("NVDA, SPY, and TSM ytd") == ["NVDA", "SPY", "TSM"]
    assert ex("spy stock chart") == []
    assert "VS" not in ex("AAPL VS MSFT"), "the separator itself is never a ticker"


@pytest.mark.asyncio
async def test_compare_config_normalizes_and_aligns(patch_server):
    async def fake_snapshot(sym, range_="1mo"):
        data = {"NVDA": [100, 110, 121], "SPY": [50, 51, 52, 53],
                "BAD": {"is_error": True}}
        v = data[sym]
        if isinstance(v, dict):
            return v
        return {"symbol": sym, "values": v,
                "labels": [f"d{i}" for i in range(len(v))]}
    patch_server("stock_snapshot", fake_snapshot)
    cfg = await m.build_stock_compare_config(["NVDA", "SPY", "BAD"], "6mo")
    ds = cfg["chart"]["data"]["datasets"]
    assert [d["label"].split()[0] for d in ds] == ["NVDA", "SPY"], "failed ticker dropped"
    assert len(cfg["chart"]["data"]["labels"]) == 3, "aligned on the common tail"
    assert all(len(d["data"]) == 3 for d in ds)
    assert ds[0]["data"][0] == 0.0 and ds[0]["data"][-1] == 21.0, "% from first close"
    assert cfg["compare_symbols"] == ["NVDA", "SPY"]
    assert await m.build_stock_compare_config(["NVDA", "BAD"], "6mo") is None
    assert await m.build_stock_compare_config(["NVDA"], "6mo") is None


def test_compare_chart_is_never_coerced_to_stock_card():
    wt, cfg = m.coerce_widget_type(
        "chart", "nvda-spy-compare",
        {"compare_symbols": ["NVDA", "SPY"], "title": "NVDA vs SPY"})
    assert wt == "chart", "the compare chart is the one chart a ticker SHOULD get"
    wt2, _ = m.coerce_widget_type(
        "chart", "w",
        {"chart": {"data": {"datasets": [{"data": [1]}, {"data": [2]}]}}})
    assert wt2 == "chart", "any multi-dataset chart must survive coercion"


def test_router_builder_guards_the_converter_type():
    start = BUILDERS_SRC.index('if widget_type == "converter":')
    branch = BUILDERS_SRC[start:BUILDERS_SRC.index('if widget_type == "reminder":', start)]
    assert "is_conversion_ask" in branch
    assert "build_answer_config" in branch


def test_converter_is_not_deferred_to_the_agent():
    assert "converter" not in m._AGENT_RESEARCH_TYPES
