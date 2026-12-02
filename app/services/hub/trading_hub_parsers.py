"""Pure parsing & normalization helpers for TradingHub (keeps trading_hub.py small & focused)."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Set, Tuple

from app.harness.safety import filter_and_rank_news_items

MAJOR_MARKET_TICKERS = frozenset({
    "SPY", "QQQ", "DIA", "IWM", "^GSPC", "^IXIC", "^DJI", "^VIX", "^TNX",
    "AAPL", "MSFT", "NVDA", "AMZN", "GOOGL", "GOOG", "META", "TSLA", "AVGO",
    "BRK.B", "JPM", "LLY", "V", "UNH", "XOM", "MA", "COST", "HD", "PG",
    "JNJ", "NFLX", "AMD", "INTC", "ORCL", "CRM", "WMT", "BAC", "GS", "PLTR",
})


def parse_iso_dt(raw: Any) -> Optional[datetime]:
    if not raw:
        return None
    if isinstance(raw, datetime):
        return raw if raw.tzinfo else raw.replace(tzinfo=timezone.utc)
    text = str(raw).strip()
    if not text:
        return None
    try:
        dt = datetime.fromisoformat(text.replace(" UTC", "+00:00").replace("Z", "+00:00"))
        return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
    except Exception:
        return None


def is_recent(raw_ts: Any, hours: int) -> bool:
    dt = parse_iso_dt(raw_ts)
    if dt is None:
        return True
    cutoff = datetime.now(timezone.utc) - timedelta(hours=max(1, hours))
    return dt >= cutoff


def partition_tape_quotes(quotes: list) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]], Set[str]]:
    """Split tape quotes into major indices/macro vs personal watchlist/position quotes."""
    indices_and_macro: List[Dict[str, Any]] = []
    watchlist_quotes: List[Dict[str, Any]] = []
    watchlist_tickers: Set[str] = set()
    for q in quotes or []:
        if not isinstance(q, dict):
            continue
        kind = str(q.get("kind") or "").lower()
        chg = q.get("change_pct")
        entry = {
            "ticker": q.get("ticker"),
            "label": q.get("label") or q.get("ticker"),
            "kind": kind,
            "price": q.get("price"),
            "change_pct": round(float(chg), 2) if isinstance(chg, (int, float)) else None,
            "as_of": q.get("as_of"),
        }
        if kind in ("position", "watch"):
            watchlist_quotes.append(entry)
            if q.get("ticker"):
                watchlist_tickers.add(str(q["ticker"]).upper())
        else:
            indices_and_macro.append(entry)
    return indices_and_macro, watchlist_quotes, watchlist_tickers


def extract_latest_briefing(items: list, *, include_count: bool = False) -> Optional[Dict[str, Any]]:
    if not items or not isinstance(items[0], dict):
        return None
    row = items[0]
    out: Dict[str, Any] = {
        "created_at": row.get("created_at"),
        "report_content": str(row.get("report_content") or "")[:2400],
    }
    if include_count:
        out["article_count"] = row.get("article_count")
    return out


def normalize_tape_headlines(headlines: list, hours: int) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    for h in headlines or []:
        if not isinstance(h, dict) or not h.get("title"):
            continue
        if not is_recent(h.get("published_at"), max(hours, 48)):
            continue
        out.append({
            "title": str(h.get("title") or "").strip(),
            "publisher": str(h.get("publisher") or "Market News").strip(),
            "published": str(h.get("published_at") or ""),
            "url": str(h.get("url") or ""),
            "summary": str(h.get("summary") or h.get("llm_summary") or "").strip()[:500],
            "tickers": [str(t).upper() for t in (h.get("tickers") or []) if t],
            "origin": "trading_bot_db",
        })
    return out


def split_market_and_watchlist_headlines(
    raw_headlines: List[Dict[str, Any]],
    watchlist_tickers: Set[str],
) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    """Keep obscure small-cap watchlist news isolated from the broad market headline feed."""
    market_headlines: List[Dict[str, Any]] = []
    watchlist_highlights: List[Dict[str, Any]] = []
    for item in filter_and_rank_news_items(raw_headlines):
        item_tickers = set(item.get("tickers") or [])
        is_small_watchlist_only = bool(
            item_tickers and item_tickers.issubset(watchlist_tickers) and not (item_tickers & MAJOR_MARKET_TICKERS)
        )
        if is_small_watchlist_only:
            watchlist_highlights.append(item)
        else:
            market_headlines.append(item)
    return market_headlines, watchlist_highlights


def merge_deduped_headlines(base: List[Dict[str, Any]], additions: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    seen_urls = {it.get("url") for it in base if it.get("url")}
    seen_titles = {it.get("title", "").lower()[:60] for it in base}
    merged = list(base)
    for lv in filter_and_rank_news_items(additions):
        u = lv.get("url") or ""
        tkey = (lv.get("title") or "").lower()[:60]
        if (u and u in seen_urls) or (tkey and tkey in seen_titles):
            continue
        seen_urls.add(u)
        seen_titles.add(tkey)
        merged.append(lv)
    return merged


def normalize_ticker_news(rows: list, limit: int = 10) -> List[Dict[str, Any]]:
    cleaned = [
        {
            "title": n.get("title", ""),
            "publisher": n.get("publisher") or n.get("source") or "News",
            "published": str(n.get("published_at") or n.get("published") or ""),
            "url": n.get("url") or "",
            "summary": str(n.get("llm_summary") or n.get("summary") or "")[:600],
        }
        for n in rows or []
        if isinstance(n, dict) and n.get("title")
    ]
    return filter_and_rank_news_items(cleaned)[:limit]


def compact_regime(regime: Any) -> Dict[str, Any]:
    if not isinstance(regime, dict):
        return {}
    keep = (
        "regime_label", "label", "date", "vix_level", "yield_2y", "yield_10y",
        "yield_2y10y_spread", "dollar_index", "breadth_sp500", "sp500_level",
    )
    out = {k: regime[k] for k in keep if k in regime and regime[k] is not None}
    return out or {k: v for k, v in list(regime.items())[:8]}


def compact_heatmap(heatmap: Any) -> Any:
    if isinstance(heatmap, list):
        return heatmap[:11]
    if isinstance(heatmap, dict):
        sectors = heatmap.get("sectors") or heatmap.get("items")
        if isinstance(sectors, list):
            return sectors[:11]
    return heatmap


def compact_dossier(dossier: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    if not isinstance(dossier, dict):
        return None
    return {
        "ticker": dossier.get("ticker"),
        "lifecycle_state": dossier.get("lifecycle_state"),
        "canonical_thesis": str(dossier.get("canonical_thesis") or "")[:1200],
        "open_questions": (dossier.get("open_questions") or [])[:5],
        "updated_at": dossier.get("updated_at"),
    }


def compact_social(reddit_posts: list, yt_items: list) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    reddit = [
        {"subreddit": r.get("subreddit"), "title": r.get("title"), "score": r.get("score"), "sentiment": r.get("sentiment_score")}
        for r in reddit_posts[:6]
        if isinstance(r, dict)
    ]
    youtube = [
        {"channel": y.get("channel"), "title": y.get("title"), "summary": str(y.get("summary") or "")[:400], "video_id": y.get("video_id")}
        for y in yt_items[:4]
        if isinstance(y, dict)
    ]
    return reddit, youtube
