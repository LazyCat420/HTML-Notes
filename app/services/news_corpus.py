"""Read-only MongoDB fallback for the trading_bot database.

Primary access flows through `trading-client` (:8888/api/v1/*) via `trading_hub.py`;
this module provides a fail-open read-only fallback directly against MongoDB
(`trading_bot.news_articles`, `morning_briefings`, `flash_briefings`, `market_regime`)
if `trading-client` is restarting or unreachable.
"""
from __future__ import annotations

import logging
import os
import re
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional

logger = logging.getLogger(__name__)

_MONGO_HOST = os.getenv("MONGO_HOST", "10.0.0.16:27017")
_MONGO_DB = os.getenv("MONGO_DB", "trading_bot")
_MONGO_COL = os.getenv("MONGO_NEWS_COL", "news_articles")


def _mongo_uri() -> str:
    uri = os.getenv("MONGO_URI")
    if uri:
        return uri
    from urllib.parse import quote

    user = os.getenv("MONGO_USER", "sun")
    pw = quote(os.getenv("MONGO_PASSWORD", ""))
    return (
        "mongodb://" + user + ":" + pw + "@" + _MONGO_HOST
        + "/?directConnection=true&authSource=admin"
    )


_client = None
_coll = None


def _db():
    global _client
    if _client is None:
        from pymongo import MongoClient

        _client = MongoClient(_mongo_uri(), serverSelectionTimeoutMS=3000)
    return _client[_MONGO_DB]


def _collection():
    global _coll
    if _coll is None:
        _coll = _db()[_MONGO_COL]
    return _coll


_TAG_RE = re.compile(r"<[^>]+>")


def _clean(text: str) -> str:
    return _TAG_RE.sub("", text or "").strip()


def _build_corpus_clauses(query: str, tickers: Optional[list]) -> list:
    clauses = []
    if tickers:
        clean_tickers = [t.upper() for t in tickers if t]
        if clean_tickers:
            clauses.append({"ticker": {"$in": clean_tickers}})
    if query:
        words = [re.escape(w) for w in query.split() if len(w) > 2]
        if words:
            clauses.append({"title": {"$regex": "|".join(words), "$options": "i"}})
    return clauses


def _normalize_corpus_row(r: dict) -> Optional[dict]:
    title = _clean(r.get("title") or "")
    url = r.get("url") or ""
    if not title or not url:
        return None
    pub = r.get("published_at")
    preferred_summary = _clean(r.get("llm_summary") or r.get("summary") or "")
    return {
        "title": title[:200],
        "publisher": _clean(r.get("publisher") or r.get("source") or "corpus"),
        "published": pub.strftime("%Y-%m-%d %H:%M UTC") if isinstance(pub, datetime) else str(pub or ""),
        "url": url,
        "summary": preferred_summary[:4000],
        "related_tickers": [r["ticker"]] if r.get("ticker") else [],
        "source_origin": "trading_bot_mongo",
    }


def corpus_news(
    query: str = "",
    tickers: Optional[list] = None,
    hours: int = 48,
    limit: int = 10,
) -> list:
    """Recent quality-gated articles from `trading_bot.news_articles`, newest first.

    Prefers `llm_summary` over raw `summary` (matching trading-client's chat_context.py).
    Fail-open: any connection error returns [].
    """
    clauses = _build_corpus_clauses((query or "").strip(), tickers)
    if not clauses:
        return []
    try:
        col = _collection()
        since = datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(hours=hours)
        rows = list(
            col.find(
                {"$or": clauses, "quality_status": "ok", "published_at": {"$gte": since}},
                {
                    "title": 1, "publisher": 1, "source": 1, "published_at": 1,
                    "url": 1, "summary": 1, "llm_summary": 1, "ticker": 1,
                },
            )
            .sort([("published_at", -1), ("llm_summary", -1)])
            .limit(limit * 2)
        )
    except Exception as e:
        logger.info("[NEWS] corpus fetch unavailable: %s", e)
        return []

    seen: set = set()
    out: list = []
    for r in rows:
        item = _normalize_corpus_row(r)
        if not item or item["url"] in seen:
            continue
        seen.add(item["url"])
        out.append(item)
        if len(out) >= limit:
            break
    logger.info("[NEWS] corpus -> %d articles (%r, last %dh)", len(out), tickers or query, hours)
    return out


def corpus_briefings_and_regime() -> Dict[str, Any]:
    """Read latest morning/flash briefings & market regime directly from `trading_bot` MongoDB."""
    out: Dict[str, Any] = {"morning_briefing": None, "flash_briefing": None, "regime": None}
    try:
        db = _db()
        mb = db["morning_briefings"].find_one({}, {"report_content": 1, "created_at": 1, "tickers_evaluated": 1}, sort=[("created_at", -1)])
        if mb:
            out["morning_briefing"] = {
                "created_at": str(mb.get("created_at") or ""),
                "report_content": str(mb.get("report_content") or "")[:3000],
            }
        fb = db["flash_briefings"].find_one({}, {"report_content": 1, "created_at": 1, "source_urls": 1}, sort=[("created_at", -1)])
        if fb:
            out["flash_briefing"] = {
                "created_at": str(fb.get("created_at") or ""),
                "report_content": str(fb.get("report_content") or "")[:3000],
                "source_urls": fb.get("source_urls") or [],
            }
        reg = db["market_regime"].find_one({}, sort=[("date", -1)])
        if reg:
            reg.pop("_id", None)
            out["regime"] = {k: str(v) if isinstance(v, datetime) else v for k, v in reg.items()}
    except Exception as e:
        logger.info("[NEWS] MongoDB briefings/regime fallback unavailable: %s", e)
    return out
