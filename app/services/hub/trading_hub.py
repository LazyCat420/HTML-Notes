"""Stored-first Trading & Market News Hub connector.

Reads curated `trading_bot` MongoDB datasets FIRST via `trading-client:8888/api/v1/*`
(with direct read-only MongoDB fallback if `:8888` is unreachable) and ONLY hits
live external news/Yahoo providers when stored data is stale, sparse, or the ticker
is untracked.
"""
from __future__ import annotations

import asyncio
import logging
import os
import time
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple

import httpx

from app.services.hub.trading_hub_parsers import (
    compact_dossier,
    compact_heatmap,
    compact_regime,
    compact_social,
    extract_latest_briefing,
    merge_deduped_headlines,
    normalize_tape_headlines,
    normalize_ticker_news,
    partition_tape_quotes,
    split_market_and_watchlist_headlines,
)

logger = logging.getLogger("html_notes.hub.trading")


def _normalize_live_finnews(rows: Any) -> List[Dict[str, Any]]:
    if not isinstance(rows, list):
        return []
    return [
        {
            "title": r.get("title", ""),
            "publisher": r.get("publisher", "FinNews"),
            "published": r.get("published", ""),
            "url": r.get("url", ""),
            "summary": r.get("og_desc") or r.get("summary") or "",
            "tickers": r.get("related_tickers") or [],
            "origin": "live_finnews",
        }
        for r in rows
        if r.get("title") and r.get("url")
    ]


def _normalize_live_las_news(rows: Any) -> List[Dict[str, Any]]:
    if not isinstance(rows, list):
        return []
    return [
        {
            "title": r.get("title", ""),
            "publisher": r.get("source") or r.get("publisher") or r.get("meta") or "News",
            "published": r.get("date") or r.get("published") or "",
            "url": r.get("url", ""),
            "summary": r.get("snippet") or r.get("summary") or "",
            "tickers": [],
            "origin": "live_news_search",
        }
        for r in rows
        if r.get("title") and r.get("url")
    ]


def _safe_dict(val: Any) -> Dict[str, Any]:
    return val if isinstance(val, dict) and not val.get("detail") else {}


def _safe_list(val: Any) -> list:
    return val if isinstance(val, list) else []


def _extract_verdicts(val: Any) -> list:
    if isinstance(val, list):
        return val
    return val.get("verdicts", []) if isinstance(val, dict) else []


from app.services.hub.base import BaseHubClient


class TradingHub(BaseHubClient):
    """Stored-first financial data client backed by `trading-client:8888` + MongoDB fallback."""

    def __init__(self, base_url: Optional[str] = None) -> None:
        super().__init__(
            "trading-client",
            base_url,
            config_attr="TRADING_CLIENT_URL",
            env_var="TRADING_CLIENT_URL",
            default_url="http://10.0.0.16:8888",
        )
        self._screener_cache: Dict[Tuple[Any, ...], Tuple[float, Dict[str, Any]]] = {}

    def invalidate_cache(self) -> None:
        super().invalidate_cache()
        self._screener_cache.clear()

    async def _load_mongo_market_fallback(
        self,
        hours: int,
        limit: int,
    ) -> Tuple[Optional[Dict[str, Any]], Optional[Dict[str, Any]], Any, List[Dict[str, Any]]]:
        from app.services.news_corpus import corpus_briefings_and_regime, corpus_news

        mongo_meta = await asyncio.to_thread(corpus_briefings_and_regime)
        mongo_rows = await asyncio.to_thread(
            corpus_news, query="stock market S&P Nasdaq Fed earnings", hours=max(hours, 48), limit=limit * 2
        )
        headlines = [
            {
                "title": r.get("title", ""),
                "publisher": r.get("publisher", "corpus"),
                "published": r.get("published", ""),
                "url": r.get("url", ""),
                "summary": r.get("summary", "")[:500],
                "tickers": [str(t).upper() for t in (r.get("related_tickers") or []) if t],
                "origin": "trading_bot_mongo_fallback",
            }
            for r in (mongo_rows or [])
        ]
        return mongo_meta.get("morning_briefing"), mongo_meta.get("flash_briefing"), mongo_meta.get("regime"), headlines

    async def _fetch_stored_market_views(self) -> Tuple[Dict[str, Any], list, list, Dict[str, Any], Any]:
        tape_res, morning_res, flash_res, regime_res, heatmap_res = await asyncio.gather(
            self._get_json("/api/v1/tape", timeout=8.0),
            self._get_json("/api/v1/dashboard/morning-briefing/recent", timeout=6.0),
            self._get_json("/api/v1/dashboard/flash-briefings/recent", timeout=6.0),
            self._get_json("/api/v1/sectors/market-regime", timeout=6.0),
            self._get_json("/api/v1/sectors/heatmap", timeout=8.0),
            return_exceptions=True,
        )
        tape = tape_res if isinstance(tape_res, dict) else {}
        regime = (regime_res.get("regime") if isinstance(regime_res, dict) else None) or tape.get("regime") or {}
        heatmap = heatmap_res if isinstance(heatmap_res, (dict, list)) else None
        return tape, _safe_list(morning_res), _safe_list(flash_res), regime, heatmap

    async def _maybe_augment_live_headlines(
        self,
        market_headlines: List[Dict[str, Any]],
        provenance: List[str],
        limit: int,
    ) -> Tuple[List[Dict[str, Any]], bool]:
        if len(market_headlines) >= 5:
            return market_headlines, False
        live_items = await self._fetch_live_market_news(limit=limit)
        if not live_items:
            return market_headlines, False
        provenance.append("live_fallback")
        return merge_deduped_headlines(market_headlines, live_items), True

    async def get_market_briefing(
        self,
        *,
        hours: int = 24,
        include_watchlist: bool = True,
        limit: int = 10,
    ) -> Dict[str, Any]:
        """Daily US stock market & finance news — stored MongoDB first, live fallback only if stale/sparse."""
        tape, morning_list, flash_list, regime, heatmap = await self._fetch_stored_market_views()
        provenance = ["trading_bot_db"] if any((tape, morning_list, flash_list)) else []
        indices_and_macro, watchlist_quotes, watchlist_tickers = partition_tape_quotes(tape.get("quotes") or [])
        latest_morning = extract_latest_briefing(morning_list)
        latest_flash = extract_latest_briefing(flash_list, include_count=True)
        raw_headlines = normalize_tape_headlines(tape.get("headlines") or [], hours)

        if not any((raw_headlines, latest_morning, latest_flash)):
            latest_morning, latest_flash, fb_r, fb_h = await self._load_mongo_market_fallback(hours, limit)
            regime = regime or fb_r
            raw_headlines.extend(fb_h)
            if latest_morning or fb_h:
                provenance.append("trading_bot_mongo_fallback")

        market_headlines, watchlist_highlights = split_market_and_watchlist_headlines(raw_headlines, watchlist_tickers)
        market_headlines, used_live_fallback = await self._maybe_augment_live_headlines(market_headlines, provenance, limit)

        result: Dict[str, Any] = {
            "source": "+".join(dict.fromkeys(provenance)) or "empty",
            "used_live_fallback": used_live_fallback,
            "session_date": tape.get("session_date") or datetime.now(timezone.utc).strftime("%Y-%m-%d"),
            "indices_and_macro": indices_and_macro[:12],
            "market_regime": compact_regime(regime),
            "latest_flash_briefing": latest_flash,
            "latest_morning_briefing": latest_morning,
            "market_headlines": market_headlines[:limit],
            "sector_heatmap_summary": compact_heatmap(heatmap),
        }
        if include_watchlist:
            result["watchlist_highlights"] = {
                "note": "Secondary personal watchlist & portfolio section (separate from broad US market headlines).",
                "quotes": watchlist_quotes[:10],
                "headlines": watchlist_highlights[:5],
            }
        return result

    async def _fetch_live_market_news(self, limit: int = 8) -> List[Dict[str, Any]]:
        """Live market-news fallback (ONLY invoked when stored MongoDB data is sparse/stale)."""
        import app.main as main

        fin_res, las_res = await asyncio.gather(
            main._finnews_articles(query="US stock market today", tickers=["SPY", "QQQ"], limit=limit),
            main.news_search("US stock market", limit=limit, category="business", country="us"),
            return_exceptions=True,
        )
        return _normalize_live_finnews(fin_res) + _normalize_live_las_news(las_res)

    async def _resolve_and_clean_ticker_news(self, items: List[Dict[str, Any]], limit: int = 10) -> List[Dict[str, Any]]:
        from app.fast_prompts import is_google_news_stub, is_valid_publisher_url
        from app.news_builder_helpers import replace_or_strip_google_news_stubs
        from app.services.search import resolve_google_news_links

        head = list(items[:limit])
        backup = list(items[limit:])
        if any(is_google_news_stub(str(it.get("url") or "")) for it in head):
            try:
                await resolve_google_news_links(head)
            except Exception as exc:
                logger.debug("Ticker news stub resolve skipped: %s", exc)
        await replace_or_strip_google_news_stubs(head, backup, resolve_fn=resolve_google_news_links)
        valid = [it for it in head if is_valid_publisher_url(it.get("url"))]
        other = [it for it in head if not is_valid_publisher_url(it.get("url"))]
        return (valid + other)[:limit]

    async def _supplement_ticker_news(
        self, sym: str, stored_news: list, sources_used: List[str]
    ) -> List[Dict[str, Any]]:
        import app.main as main
        from app.fast_prompts import is_valid_publisher_url

        if not stored_news:
            from app.services.news_corpus import corpus_news

            mongo_rows = await asyncio.to_thread(corpus_news, tickers=[sym], hours=72, limit=10)
            if mongo_rows:
                stored_news = mongo_rows
                sources_used.append("trading_bot_mongo_fallback")

        clean_news = normalize_ticker_news(stored_news, limit=12)
        if len(clean_news) < 3:
            try:
                live = await main.stock_news(sym, limit=6)
                live_items = live.get("news") or []
                if live_items:
                    sources_used.append("live_news_fallback")
                    clean_news = merge_deduped_headlines(clean_news, normalize_ticker_news(live_items, limit=6))
            except Exception as e:
                logger.debug("Live stock_news fallback failed for %s: %s", sym, e)

        clean_news = await self._resolve_and_clean_ticker_news(clean_news, limit=12)
        valid_links = [it for it in clean_news if is_valid_publisher_url(it.get("url"))]
        if len(valid_links) < 3:
            try:
                las_rows = await main.news_search(f"{sym} stock", limit=6, category="business", country="us")
                if las_rows:
                    sources_used.append("live_news_search_fallback")
                    extra = _normalize_live_las_news(las_rows)
                    clean_news = merge_deduped_headlines(valid_links, extra) + [
                        it for it in clean_news if not is_valid_publisher_url(it.get("url"))
                    ]
                    clean_news = await self._resolve_and_clean_ticker_news(clean_news, limit=10)
            except Exception as e:
                logger.debug("Live news_search fallback failed for %s: %s", sym, e)
        return clean_news[:10]

    async def get_ticker_news_items(self, symbol: str, *, limit: int = 8) -> List[Dict[str, Any]]:
        """Fast ticker-only news fetch (stored trading_bot + live fallback + stub resolution)."""
        sym = (symbol or "").strip().upper().lstrip("$")
        if not sym:
            return []
        news_res = await self._get_json("/api/v1/data/news", params={"ticker": sym, "limit": 12}, timeout=6.0)
        sources_used: List[str] = ["trading_bot_db"] if news_res else []
        items = await self._supplement_ticker_news(sym, _safe_list(news_res), sources_used)
        return items[:limit]

    async def _fetch_ticker_snapshot(self, sym: str, range_: str, has_db_price: bool, sources_used: List[str]) -> Optional[Dict[str, Any]]:
        import app.main as main

        try:
            snap = await main.stock_snapshot(sym, range_=range_)
            if isinstance(snap, dict) and not snap.get("is_error"):
                if not has_db_price:
                    sources_used.append("live_yahoo_quote")
                return snap
        except Exception as e:
            logger.debug("stock_snapshot fallback failed for %s: %s", sym, e)
        return None

    async def _fetch_stored_ticker_views(self, sym: str) -> Tuple[Dict[str, Any], list, list, list, Optional[Dict[str, Any]], list]:
        dash_res, news_res, reddit_res, yt_res, dossier_res, verdicts_res = await asyncio.gather(
            self._get_json(f"/api/v1/dashboard/{sym}", timeout=10.0),
            self._get_json("/api/v1/data/news", params={"ticker": sym, "limit": 12}, timeout=12.0),
            self._get_json("/api/v1/data/reddit", params={"ticker": sym, "limit": 6}, timeout=8.0),
            self._get_json("/api/v1/data/youtube", params={"ticker": sym, "limit": 4}, timeout=8.0),
            self._get_json(f"/api/v1/v3/research/dossier/{sym}", timeout=6.0),
            self._get_json(f"/api/v1/verdicts/history/{sym}", timeout=6.0),
            return_exceptions=True,
        )
        dossier = _safe_dict(dossier_res) or None
        return _safe_dict(dash_res), _safe_list(news_res), _safe_list(reddit_res), _safe_list(yt_res), dossier, _extract_verdicts(verdicts_res)

    async def get_ticker_intelligence(
        self,
        symbol: str,
        *,
        range_: str = "1mo",
        include_chart: bool = True,
    ) -> Dict[str, Any]:
        """Full ticker intelligence from `trading_bot` first, falling back to Yahoo/live only for gaps."""
        sym = (symbol or "").strip().upper().lstrip("$")
        if not sym:
            return {"is_error": True, "error": "Ticker symbol is required."}

        dash, stored_news, reddit_raw, yt_raw, dossier, verdicts = await self._fetch_stored_ticker_views(sym)
        sources_used = ["trading_bot_db"] if any((dash, stored_news, dossier, verdicts)) else []
        import app.main as main
        from app.services.ticker_news import _ticker_sources
        clean_news = await self._supplement_ticker_news(sym, stored_news, sources_used)
        metadata = dash.get("metadata") or {}
        company = metadata.get("company_name") or metadata.get("name") or dash.get("name") or ""
        clean_news = normalize_ticker_news(await _ticker_sources(main, sym, clean_news, company), limit=10)
        snapshot = (
            await self._fetch_ticker_snapshot(sym, range_, bool(dash.get("price")), sources_used)
            if (include_chart or not dash.get("price"))
            else None
        )
        reddit, youtube = compact_social(reddit_raw, yt_raw)
        snap_price = {"price": snapshot.get("price"), "change_pct": snapshot.get("change_pct"), "name": snapshot.get("name")} if snapshot else {}
        latest_analysis = dash.get("latest_analysis")
        if isinstance(latest_analysis, dict):
            latest_analysis = {
                k: (v[:1200] if isinstance(v, str) and len(v) > 1200 else v)
                for k, v in latest_analysis.items()
            }
        elif isinstance(latest_analysis, str) and len(latest_analysis) > 1200:
            latest_analysis = latest_analysis[:1200]
        return {
            "symbol": sym,
            "source": "+".join(dict.fromkeys(sources_used)) or "unavailable",
            "metadata": dash.get("metadata") or {},
            "price": dash.get("price") or snap_price,
            "news": clean_news,
            "fundamentals": dash.get("fundamentals") or (snapshot.get("fundamentals") if snapshot else {}),
            "technicals": dash.get("technicals") or (snapshot.get("technicals") if snapshot else {}),
            "latest_analysis": latest_analysis,
            "recent_verdicts": verdicts[:5],
            "dossier": compact_dossier(dossier),
            "reddit": reddit,
            "youtube_analysis": youtube,
            "stock_card_snapshot": snapshot,
        }

    _SCREENER_CACHE_TTL_S: float = 60.0

    async def screen_market(
        self,
        *,
        sector: Optional[str] = None,
        min_market_cap_b: float = 10.0,
        sort: str = "change_pct",
        direction: str = "desc",
        limit: int = 12,
    ) -> Dict[str, Any]:
        """Screen stocks from `trading-client`'s 1,049-ticker MongoDB snapshot with large-cap floor by default."""
        min_cap_usd = int(min_market_cap_b * 1_000_000_000) if (min_market_cap_b and min_market_cap_b > 0) else 0
        norm_dir = "asc" if direction == "asc" else "desc"
        norm_limit = max(1, min(limit, 30))
        cache_key = (
            self.base_url,
            (sector or "").strip().lower(),
            min_cap_usd,
            sort,
            norm_dir,
            norm_limit,
        )
        now = time.monotonic()
        cached = self._screener_cache.get(cache_key)
        if cached and (now - cached[0]) < self._SCREENER_CACHE_TTL_S:
            return dict(cached[1])

        filters: List[str] = []
        if min_cap_usd > 0:
            filters.append(f"market_cap:gte:{min_cap_usd}")
        if sector:
            filters.append(f"sector:contains:{sector.strip()}")

        params: Dict[str, Any] = {
            "sort": sort,
            "dir": norm_dir,
            "limit": norm_limit,
            "columns": "ticker,name,sector,market_cap,price,change_pct,volume,pe_ratio,rsi_14",
        }
        if filters:
            params["f"] = filters

        data = await self._get_json("/api/v1/screener/snapshot", params=params, timeout=25.0)
        if isinstance(data, dict) and data.get("rows") is not None:
            result = {
                "source": "trading_bot_screener",
                "as_of": data.get("as_of"),
                "min_market_cap_b": min_market_cap_b,
                "total_matching": data.get("total", len(data["rows"])),
                "rows": data["rows"],
            }
            self._screener_cache[cache_key] = (now, result)
            return result

        heatmap, tape = await asyncio.gather(
            self._get_json("/api/v1/sectors/heatmap", timeout=8.0),
            self._get_json("/api/v1/tape", timeout=6.0),
        )
        return {
            "source": "trading_bot_heatmap_fallback",
            "fallback_used": True,
            "sector_heatmap": compact_heatmap(heatmap),
            "tape_quotes": (tape.get("quotes") or [])[:15] if isinstance(tape, dict) else [],
            "note": (
                "Screener snapshot timed out; returned sector heatmap & tape quotes. "
                "Present these results directly rather than repeating the same screener call."
            ),
        }

    async def get_portfolio_state(self) -> Dict[str, Any]:
        """Read live paper portfolio performance, open positions, watchlist, and cycle status."""
        perf, port, watch, status = await asyncio.gather(
            self._get_json("/api/v1/portfolio/performance", timeout=8.0),
            self._get_json("/api/v1/portfolio", timeout=8.0),
            self._get_json("/api/v1/watchlist", timeout=8.0),
            self._get_json("/api/v1/run-cycle/status", params={"summary_only": "true"}, timeout=5.0),
            return_exceptions=True,
        )
        return {
            "source": "trading_bot_db",
            "performance": perf if isinstance(perf, dict) else {},
            "portfolio": port if isinstance(port, dict) else {},
            "watchlist": watch[:25] if isinstance(watch, list) else (watch if isinstance(watch, dict) else []),
            "cycle_status": status if isinstance(status, dict) else {},
        }

    async def get_smart_money_and_macro(self, ticker: Optional[str] = None) -> Dict[str, Any]:
        """Read Congress trades, 13F institutional consensus, FRED macro indicators, and economic calendar."""
        sym = (ticker or "").strip().upper().lstrip("$")
        congress_params = {"ticker": sym, "limit": 12} if sym else {"limit": 12}
        consensus, congress, macro, cal = await asyncio.gather(
            self._get_json("/api/v1/smart-money/consensus", timeout=8.0),
            self._get_json("/api/v1/data/congress", params=congress_params, timeout=8.0),
            self._get_json("/api/v1/sectors/macro-indicators", params={"period": "3m"}, timeout=8.0),
            self._get_json("/api/v1/sectors/macro-calendar", timeout=8.0),
            return_exceptions=True,
        )
        return {
            "source": "trading_bot_db",
            "ticker": sym or None,
            "smart_money_consensus": consensus if not isinstance(consensus, Exception) else None,
            "congress_trades": (congress[:12] if isinstance(congress, list) else congress) if not isinstance(congress, Exception) else [],
            "macro_indicators": macro if not isinstance(macro, Exception) else None,
            "economic_calendar": cal if not isinstance(cal, Exception) else None,
        }


trading_hub = TradingHub()
