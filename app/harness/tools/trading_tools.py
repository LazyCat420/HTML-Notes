"""Trading & Market News Hub tools backed by stored `trading_bot` data first."""
from __future__ import annotations

import logging
from typing import Any, Dict, Literal, Optional

from pydantic import BaseModel, Field

from app.harness.hooks import CommittedWidget, HarnessTurnContext
from app.harness.hydration import commit_widget_to_canvas
from app.harness.registry import ToolRegistry, tool_registry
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
    place_card: bool = Field(default=True, description="Place an interactive stock_card on the canvas.")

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


class EmptyTradingArgs(BaseModel):
    pass


class SmartMoneyMacroArgs(BaseModel):
    ticker: Optional[str] = Field(default=None, description="Optional ticker to filter Congress trades and institutional signals.")


def register_trading_tools(registry: ToolRegistry = tool_registry) -> None:
    if registry.get("market_briefing") is not None:
        return

    @registry.register(
        name="market_briefing",
        description=(
            "Get today's US stock market news, major indices (SPY/QQQ/DIA/IWM/VIX/TNX), market regime, "
            "stored morning/flash briefings, sector heatmap, and a clearly separated watchlist digest. "
            "Reads stored trading_bot MongoDB data FIRST and only fetches live news if stored data is stale or sparse."
        ),
        args_model=MarketBriefingArgs,
        category="trading",
        side_effect="read",
    )
    async def _market_briefing(args: MarketBriefingArgs, ctx: HarnessTurnContext) -> Dict[str, Any]:
        brief = await trading_hub.get_market_briefing(
            hours=args.hours,
            include_watchlist=args.include_watchlist,
            limit=args.limit,
        )
        if args.place_card:
            indices = brief.get("indices_and_macro") or []
            idx_line = " · ".join(
                f"{q.get('label') or q.get('ticker')} {q.get('change_pct'):+.2f}%"
                for q in indices[:5]
                if isinstance(q.get("change_pct"), (int, float))
            )
            regime = brief.get("market_regime") or {}
            regime_lbl = regime.get("regime_label") or regime.get("label") or ""
            subtitle = " | ".join(p for p in (regime_lbl, idx_line) if p) or f"Market Briefing ({brief.get('session_date')})"

            items = []
            for h in (brief.get("market_headlines") or [])[: args.limit]:
                items.append({
                    "title": h.get("title", ""),
                    "url": h.get("url", ""),
                    "meta": h.get("publisher", ""),
                    "date": h.get("published", ""),
                    "description": h.get("summary") or "",
                })
            wl_heads = ((brief.get("watchlist_highlights") or {}).get("headlines") or [])[:3]
            for h in wl_heads:
                items.append({
                    "title": h.get("title", ""),
                    "url": h.get("url", ""),
                    "meta": h.get("publisher", ""),
                    "date": h.get("published", ""),
                    "description": h.get("summary") or "",
                    "badge": "Your watchlist",
                })

            flash_txt = ((brief.get("latest_flash_briefing") or {}).get("report_content") or "").strip()
            morning_txt = ((brief.get("latest_morning_briefing") or {}).get("report_content") or "").strip()
            overview = (flash_txt or morning_txt)[:600]

            card_cfg = {
                "title": "US Stock Market & Finance Briefing",
                "subtitle": subtitle,
                "overview": overview,
                "items": items,
                "provenance": {
                    "source": brief.get("source", "trading_bot_db"),
                    "freshness": "live+db" if brief.get("used_live_fallback") else "stored_db",
                },
            }
            rid, evt, wtype, final_cfg = await commit_widget_to_canvas(
                ctx.session_id,
                "data_card",
                card_cfg,
                widget_id="market-briefing",
                req_seq=ctx.req_seq,
                user_message=ctx.user_message,
            )
            if evt:
                ctx.canvas_mutated = True
                ctx.committed_widgets.append(
                    CommittedWidget(widget_id=rid, widget_type=wtype, title=final_cfg.get("title", "Market Briefing"), config=final_cfg)
                )
                ctx.emit_raw_sse(evt)
                brief["canvas_widget_id"] = rid
        return brief

    @registry.register(
        name="stock_analysis",
        description=(
            "Deep ticker intelligence from trading_bot MongoDB first: live quote, fundamentals, technicals, "
            "V4 analyst verdicts, research dossier, LLM-summarized news, Reddit sentiment, and YouTube analyst transcripts. "
            "Automatically places a stock_card when place_card=true."
        ),
        args_model=StockAnalysisArgs,
        category="trading",
        side_effect="read",
    )
    async def _stock_analysis(args: StockAnalysisArgs, ctx: HarnessTurnContext) -> Dict[str, Any]:
        intel = await trading_hub.get_ticker_intelligence(
            args.symbol,
            range_=args.range_,
            include_chart=args.place_card,
        )
        if intel.get("is_error"):
            return intel

        snap = intel.pop("stock_card_snapshot", None)
        if args.place_card and isinstance(snap, dict) and not snap.get("is_error"):
            rid, evt, wtype, final_cfg = await commit_widget_to_canvas(
                ctx.session_id,
                "stock_card",
                snap,
                widget_id=f"stock-{intel['symbol'].lower()}",
                req_seq=ctx.req_seq,
                user_message=ctx.user_message,
            )
            if evt:
                ctx.canvas_mutated = True
                ctx.committed_widgets.append(
                    CommittedWidget(widget_id=rid, widget_type=wtype, title=final_cfg.get("name") or intel["symbol"], config=final_cfg)
                )
                ctx.emit_raw_sse(evt)
                intel["canvas_widget_id"] = rid
        return intel

    @registry.register(
        name="market_screener",
        description=(
            "Screen top stock movers, sector leaders, or fundamentals from trading-client's 1,049-ticker MongoDB snapshot. "
            "Enforces a $10B minimum market cap by default so broad asks never surface random micro-caps."
        ),
        args_model=MarketScreenerArgs,
        category="trading",
        side_effect="read",
    )
    async def _market_screener(args: MarketScreenerArgs, ctx: HarnessTurnContext) -> Dict[str, Any]:
        return await trading_hub.screen_market(
            sector=args.sector,
            min_market_cap_b=args.min_market_cap_b,
            sort=args.sort,
            direction=args.direction,
            limit=args.limit,
        )

    @registry.register(
        name="trading_portfolio",
        description="Read the user's live trading-bot portfolio performance, open positions, watchlist, and current cycle status.",
        args_model=EmptyTradingArgs,
        category="trading",
        side_effect="read",
    )
    async def _trading_portfolio(args: EmptyTradingArgs, ctx: HarnessTurnContext) -> Dict[str, Any]:
        return await trading_hub.get_portfolio_state()

    @registry.register(
        name="smart_money_and_macro",
        description="Read Congress trades, 13F institutional consensus, FRED macro indicators (rates, inflation, unemployment, VIX), and economic calendar.",
        args_model=SmartMoneyMacroArgs,
        category="trading",
        side_effect="read",
    )
    async def _smart_money_and_macro(args: SmartMoneyMacroArgs, ctx: HarnessTurnContext) -> Dict[str, Any]:
        return await trading_hub.get_smart_money_and_macro(ticker=args.ticker)
