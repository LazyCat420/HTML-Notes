"""Regression tests for tool scope fallback tools on recognized asks."""
import pytest

from app.harness.hooks import HarnessTurnContext
from app.harness.tool_scope import select_openai_tools, select_tool_names_for_turn
from app.harness.tools import register_all_tools

MUSIC_FALLBACK_TOOLS = {"music_play", "music_search", "music_browse"}
FINANCE_FALLBACK_TOOLS = {
    "market_briefing", "stock_analysis", "market_screener",
    "trading_portfolio", "smart_money_and_macro",
}


@pytest.mark.parametrize("message", [
    "put on Beethoven",
    "listen to jazz",
    "listen to Beethoven",
])
def test_fresh_session_music_ask_offers_music_tools(message):
    ctx = HarnessTurnContext(session_id="fresh-music", user_message=message)
    names = select_tool_names_for_turn(ctx)
    assert MUSIC_FALLBACK_TOOLS <= names


@pytest.mark.parametrize("message", [
    "chart NFLX",
    "chart TSLA",
    "plot $BTC",
])
def test_fresh_session_chart_ask_offers_finance_tools(message):
    ctx = HarnessTurnContext(session_id="fresh-chart", user_message=message)
    names = select_tool_names_for_turn(ctx)
    assert "stock_analysis" in names
    assert {"market_briefing", "market_screener"} <= names


@pytest.mark.parametrize("message,tools", [
    ("put on Beethoven", MUSIC_FALLBACK_TOOLS),
    ("chart NFLX", {"stock_analysis"}),
])
def test_fresh_session_offered_schemas_include_fallback_tools(message, tools):
    reg = register_all_tools()
    ctx = HarnessTurnContext(session_id="fresh-offered", user_message=message)
    offered = {t["function"]["name"] for t in select_openai_tools(reg, ctx)}
    assert tools <= offered
