"""Trading & Market News Hub tools backed by stored `trading_bot` data first."""
from __future__ import annotations

import logging
from typing import Any, Dict, List, Literal, Optional, Tuple

from pydantic import BaseModel, Field

from app.harness.hooks import CommittedWidget, HarnessTurnContext
from app.harness.hydration import commit_widget_to_canvas
from app.harness.registry import EmptyToolArgs, ToolRegistry, ToolSpec, tool_registry
from app.services.hub.trading_hub import trading_hub

logger = logging.getLogger("html_notes.harness.tools.trading")


class MarketBriefingArgs(BaseModel):
    hours: int = Field(default=24, ge=1, le=168, description="Freshness window in hours (default 24 for today's market news).")
    include_watchlist: bool = Field(default=True, description="Include user's personal watchlist/positions as a separate secondary section.")
    limit: int = Field(default=10, ge=3, le=20, description="Max market headlines to include.")
    place_card: bool = Field(default=True, description="Place a structured market briefing data_card on the canvas.")


class StockAnalysisArgs(BaseModel):
    symbol: str = Field(..., description="Stock ticker symbol (e.g. NVDA, AAPL, MSFT, SPY).")
    range_: str = Field(default="1mo", alias="range", description="Chart range: 1d, 5d, 1mo, 3mo, 6mo, 1y, 5y, max.")
    place_card: bool = Field(
        default=True,
        description=(
            "Place an interactive stock_card on the canvas. Pass false when comparing multiple stocks "
            "so you can mount a single versus_card or multi_chart summarizing the comparison instead."
        ),
    )

    model_config = {"populate_by_name": True}


class MarketScreenerArgs(BaseModel):
    sector: Optional[str] = Field(default=None, description="Optional GICS sector filter (e.g. Technology, Healthcare, Energy).")
    min_market_cap_b: float = Field(
        default=10.0,
        ge=0.0,
        description="Minimum market cap in billions USD (default 10.0 to avoid random micro-caps; pass 0 only if user explicitly asks for small/micro-caps).",
    )
    sort: str = Field(default="change_pct", description="Field to sort by: change_pct, market_cap, volume, pe_ratio, rsi_14, price.")
    direction: Literal["desc", "asc"] = Field(default="desc")
    limit: int = Field(default=12, ge=3, le=25)


EmptyTradingArgs = EmptyToolArgs


class SmartMoneyMacroArgs(BaseModel):
    ticker: Optional[str] = Field(default=None, description="Optional ticker to filter Congress trades and institutional signals.")


class CryptoQuoteArgs(BaseModel):
    coins: List[str] = Field(
        ...,
        min_length=1,
        max_length=10,
        description="One or more cryptocurrency names or tickers (e.g. ['bitcoin', 'ethereum'] or ['BTC', 'ETH']).",
    )
    range_: str = Field(default="30d", alias="range", description="Chart range: 1d, 7d, 30d, 1y, max.")
    place_card: bool = Field(
        default=True,
        description=(
            "Mount live crypto_card widgets for up to 2 coins (for 3+ coins, returns data for a summary table/data_card). "
            "Pass false when comparing multiple coins so you can mount a single versus_card or multi_chart instead."
        ),
    )

    model_config = {"populate_by_name": True}


def _headline_card_item(h: Dict[str, Any], badge: str = "") -> Dict[str, Any]:
    item: Dict[str, Any] = {
        "title": h.get("title", ""),
        "url": h.get("url", ""),
        "meta": h.get("publisher", ""),
        "date": h.get("published", ""),
        "description": h.get("summary") or "",
    }
    if badge:
        item["badge"] = badge
    return item


def _format_briefing_subtitle(brief: Dict[str, Any]) -> str:
    indices = brief.get("indices_and_macro") or []
    parts = [
        f"{q.get('label') or q.get('ticker')} {q['change_pct']:+.2f}%"
        for q in indices[:5]
        if isinstance(q.get("change_pct"), (int, float))
    ]
    idx_line = " · ".join(parts)
    regime = brief.get("market_regime") or {}
    regime_lbl = regime.get("regime_label") or regime.get("label") or ""
    combined = " | ".join(p for p in (regime_lbl, idx_line) if p)
    return combined or f"Market Briefing ({brief.get('session_date')})"


def _headline_overview_line(h: Dict[str, Any]) -> str:
    title = (h.get("title") or "").strip()
    publisher = (h.get("publisher") or "").strip()
    if not title:
        return ""
    return f"{title} ({publisher})" if publisher else title


def _synthesize_briefing_overview(
    market_heads: List[Dict[str, Any]], wl_heads: List[Dict[str, Any]]
) -> str:
    market_lines = [line for line in (_headline_overview_line(h) for h in market_heads) if line][:3]
    wl_lines = [line for line in (_headline_overview_line(h) for h in wl_heads) if line][:1]
    if market_lines:
        overview = "Top market headlines: " + "; ".join(market_lines)
        if wl_lines:
            overview += f". Watchlist: {wl_lines[0]}"
        return overview[:600]
    if wl_lines:
        return ("Watchlist headlines: " + "; ".join(wl_lines))[:600]
    return ""


def _pick_briefing_overview(
    brief: Dict[str, Any],
    market_heads: Optional[List[Dict[str, Any]]] = None,
    wl_heads: Optional[List[Dict[str, Any]]] = None,
) -> str:
    for key in ("latest_flash_briefing", "latest_morning_briefing"):
        txt = ((brief.get(key) or {}).get("report_content") or "").strip()
        if txt:
            return txt[:600]
    return _synthesize_briefing_overview(market_heads or [], wl_heads or [])


async def _resolve_briefing_links(headlines: List[Dict[str, Any]]) -> None:
    if not any("news.google.com/" in (h.get("url") or "") for h in headlines):
        return
    from app.services.search import resolve_google_news_links

    await resolve_google_news_links(headlines)


async def _build_briefing_card_cfg(brief: Dict[str, Any], limit: int) -> Dict[str, Any]:
    from app.news_builder_helpers import replace_or_strip_google_news_stubs

    all_market = list(brief.get("market_headlines") or [])
    market_heads = all_market[:limit]
    market_backup = all_market[limit:]
    all_wl = list((brief.get("watchlist_highlights") or {}).get("headlines") or [])
    wl_heads = all_wl[:3]
    wl_backup = all_wl[3:]
    await _resolve_briefing_links(market_heads + wl_heads)
    await replace_or_strip_google_news_stubs(market_heads, market_backup, resolve_fn=_resolve_briefing_links)
    await replace_or_strip_google_news_stubs(wl_heads, wl_backup, resolve_fn=_resolve_briefing_links)
    items: List[Dict[str, Any]] = [_headline_card_item(h) for h in market_heads]
    items.extend(_headline_card_item(h, badge="Your watchlist") for h in wl_heads)
    return {
        "title": "US Stock Market & Finance Briefing",
        "subtitle": _format_briefing_subtitle(brief),
        "overview": _pick_briefing_overview(brief, market_heads, wl_heads),
        "items": items,
        "provenance": {
            "source": brief.get("source", "trading_bot_db"),
            "freshness": "live+db" if brief.get("used_live_fallback") else "stored_db",
        },
    }


async def _market_briefing(args: MarketBriefingArgs, ctx: HarnessTurnContext) -> Dict[str, Any]:
    brief = await trading_hub.get_market_briefing(
        hours=args.hours,
        include_watchlist=args.include_watchlist,
        limit=args.limit,
    )
    if args.place_card:
        from app.harness.tools.canvas_tools import resolve_or_reserve_widget_id

        card_cfg = await _build_briefing_card_cfg(brief, args.limit)
        target_id = resolve_or_reserve_widget_id(ctx, "data_card", card_cfg, "market-briefing")
        if ctx.try_claim_widget_slot(target_id):
            committed = False
            try:
                rid, evt, wtype, final_cfg = await commit_widget_to_canvas(
                    ctx.session_id,
                    "data_card",
                    card_cfg,
                    widget_id=target_id,
                    req_seq=ctx.req_seq,
                    user_message=ctx.user_message,
                )
                committed = bool(evt)
            finally:
                if not committed:
                    ctx.release_widget_slot(target_id)
            if evt:
                ctx.canvas_mutated = True
                ctx.record_committed_widget(
                    CommittedWidget(widget_id=rid, widget_type=wtype, title=final_cfg.get("title", "Market Briefing"), config=final_cfg)
                )
                ctx.emit_raw_sse(evt)
                brief["canvas_widget_id"] = rid
                brief["canvas_note"] = (
                    f"Already mounted on canvas as widget_id='{rid}'; do not call canvas_upsert_widget again for this briefing."
                )
    return brief


async def _stock_analysis(args: StockAnalysisArgs, ctx: HarnessTurnContext) -> Dict[str, Any]:
    from app.harness.tools.canvas_tools import resolve_or_reserve_widget_id

    intel = await trading_hub.get_ticker_intelligence(
        args.symbol,
        range_=args.range_,
        include_chart=args.place_card,
    )
    if intel.get("is_error"):
        return intel

    snap = intel.pop("stock_card_snapshot", None)
    if args.place_card and isinstance(snap, dict) and not snap.get("is_error"):
        target_id = resolve_or_reserve_widget_id(ctx, "stock_card", {"symbol": intel["symbol"]}) or f"stock-{intel['symbol'].lower()}"
        if ctx.try_claim_widget_slot(target_id):
            committed = False
            try:
                rid, evt, wtype, final_cfg = await commit_widget_to_canvas(
                    ctx.session_id,
                    "stock_card",
                    snap,
                    widget_id=target_id,
                    req_seq=ctx.req_seq,
                    user_message=ctx.user_message,
                )
                committed = bool(evt)
            finally:
                if not committed:
                    ctx.release_widget_slot(target_id)
            if evt:
                ctx.canvas_mutated = True
                ctx.record_committed_widget(
                    CommittedWidget(widget_id=rid, widget_type=wtype, title=final_cfg.get("name") or intel["symbol"], config=final_cfg)
                )
                ctx.emit_raw_sse(evt)
                intel["canvas_widget_id"] = rid
                intel["canvas_note"] = (
                    f"Already mounted stock_card on canvas as widget_id='{rid}'; do not call canvas_upsert_widget again for {intel['symbol']}."
                )
    return intel


async def _market_screener(args: MarketScreenerArgs, ctx: HarnessTurnContext) -> Dict[str, Any]:
    return await trading_hub.screen_market(
        sector=args.sector,
        min_market_cap_b=args.min_market_cap_b,
        sort=args.sort,
        direction=args.direction,
        limit=args.limit,
    )


async def _trading_portfolio(args: EmptyToolArgs, ctx: HarnessTurnContext) -> Dict[str, Any]:
    return await trading_hub.get_portfolio_state()


async def _smart_money_and_macro(args: SmartMoneyMacroArgs, ctx: HarnessTurnContext) -> Dict[str, Any]:
    return await trading_hub.get_smart_money_and_macro(ticker=args.ticker)


async def _resolve_and_fetch_coin(raw: str, range_: str) -> Optional[Dict[str, Any]]:
    import app.main as main

    return await main.build_crypto_card_config((raw or "").strip(), range_=range_)


async def _mount_crypto_card(snap: Dict[str, Any], cid: str, ctx: HarnessTurnContext) -> Optional[str]:
    from app.harness.tools.canvas_tools import register_widget_reservations, resolve_or_reserve_widget_id

    target_id = resolve_or_reserve_widget_id(ctx, "crypto_card", snap) or f"crypto-{cid}"
    if not ctx.try_claim_widget_slot(target_id):
        return None
    committed = False
    try:
        rid, evt, wtype, final_cfg = await commit_widget_to_canvas(
            ctx.session_id,
            "crypto_card",
            snap,
            widget_id=target_id,
            req_seq=ctx.req_seq,
            user_message=ctx.user_message,
            already_hydrated=True,
        )
        committed = bool(evt)
    finally:
        if not committed:
            ctx.release_widget_slot(target_id)
    if not evt:
        return None
    register_widget_reservations(ctx, wtype, final_cfg, rid)
    ctx.canvas_mutated = True
    ctx.record_committed_widget(
        CommittedWidget(
            widget_id=rid,
            widget_type=wtype,
            title=str(final_cfg.get("name") or final_cfg.get("symbol") or cid),
            config=final_cfg,
        )
    )
    ctx.emit_raw_sse(evt)
    return rid


async def _crypto_quote(args: CryptoQuoteArgs, ctx: HarnessTurnContext) -> Dict[str, Any]:
    import asyncio
    from app.harness.tools.canvas_tools import canonical_crypto_ref

    raw_queries = [c.strip() for c in args.coins if c and c.strip()]
    if not raw_queries:
        return {"is_error": True, "error": "At least one cryptocurrency name or symbol is required."}

    fetched = await asyncio.gather(*(_resolve_and_fetch_coin(q, args.range_) for q in raw_queries), return_exceptions=True)
    resolved_snaps: List[Dict[str, Any]] = []
    seen_ids: set[str] = set()
    errors: List[Dict[str, Any]] = []
    for q, snap in zip(raw_queries, fetched):
        if isinstance(snap, Exception):
            errors.append({"query": q, "is_error": True, "error": str(snap)})
        elif not isinstance(snap, dict) or snap.get("is_error"):
            errors.append({"query": q, "is_error": True, "error": f"Unable to fetch live quote for '{q}'."})
        else:
            cid = canonical_crypto_ref(snap, q)
            if cid not in seen_ids:
                seen_ids.add(cid)
                resolved_snaps.append(snap)

    if not resolved_snaps:
        return {"is_error": True, "error": "Unable to fetch live crypto quotes for any requested asset.", "quotes": errors}

    should_mount_cards = bool(args.place_card and len(resolved_snaps) <= ctx.max_turn_widgets)
    quotes: List[Dict[str, Any]] = []
    mounted_ids: List[str] = []
    sources: List[str] = []

    for snap in resolved_snaps:
        cid = canonical_crypto_ref(snap, "token")
        q_source = str(snap.get("source") or ("dexscreener" if cid.startswith("dexs:") else "coingecko_live"))
        if q_source not in sources:
            sources.append(q_source)
        if should_mount_cards:
            rid = await _mount_crypto_card(snap, cid, ctx)
            if rid:
                mounted_ids.append(rid)
        quotes.append({
            "coin_id": cid, "source": q_source, "name": snap.get("name"), "symbol": snap.get("symbol"),
            "price": snap.get("price"), "price_str": snap.get("price_str"), "change_pct": snap.get("change_pct"),
            "market_cap": snap.get("market_cap"), "market_cap_rank": snap.get("market_cap_rank"),
            "volume": snap.get("volume"), "high_24h": snap.get("high_24h"),
            "low_24h": snap.get("low_24h"), "ath": snap.get("ath"),
        })

    quotes.extend(errors)
    out: Dict[str, Any] = {"source": "+".join(sources), "quotes": quotes, "mounted_widget_ids": mounted_ids}
    if mounted_ids:
        out["canvas_note"] = (
            f"Live crypto_card widget(s) already mounted ({', '.join(mounted_ids)}); "
            "do not call canvas_upsert_widget again for these coins. Summarize prices briefly."
        )
    elif len(resolved_snaps) >= 3:
        out["canvas_note"] = "3+ coins requested; present them in a single table or data_card widget."
    return out


_TRADING_SPECS = (
    ToolSpec(
        "market_briefing",
        "Get today's US stock market news, major indices (SPY/QQQ/DIA/IWM/VIX/TNX), market regime, stored morning/flash briefings, sector heatmap, and a clearly separated watchlist digest. Reads stored trading_bot MongoDB data FIRST and only fetches live news if stored data is stale or sparse.",
        MarketBriefingArgs,
        _market_briefing,
        "trading",
        "read",
    ),
    ToolSpec(
        "stock_analysis",
        "Deep ticker intelligence from trading_bot MongoDB first: live quote, fundamentals, technicals, V4 analyst verdicts, research dossier, LLM-summarized news, Reddit sentiment, and YouTube analyst transcripts. Automatically places a stock_card when place_card=true.",
        StockAnalysisArgs,
        _stock_analysis,
        "trading",
        "read",
    ),
    ToolSpec(
        "market_screener",
        "Screen top stock movers, sector leaders, or fundamentals from trading-client's 1,049-ticker MongoDB snapshot. Enforces a $10B minimum market cap by default so broad asks never surface random micro-caps.",
        MarketScreenerArgs,
        _market_screener,
        "trading",
        "read",
    ),
    ToolSpec(
        "trading_portfolio",
        "Read the user's live trading-bot portfolio performance, open positions, watchlist, and current cycle status.",
        EmptyToolArgs,
        _trading_portfolio,
        "trading",
        "read",
    ),
    ToolSpec(
        "smart_money_and_macro",
        "Read Congress trades, 13F institutional consensus, FRED macro indicators (rates, inflation, unemployment, VIX), and economic calendar.",
        SmartMoneyMacroArgs,
        _smart_money_and_macro,
        "trading",
        "read",
    ),
    ToolSpec(
        "crypto_quote",
        "Get live cryptocurrency prices, 24h change, market cap, volume, and 30d charts from CoinGecko. Automatically mounts up to 2 live crypto_card widgets (for 3+ coins, returns data for a summary table/data_card).",
        CryptoQuoteArgs,
        _crypto_quote,
        "trading",
        "read",
    ),
)


def register_trading_tools(registry: ToolRegistry = tool_registry) -> None:
    if registry.get("market_briefing") is not None:
        return
    for spec in _TRADING_SPECS:
        registry.register_spec(spec)
