"""Fast deterministic single-ticker stock news card builder.

Combines stored `trading_bot` ticker news with live news fallback and Google
News stub resolution, then summarizes with one fast adaptive local LLM pass.
"""
from __future__ import annotations

import logging
from typing import Any, Dict, List, Optional
from urllib.parse import urlparse

from app.fast_prompts import news_instruction, news_link_resolution_turn
from app.news_builder_helpers import (
    attach_overview_subtitle,
    build_news_source_lines,
    is_diagnostic_summary,
    is_shopping_deals_story,
)

logger = logging.getLogger("html_notes.services.ticker_news")

_SUMMARY_TIMEOUT_S = 12.0


def _host_of(url: str) -> str:
    try:
        return (urlparse(url).hostname or "").lower().removeprefix("www.")
    except Exception:
        return ""


def _valid_publisher_url(url: Any) -> bool:
    u = str(url or "").strip()
    return u.startswith(("http://", "https://")) and "news.google.com/" not in u.lower()


def _fallback_overview(ticker: str, items: List[Dict[str, Any]]) -> str:
    parts = []
    for it in items[:3]:
        title = str(it.get("title") or "").strip()
        pub = str(it.get("publisher") or _host_of(str(it.get("url") or ""))).strip()
        if title:
            parts.append(f"{title} ({pub})" if pub else title)
    if not parts:
        return ""
    return f"Latest {ticker} headlines: " + "; ".join(parts) + "."


def _to_card_item(src: Dict[str, Any], title: str = "", summary: str = "") -> Dict[str, Any]:
    url = str(src.get("url") or "").strip()
    return {
        "title": (title or str(src.get("title") or "")).strip()[:160],
        "description": (summary or str(src.get("summary") or "")).strip()[:320],
        "url": url,
        "meta": str(src.get("publisher") or _host_of(url) or "").strip(),
        "date": str(src.get("published") or "").strip(),
    }


def _merge_llm_news_items(
    data: Any, source_items: List[Dict[str, Any]]
) -> tuple[str, List[Dict[str, Any]]]:
    overview = ""
    card_items: List[Dict[str, Any]] = []
    if isinstance(data, dict):
        cand_overview = str(data.get("overview") or "").strip()
        if cand_overview and not is_diagnostic_summary(cand_overview):
            overview = cand_overview
        used_indices: set[int] = set()
        for entry in data.get("items") or []:
            if not isinstance(entry, dict):
                continue
            idx = entry.get("index")
            if isinstance(idx, int) and 0 <= idx < len(source_items) and idx not in used_indices:
                used_indices.add(idx)
                card_items.append(
                    _to_card_item(
                        source_items[idx],
                        title=str(entry.get("title") or ""),
                        summary=str(entry.get("summary") or ""),
                    )
                )

    seen_urls = {it["url"] for it in card_items}
    for src in source_items:
        if len(card_items) >= 6:
            break
        if src["url"] not in seen_urls:
            seen_urls.add(src["url"])
            card_items.append(_to_card_item(src))
    return overview, card_items


@news_link_resolution_turn
async def build_ticker_news_card(ticker: str, query: str = "") -> Optional[Dict[str, Any]]:
    """Build a resolved, grounded single-ticker stock news `data_card`."""
    from app.llm import fast_llm_json
    from app.services.hub.trading_hub import trading_hub

    sym = (ticker or "").strip().upper().lstrip("$")
    if not sym:
        return None
    raw_items = await trading_hub.get_ticker_news_items(sym, limit=8)
    clean_items = [
        it for it in (raw_items or [])
        if isinstance(it, dict)
        and _valid_publisher_url(it.get("url"))
        and not is_shopping_deals_story(it)
    ]
    if len(clean_items) < 3:
        return None

    source_items = clean_items[:8]
    source_lines = build_news_source_lines(
        [
            {
                "title": it.get("title", ""),
                "snippet": it.get("summary", ""),
                "url": it.get("url", ""),
                "meta": it.get("publisher") or _host_of(str(it.get("url") or "")),
            }
            for it in source_items
        ],
        host_of=_host_of,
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

    overview, card_items = _merge_llm_news_items(data, source_items)
    if len(card_items) < 3:
        return None
    if len(overview) < 120:
        overview = _fallback_overview(sym, source_items)
    if len(overview) < 120:
        return None

    hosts = list(dict.fromkeys(_host_of(it["url"]) for it in card_items if _host_of(it["url"])))[:3]
    subtitle = f"{len(card_items)} stories · {', '.join(hosts)}" if hosts else f"{len(card_items)} stories"
    return attach_overview_subtitle(
        {
            "title": f"{sym} Stock News",
            "subtitle": subtitle,
            "icon": "newspaper",
            "answer": overview,
            "items": card_items,
        },
        overview,
    )
