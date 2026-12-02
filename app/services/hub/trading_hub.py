"""Stored-first Trading & Market News Hub connector.

Reads curated `trading_bot` MongoDB datasets FIRST via `trading-client:8888/api/v1/*`
(with direct read-only MongoDB fallback if `:8888` is unreachable) and ONLY hits
live external news/Yahoo providers when stored data is stale, sparse, or the ticker
is untracked.

Eliminates small-cap hijacking on broad market asks:
- Market briefings lead with major US indices, regime, daily morning/flash briefings,
  and market-wide/large-cap headlines.
- Personal watchlist/position quotes & stories are cleanly separated into
  `watchlist_highlights` so obscure small-cap watchlist tickers never take over
  the headline market brief.
- `screen_market()` enforces a `$10B` minimum market cap by default unless the
  user explicitly asks for small/micro-caps.
"""
from __future__ import annotations

import asyncio
import logging
import os
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Set

import httpx

from app.harness.safety import filter_and_rank_news_items

logger = logging.getLogger("html_notes.hub.trading")

_MAJOR_MARKET_TICKERS = frozenset({
    "SPY", "QQQ", "DIA", "IWM", "^GSPC", "^IXIC", "^DJI", "^VIX", "^TNX",
    "AAPL", "MSFT", "NVDA", "AMZN", "GOOGL", "GOOG", "META", "TSLA", "AVGO",
    "BRK.B", "JPM", "LLY", "V", "UNH", "XOM", "MA", "COST", "HD", "PG",
    "JNJ", "NFLX", "AMD", "INTC", "ORCL", "CRM", "WMT", "BAC", "GS", "PLTR",
})


def _parse_iso_dt(raw: Any) -> Optional[datetime]:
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


def _is_recent(raw_ts: Any, hours: int) -> bool:
    dt = _parse_iso_dt(raw_ts)
    if dt is None:
        return True  # Undated tape headlines from today's session are kept
    cutoff = datetime.now(timezone.utc) - timedelta(hours=max(1, hours))
    return dt >= cutoff


class TradingHub:
    """Stored-first financial data client backed by `trading-client:8888` + MongoDB fallback."""

    def __init__(self, base_url: Optional[str] = None) -> None:
        from app import config as _cfg

        self.base_url = (
            base_url
            or getattr(_cfg, "TRADING_CLIENT_URL", None)
            or os.getenv("TRADING_CLIENT_URL", "http://10.0.0.16:8888")
        ).rstrip("/")

    async def _get_json(self, path: str, *, params: Optional[Dict[str, Any]] = None, timeout: float = 8.0) -> Optional[Any]:
        url = f"{self.base_url}{path}"
        try:
            async with httpx.AsyncClient(timeout=httpx.Timeout(timeout, connect=3.0)) as client:
                resp = await client.get(url, params=params)
                if resp.status_code == 200:
                    return resp.json()
                logger.debug("trading-client GET %s -> HTTP %s", path, resp.status_code)
        except Exception as e:
            logger.debug("trading-client GET %s failed: %s", path, e)
        return None

    async def get_market_briefing(
        self,
        *,
        hours: int = 24,
        include_watchlist: bool = True,
        limit: int = 10,
    ) -> Dict[str, Any]:
        """Daily US stock market & finance news — stored MongoDB first, live fallback only if stale/sparse."""
        # Fetch fast stored views from trading-client concurrently
        tape_res, morning_res, flash_res, regime_res, heatmap_res = await asyncio.gather(
            self._get_json("/api/v1/tape", timeout=8.0),
            self._get_json("/api/v1/dashboard/morning-briefing/recent", timeout=6.0),
            self._get_json("/api/v1/dashboard/flash-briefings/recent", timeout=6.0),
            self._get_json("/api/v1/sectors/market-regime", timeout=6.0),
            self._get_json("/api/v1/sectors/heatmap", timeout=8.0),
            return_exceptions=True,
        )

        tape = tape_res if isinstance(tape_res, dict) else {}
        morning_list = morning_res if isinstance(morning_res, list) else []
        flash_list = flash_res if isinstance(flash_res, list) else []
        regime = (regime_res.get("regime") if isinstance(regime_res, dict) else None) or tape.get("regime") or {}
        heatmap = heatmap_res if isinstance(heatmap_res, (dict, list)) else None

        provenance_sources: List[str] = []
        if tape or morning_list or flash_list:
            provenance_sources.append("trading_bot_db")

        # Separate major indices/macro quotes from personal watchlist/position quotes
        indices_and_macro: List[Dict[str, Any]] = []
        watchlist_quotes: List[Dict[str, Any]] = []
        watchlist_tickers: Set[str] = set()

        for q in tape.get("quotes") or []:
            if not isinstance(q, dict):
                continue
            kind = str(q.get("kind") or "").lower()
            entry = {
                "ticker": q.get("ticker"),
                "label": q.get("label") or q.get("ticker"),
                "kind": kind,
                "price": q.get("price"),
                "change_pct": round(float(q["change_pct"]), 2) if isinstance(q.get("change_pct"), (int, float)) else None,
                "as_of": q.get("as_of"),
            }
            if kind in ("position", "watch"):
                watchlist_quotes.append(entry)
                if q.get("ticker"):
                    watchlist_tickers.add(str(q["ticker"]).upper())
            else:
                indices_and_macro.append(entry)

        # Latest curated briefings (already synthesized from trading_bot corpus)
        latest_morning = None
        if morning_list and isinstance(morning_list[0], dict):
            latest_morning = {
                "created_at": morning_list[0].get("created_at"),
                "report_content": str(morning_list[0].get("report_content") or "")[:2400],
            }
        latest_flash = None
        if flash_list and isinstance(flash_list[0], dict):
            latest_flash = {
                "created_at": flash_list[0].get("created_at"),
                "report_content": str(flash_list[0].get("report_content") or "")[:2400],
                "article_count": flash_list[0].get("article_count"),
            }

        # Normalize headlines from tape (already deduped from trading_bot.news_articles)
        raw_headlines: List[Dict[str, Any]] = []
        for h in tape.get("headlines") or []:
            if not isinstance(h, dict) or not h.get("title"):
                continue
            if not _is_recent(h.get("published_at"), max(hours, 48)):
                continue
            raw_headlines.append({
                "title": str(h.get("title") or "").strip(),
                "publisher": str(h.get("publisher") or "Market News").strip(),
                "published": str(h.get("published_at") or ""),
                "url": str(h.get("url") or ""),
                "summary": str(h.get("summary") or h.get("llm_summary") or "").strip()[:500],
                "tickers": [str(t).upper() for t in (h.get("tickers") or []) if t],
                "origin": "trading_bot_db",
            })

        # Direct read-only MongoDB fallback if trading-client:8888 was unavailable
        if not raw_headlines and not latest_morning and not latest_flash:
            from app.services.news_corpus import corpus_briefings_and_regime, corpus_news

            mongo_meta = await asyncio.to_thread(corpus_briefings_and_regime)
            if mongo_meta.get("morning_briefing"):
                latest_morning = mongo_meta["morning_briefing"]
                provenance_sources.append("trading_bot_mongo_fallback")
            if mongo_meta.get("flash_briefing"):
                latest_flash = mongo_meta["flash_briefing"]
            if mongo_meta.get("regime") and not regime:
                regime = mongo_meta["regime"]
            mongo_rows = await asyncio.to_thread(
                corpus_news, query="stock market S&P Nasdaq Fed earnings", hours=max(hours, 48), limit=limit * 2
            )
            for r in mongo_rows or []:
                raw_headlines.append({
                    "title": r.get("title", ""),
                    "publisher": r.get("publisher", "corpus"),
                    "published": r.get("published", ""),
                    "url": r.get("url", ""),
                    "summary": r.get("summary", "")[:500],
                    "tickers": [str(t).upper() for t in (r.get("related_tickers") or []) if t],
                    "origin": "trading_bot_mongo_fallback",
                })
            if mongo_rows and "trading_bot_mongo_fallback" not in provenance_sources:
                provenance_sources.append("trading_bot_mongo_fallback")

        # Separate market-wide/large-cap headlines from obscure small-cap watchlist headlines
        market_headlines: List[Dict[str, Any]] = []
        watchlist_highlights: List[Dict[str, Any]] = []
        for item in filter_and_rank_news_items(raw_headlines):
            item_tickers = set(item.get("tickers") or [])
            is_watchlist_only_smallcap = bool(
                item_tickers
                and item_tickers.issubset(watchlist_tickers)
                and not (item_tickers & _MAJOR_MARKET_TICKERS)
            )
            if is_watchlist_only_smallcap:
                watchlist_highlights.append(item)
            else:
                market_headlines.append(item)

        # Live fetch ONLY if stored MongoDB market headlines are stale/sparse (< 5 items)
        used_live_fallback = False
        if len(market_headlines) < 5:
            live_items = await self._fetch_live_market_news(limit=limit)
            if live_items:
                used_live_fallback = True
                provenance_sources.append("live_fallback")
                seen_urls = {it.get("url") for it in market_headlines if it.get("url")}
                seen_titles = {it.get("title", "").lower()[:60] for it in market_headlines}
                for lv in filter_and_rank_news_items(live_items):
                    u = lv.get("url") or ""
                    tkey = (lv.get("title") or "").lower()[:60]
                    if (u and u in seen_urls) or (tkey and tkey in seen_titles):
                        continue
                    seen_urls.add(u)
                    seen_titles.add(tkey)
                    market_headlines.append(lv)

        result: Dict[str, Any] = {
            "source": "+".join(dict.fromkeys(provenance_sources)) or "empty",
            "used_live_fallback": used_live_fallback,
            "session_date": tape.get("session_date") or datetime.now(timezone.utc).strftime("%Y-%m-%d"),
            "indices_and_macro": indices_and_macro[:12],
            "market_regime": _compact_regime(regime),
            "latest_flash_briefing": latest_flash,
            "latest_morning_briefing": latest_morning,
            "market_headlines": market_headlines[:limit],
            "sector_heatmap_summary": _compact_heatmap(heatmap),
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

        out: List[Dict[str, Any]] = []
        fin_task = main._finnews_articles(query="US stock market today", tickers=["SPY", "QQQ"], limit=limit)
        las_task = main.news_search("US stock market", limit=limit, category="business", country="us")
        fin_res, las_res = await asyncio.gather(fin_task, las_task, return_exceptions=True)

        for r in (fin_res if isinstance(fin_res, list) else []):
            out.append({
                "title": r.get("title", ""),
                "publisher": r.get("publisher", "FinNews"),
                "published": r.get("published", ""),
                "url": r.get("url", ""),
                "summary": r.get("og_desc") or r.get("summary") or "",
                "tickers": r.get("related_tickers") or [],
                "origin": "live_finnews",
            })
        for r in (las_res if isinstance(las_res, list) else []):
            out.append({
                "title": r.get("title", ""),
                "publisher": r.get("source") or r.get("publisher") or r.get("meta") or "News",
                "published": r.get("date") or r.get("published") or "",
                "url": r.get("url", ""),
                "summary": r.get("snippet") or r.get("summary") or "",
                "tickers": [],
                "origin": "live_news_search",
            })
        return [it for it in out if it.get("title") and it.get("url")]

    async def get_ticker_intelligence(
        self,
        symbol: str,
        *,
        range_: str = "1mo",
        include_chart: bool = True,
    ) -> Dict[str, Any]:
        """Full ticker intelligence from `trading_bot` first, falling back to Yahoo/live only for gaps."""
        import app.main as main

        sym = (symbol or "").strip().upper().lstrip("$")
        if not sym:
            return {"is_error": True, "error": "Ticker symbol is required."}

        dash_res, news_res, reddit_res, yt_res, dossier_res, verdicts_res = await asyncio.gather(
            self._get_json(f"/api/v1/dashboard/{sym}", timeout=10.0),
            self._get_json("/api/v1/data/news", params={"ticker": sym, "limit": 12}, timeout=12.0),
            self._get_json("/api/v1/data/reddit", params={"ticker": sym, "limit": 6}, timeout=8.0),
            self._get_json("/api/v1/data/youtube", params={"ticker": sym, "limit": 4}, timeout=8.0),
            self._get_json(f"/api/v1/v3/research/dossier/{sym}", timeout=6.0),
            self._get_json(f"/api/v1/verdicts/history/{sym}", timeout=6.0),
            return_exceptions=True,
        )

        dash = dash_res if isinstance(dash_res, dict) and not dash_res.get("detail") else {}
        stored_news = news_res if isinstance(news_res, list) else []
        reddit_posts = reddit_res if isinstance(reddit_res, list) else []
        yt_items = yt_res if isinstance(yt_res, list) else []
        dossier = dossier_res if isinstance(dossier_res, dict) and not dossier_res.get("detail") else None
        verdicts = verdicts_res if isinstance(verdicts_res, list) else (
            verdicts_res.get("verdicts", []) if isinstance(verdicts_res, dict) else []
        )

        sources_used: List[str] = []
        if dash or stored_news or dossier or verdicts:
            sources_used.append("trading_bot_db")

        # Direct MongoDB fallback for ticker news if trading-client:8888 returned empty
        if not stored_news:
            from app.services.news_corpus import corpus_news

            mongo_rows = await asyncio.to_thread(corpus_news, tickers=[sym], hours=72, limit=10)
            if mongo_rows:
                stored_news = mongo_rows
                sources_used.append("trading_bot_mongo_fallback")

        # Format stored news cleanly
        clean_news: List[Dict[str, Any]] = []
        for n in stored_news:
            if not isinstance(n, dict) or not n.get("title"):
                continue
            clean_news.append({
                "title": n.get("title", ""),
                "publisher": n.get("publisher") or n.get("source") or "News",
                "published": str(n.get("published_at") or n.get("published") or ""),
                "url": n.get("url") or "",
                "summary": str(n.get("llm_summary") or n.get("summary") or "")[:600],
            })
        clean_news = filter_and_rank_news_items(clean_news)[:10]

        # Live news supplement ONLY when stored DB has < 3 articles for this ticker
        if len(clean_news) < 3:
            try:
                live = await main.stock_news(sym, limit=6)
                for n in (live.get("news") or []):
                    if n.get("title"):
                        clean_news.append({
                            "title": n.get("title", ""),
                            "publisher": n.get("publisher", "Yahoo Finance"),
                            "published": n.get("published", ""),
                            "url": n.get("url", ""),
                            "summary": n.get("og_desc") or n.get("summary") or "",
                        })
                if live.get("news"):
                    sources_used.append("live_news_fallback")
            except Exception as e:
                logger.debug("Live stock_news fallback failed for %s: %s", sym, e)

        # Pull chart snapshot if requested or if dashboard has no price data
        snapshot: Optional[Dict[str, Any]] = None
        if include_chart or not dash.get("price"):
            try:
                snap = await main.stock_snapshot(sym, range_=range_)
                if isinstance(snap, dict) and not snap.get("is_error"):
                    snapshot = snap
                    if not dash.get("price"):
                        sources_used.append("live_yahoo_quote")
            except Exception as e:
                logger.debug("stock_snapshot fallback failed for %s: %s", sym, e)

        return {
            "symbol": sym,
            "source": "+".join(dict.fromkeys(sources_used)) or "unavailable",
            "metadata": dash.get("metadata") or {},
            "price": dash.get("price") or (
                {"price": snapshot.get("price"), "change_pct": snapshot.get("change_pct"), "name": snapshot.get("name")}
                if snapshot else {}
            ),
            "fundamentals": dash.get("fundamentals") or (snapshot.get("fundamentals") if snapshot else {}),
            "technicals": dash.get("technicals") or (snapshot.get("technicals") if snapshot else {}),
            "latest_analysis": dash.get("latest_analysis"),
            "recent_verdicts": verdicts[:5],
            "dossier": _compact_dossier(dossier),
            "news": clean_news[:10],
            "reddit": [
                {
                    "subreddit": r.get("subreddit"),
                    "title": r.get("title"),
                    "score": r.get("score"),
                    "sentiment": r.get("sentiment_score"),
                }
                for r in reddit_posts[:6]
                if isinstance(r, dict)
            ],
            "youtube_analysis": [
                {
                    "channel": y.get("channel"),
                    "title": y.get("title"),
                    "summary": str(y.get("summary") or "")[:400],
                    "video_id": y.get("video_id"),
                }
                for y in yt_items[:4]
                if isinstance(y, dict)
            ],
            "stock_card_snapshot": snapshot,
        }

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
        filters: List[str] = []
        if min_market_cap_b and min_market_cap_b > 0:
            filters.append(f"market_cap:gte:{int(min_market_cap_b * 1_000_000_000)}")
        if sector:
            filters.append(f"sector:contains:{sector.strip()}")

        params: Dict[str, Any] = {
            "sort": sort,
            "dir": "asc" if direction == "asc" else "desc",
            "limit": max(1, min(limit, 30)),
            "columns": "ticker,name,sector,market_cap,price,change_pct,volume,pe_ratio,rsi_14",
        }
        if filters:
            params["f"] = filters

        data = await self._get_json("/api/v1/screener/snapshot", params=params, timeout=25.0)
        if isinstance(data, dict) and data.get("rows") is not None:
            return {
                "source": "trading_bot_screener",
                "as_of": data.get("as_of"),
                "min_market_cap_b": min_market_cap_b,
                "total_matching": data.get("total", len(data["rows"])),
                "rows": data["rows"],
            }

        # Fallback to sector heatmap + tape quotes if screener timed out
        heatmap, tape = await asyncio.gather(
            self._get_json("/api/v1/sectors/heatmap", timeout=8.0),
            self._get_json("/api/v1/tape", timeout=6.0),
        )
        return {
            "source": "trading_bot_heatmap_fallback",
            "sector_heatmap": _compact_heatmap(heatmap),
            "tape_quotes": (tape.get("quotes") or [])[:15] if isinstance(tape, dict) else [],
            "note": "Screener snapshot timed out; returned sector heatmap & tape quotes.",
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


def _compact_regime(regime: Any) -> Dict[str, Any]:
    if not isinstance(regime, dict):
        return {}
    keep = (
        "regime_label", "label", "date", "vix_level", "yield_2y", "yield_10y",
        "yield_2y10y_spread", "dollar_index", "breadth_sp500", "sp500_level",
    )
    out = {k: regime[k] for k in keep if k in regime and regime[k] is not None}
    return out or {k: v for k, v in list(regime.items())[:8]}


def _compact_heatmap(heatmap: Any) -> Any:
    if isinstance(heatmap, list):
        return heatmap[:11]
    if isinstance(heatmap, dict):
        sectors = heatmap.get("sectors") or heatmap.get("items")
        if isinstance(sectors, list):
            return sectors[:11]
    return heatmap


def _compact_dossier(dossier: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    if not isinstance(dossier, dict):
        return None
    return {
        "ticker": dossier.get("ticker"),
        "lifecycle_state": dossier.get("lifecycle_state"),
        "canonical_thesis": str(dossier.get("canonical_thesis") or "")[:1200],
        "open_questions": (dossier.get("open_questions") or [])[:5],
        "updated_at": dossier.get("updated_at"),
    }


trading_hub = TradingHub()
