"""Lightweight per-turn tool scoping to keep prompt schemas compact for smaller local models.

Trims the 33-tool registry (~4,600 tokens) down to the ~8-14 tools relevant to
the current turn (~1,600-2,200 tokens), cutting TTFT and preventing tool confusion
on 3B-active local models like `nemotron35` without ever hard-routing prompts.
"""
from __future__ import annotations

import re
from typing import Any, Dict, List, Set, Tuple

from app.lib.crypto_patterns import CRYPTO_WORD_RE
from app.harness.hooks import HarnessTurnContext
from app.harness.registry import ToolRegistry

_ALWAYS_CORE: Tuple[str, ...] = (
    "web_search",
    "get_news",
    "read_web_page",
    "canvas_upsert_widget",
    "canvas_remove_widget",
    "canvas_read",
    "get_images",
)

_FINANCE_TOOLS: Tuple[str, ...] = (
    "market_briefing", "stock_analysis", "market_screener",
    "trading_portfolio", "smart_money_and_macro", "crypto_quote",
)
_MUSIC_TOOLS: Tuple[str, ...] = ("music_play", "music_search", "music_browse")

_DOMAIN_RULES: Tuple[Tuple[re.Pattern[str], Tuple[str, ...]], ...] = (
    (
        re.compile(
            r"\b(stock|stocks|market|markets|ticker|tickers|spy|qqq|nasdaq|dow|s&p|vix|"
            r"portfolio|watchlist|screener|earnings|fed|inflation|yield|macro|congress|insider|whale|buy|sell|bull|bear|"
            r"nvda|aapl|msft|tsla|amzn|meta|goog|googl|amd|pltr|briefing|finance|trading)\b|\$[a-z]{1,5}\b",
            re.I,
        ),
        _FINANCE_TOOLS,
    ),
    (
        CRYPTO_WORD_RE,
        ("crypto_quote", "market_briefing"),
    ),
    (
        re.compile(
            r"\b(youtube|video|videos|watch|wallgarden|channel|channels|subscribe|queue|trailer|clip|stream|"
            r"fox\s*news|cnn|msnbc|cnbc|bloomberg|bbc|sky\s*news|live\s*tv|something\s+to\s+watch)\b",
            re.I,
        ),
        ("youtube_search", "wallgarden_library", "wallgarden_discover", "wallgarden_sync"),
    ),
    (
        re.compile(
            r"\b(music|play|song|songs|track|tracks|playlist|playlists|favorite|favorites|favourites|album|"
            r"artist|walkman|radio|mix|smart\s*mix|flow[- ]state|morning[- ]mix|late[- ]night|rediscovery|"
            r"discovery[- ]weekly|youtube[- ]likes|lo-?fi|jazz|hip[- ]?hop|rock|listen|audio|shuffle)\b",
            re.I,
        ),
        _MUSIC_TOOLS,
    ),
    (
        re.compile(r"\b(note|notes|journal|obsidian|save\s+this|remember|link\s+notes?|my\s+notes)\b", re.I),
        ("notes_search", "notes_list", "notes_get", "notes_create", "notes_update", "notes_link"),
    ),
    (
        re.compile(r"\b(weather|forecast|temperature|rain|snow|humid|wind|degrees|celsius|fahrenheit)\b", re.I),
        ("get_weather",),
    ),
    (
        re.compile(
            r"\b(score|scores|game|games|nfl|nba|mlb|nhl|ufc|mma|soccer|premier\s+league|standings|playoffs?|match)\b",
            re.I,
        ),
        ("get_sports_scores",),
    ),
    (
        re.compile(
            r"\b(app|apps|portal|docker|container|containers|service|services|start\s+cycle|stop\s+cycle|"
            r"restart|dashboard|hub)\b|\b(?:open|launch)\s+\w+",
            re.I,
        ),
        ("apps_list", "apps_open", "apps_execute_action"),
    ),
    (
        re.compile(r"\b(watch|watches|alert|alerts|notify|monitor|remind|reminder|cron|every\s+\d+)\b", re.I),
        ("watches_list", "watches_cancel"),
    ),
    (
        re.compile(r"\b(custom\s+widget|html|dom|css|selector|modify|edit\s+widget|widget\s+types?)\b", re.I),
        ("canvas_modify_dom", "list_widget_types"),
    ),
)


def _intent_domain_tools(text: str) -> Set[str]:
    """Tools for asks recognized by the shared JARVIS intent predicates.

    The regex table above predates the deterministic skill vocabulary, so
    broader music verbs ("put on Beethoven") and equity tickers ("chart NFLX")
    would otherwise drop their fallback tools. The predicates are stdlib-only.
    """
    names: Set[str] = set()
    if not (text or "").strip():
        return names
    try:
        from app.jarvis_intent import has_ticker_token, is_finance_chart_prompt, is_music_prompt
    except Exception:
        return names
    if is_music_prompt(text):
        names.update(_MUSIC_TOOLS)
    if is_finance_chart_prompt(text) or has_ticker_token(text):
        names.update(_FINANCE_TOOLS)
    return names


def select_tool_names_for_turn(ctx: HarnessTurnContext, *, history_summary: str = "") -> Set[str]:
    """Return the relevant subset of registered tool names for this turn (including recent context)."""
    selected: Set[str] = set(_ALWAYS_CORE)
    recent_hist = "\n".join((history_summary or "").splitlines()[-4:])
    text = f"{ctx.user_message or ''} {ctx.focus_widget_id or ''} {recent_hist} {ctx.canvas_context_block[:400]}"
    for pattern, names in _DOMAIN_RULES:
        if pattern.search(text):
            selected.update(names)
    selected.update(_intent_domain_tools(ctx.user_message or ""))
    if ctx.focus_widget_id:
        selected.add("canvas_modify_dom")
    return selected


def select_openai_tools(
    registry: ToolRegistry,
    ctx: HarnessTurnContext,
    *,
    history_summary: str = "",
) -> List[Dict[str, Any]]:
    """Return OpenAI tool schemas scoped to this turn while preserving registry order."""
    wanted = select_tool_names_for_turn(ctx, history_summary=history_summary)
    return [t for t in registry.openai_tools() if t.get("function", {}).get("name") in wanted]
