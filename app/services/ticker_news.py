"""Fast deterministic single-ticker stock news card builder.

Combines stored `trading_bot` ticker news with live news fallback and Google
News stub resolution, then runs the shared grounded news editor pipeline.
"""
from __future__ import annotations

import logging
import re
from typing import Any, Dict, List, Optional

from app.fast_prompts import is_valid_publisher_url, news_instruction, news_link_resolution_turn
from app.news_builder_helpers import (
    apply_news_editor_and_backfill,
    attach_overview_subtitle,
    build_news_source_lines,
    is_shopping_deals_story,
    summarize_sources_individually,
)

logger = logging.getLogger("html_notes.services.ticker_news")

_SUMMARY_TIMEOUT_S = 12.0
_BACKFILL_BUDGET_S = 5.0


def _fallback_overview(ticker: str, items: List[Dict[str, Any]], host_of) -> str:
    parts = []
    for it in items[:3]:
        title = str(it.get("title") or "").strip()
        pub = str(it.get("meta") or host_of(str(it.get("url") or ""))).strip()
        if title:
            parts.append(f"{title} ({pub})" if pub else title)
    if not parts:
        return ""
    return f"Latest {ticker} headlines: " + "; ".join(parts) + "."


def _brand(name):
    company = re.split(r"[, ]+(?:Inc|Corporation|Corp|Ltd|Holdings|plc|Group)\b", name, flags=re.I)[0]
    return re.sub(r"(?:\s+&\s+Co|\s+Co|\.com)\.?$", "", company, flags=re.I).strip(" .,")


async def _ticker_sources(main, sym, rows, company_name=""):
    """Supplement loosely tagged feeds with company-specific publisher headlines."""
    def relevant(items, terms):
        names = re.compile(r"\b(?:" + "|".join(map(re.escape, terms)) + r")\b", re.I)
        by_title = {}
        seen = set()
        for item in items:
            if not isinstance(item, dict) or not is_valid_publisher_url(item.get("url")):
                continue
            title = (item.get("title") or "").strip()
            if not names.search(title) or is_shopping_deals_story(item) or item["url"] in seen:
                continue
            seen.add(item["url"])
            by_title.setdefault(title.casefold(), item)
        return list(by_title.values())

    terms = [sym]
    brand = _brand(company_name)
    if brand:
        terms.append(brand)
    selected = relevant(rows, terms)
    if len(selected) >= 3:
        return selected
    try:
        live = await main.stock_news(sym, limit=15) or {}
    except Exception as exc:
        logger.warning("Ticker headline lookup unavailable for %s: %s", sym, exc)
        live = {}
    for quote in live.get("matches") or []:
        if quote.get("symbol") == sym and quote.get("name"):
            company = _brand(quote["name"])
            if company:
                terms.append(company)
    pool = [*(live.get("news") or []), *rows]
    selected = relevant(pool, terms)
    if len(selected) < 3:
        try:
            extra = await main.news_search(f"{terms[-1]} stock", limit=10, category="business", country="us")
        except Exception as exc:
            logger.warning("News search unavailable for %s: %s", sym, exc)
            return selected
        selected = relevant([*pool, *(extra or [])], terms)
    return selected


@news_link_resolution_turn
async def build_ticker_news_card(ticker: str, query: str = "") -> Optional[Dict[str, Any]]:
    """Build a resolved, grounded single-ticker stock news `data_card`."""
    import app.main as main
    from app.llm import fast_llm_json
    from app.services.hub.trading_hub import trading_hub
    from app.services.search import resolve_google_news_links

    sym = (ticker or "").strip().upper().lstrip("$")
    if not sym:
        return None
    raw_items = await trading_hub.get_ticker_news_items(sym, limit=10)
    raw_items = await _ticker_sources(main, sym, raw_items or [])
    host_of = main._host_of
    clean_items = [
        main._normalise_news_item({**it, "snippet": it.get("snippet") or it.get("summary") or ""})
        for it in (raw_items or [])
        if isinstance(it, dict)
        and is_valid_publisher_url(it.get("url"))
        and not is_shopping_deals_story(it)
    ]
    if len(clean_items) < 3:
        return None

    selected = clean_items[:6]
    backup_pool = clean_items[6:]
    section_label = getattr(main, "_SECTION_LABEL", {})
    source_lines = build_news_source_lines(
        selected, general=False, finance=True, section_label=section_label
    )
    instruction, max_tokens = news_instruction(
        "financial news editor", f"{sym} stock", general=False, finance=True, source_lines=source_lines
    )
    data = await fast_llm_json(
        instruction,
        max_tokens=max_tokens,
        endpoint_timeout=_SUMMARY_TIMEOUT_S,
        race=True,
    )

    out_items, overview = await apply_news_editor_and_backfill(
        selected,
        backup_pool,
        data or {},
        general=False,
        finance=True,
        gated=False,
        topic=f"{sym} stock",
        display=f"{sym} stock",
        summarize_fn=summarize_sources_individually,
        backfill_budget_s=_BACKFILL_BUDGET_S,
        strip_cites=main._strip_citation_markers,
        grounded_fn=main._overview_is_grounded,
        section_label=section_label,
        resolve_fn=resolve_google_news_links,
    )
    valid_out = [it for it in out_items if is_valid_publisher_url(it.get("url"))]
    if len(valid_out) < 3:
        # The editor can discard good sources. Preserve their original titles and URLs.
        valid_out = selected
        overview = ""
    if len(overview) < 120:
        overview = _fallback_overview(sym, valid_out, host_of)
    if len(overview) < 120:
        return None

    hosts = list(dict.fromkeys(host_of(it["url"]) for it in valid_out if host_of(it["url"])))[:3]
    subtitle = f"{len(valid_out)} stories · {', '.join(hosts)}" if hosts else f"{len(valid_out)} stories"
    return attach_overview_subtitle(
        {
            "title": f"{sym} Stock News",
            "subtitle": subtitle,
            "icon": "newspaper",
            "answer": overview,
            "items": valid_out,
        },
        overview,
    )
