"""tools-service (:5590) — 26 cached, keyless route families the canvas never
used. This module maps ten of them onto EXISTING widget types so a new kind
costs one dict entry + one mapper, never a new renderer:

    earthquakes / wildfires / iss → map      launches → data_card
    apod → image                              moon / tides → kpi_row
    space_weather / commodities / trends → table

Three doors reach it: the deterministic fast lane (`toolsvc_kind_for`), the
LLM router (one ROUTER_WIDGETS type per kind) and the agent
(canvas_add_widget config={'toolsvc': kind} is rehydrated server-side). The
action registry (app_actions.json) exposes the same endpoints read-only so
the agent can quote a number in its spoken sentence.

Standalone on purpose: no app.main import, so it can never take part in the
main ↔ canvas_manager import cycle.
"""
import logging
import os
import re
from datetime import datetime, timezone
from typing import Any, Optional

import httpx

logger = logging.getLogger("app.main")

TOOLS_SERVICE_URL = os.getenv("TOOLS_SERVICE_URL", "http://10.0.0.16:5590").rstrip("/")

# kind → where it lives, what it renders as, the id prefix the debug frame
# and the reuse chain see, and a catalog line for the LLM router.
TOOLSVC_KINDS = {
    "earthquakes": {"path": "/weather/earthquakes", "widget": "map", "prefix": "earthquakes",
                    "catalog": 'recent EARTHQUAKES on a map (USGS). Use for "earthquakes", "quakes", "seismic activity". query ignored'},
    "wildfires": {"path": "/weather/wildfires", "widget": "map", "prefix": "wildfires",
                  "catalog": 'active WILDFIRES on a map (NASA EONET). query ignored'},
    "iss": {"path": "/weather/iss", "widget": "map", "prefix": "iss",
            "catalog": 'where the International Space Station is RIGHT NOW + who is in space. query ignored'},
    "launches": {"path": "/weather/launches", "widget": "data_card", "prefix": "launches",
                 "catalog": 'upcoming / recent ROCKET LAUNCHES with photos (Launch Library). query ignored'},
    "apod": {"path": "/weather/apod", "widget": "image", "prefix": "apod",
             "catalog": "NASA's Astronomy Picture of the Day. query ignored"},
    "moon": {"path": "/weather/moon-phase", "widget": "kpi_row", "prefix": "moon",
             "catalog": 'the MOON tonight — phase, illumination, next new/full moon. query ignored'},
    "tides": {"path": "/weather/tides", "widget": "kpi_row", "prefix": "tides",
              "catalog": "today's TIDES (NOAA, San Francisco station). query ignored"},
    "space_weather": {"path": "/weather/space-weather", "widget": "table", "prefix": "space-weather",
                      "catalog": 'SPACE WEATHER — recent solar flares (NASA DONKI). Use for "solar flares", "geomagnetic storm", "aurora forecast". query ignored'},
    "commodities": {"path": "/market/commodities/summary", "widget": "table", "prefix": "commodities",
                    "catalog": 'COMMODITY / index / crypto MOVERS — biggest gainers and losers (oil, gold, indices). query ignored'},
    "trends": {"path": "/trend/trends", "widget": "table", "prefix": "trends",
               "catalog": "WHAT'S TRENDING right now across Google, Wikipedia, HN, Mastodon, Bluesky, GitHub, TV. NOT for trending STOCKS (that is stock_trending). query ignored"},
    # ── the user's OWN services (absolute URLs; env-configurable host bases) ──
    "spark": {"path": f"{os.getenv('SPARK_CONSOLE_URL', 'http://10.0.0.16:8801').rstrip('/')}/api/status", "widget": "kpi_row", "prefix": "spark",
              "app_id": "spark-console",
              "catalog": "the DGX Spark GPU boxes right now — which model is up, tokens/s, queue, KV cache, TTFT. Use for \"how are the sparks doing\", \"gpu status\", \"is vllm busy\". query ignored"},
    "portfolio": {"path": f"{os.getenv('TRADING_CLIENT_URL', 'http://10.0.0.16:8888').rstrip('/')}/api/v1/portfolio/performance", "widget": "kpi_row", "prefix": "portfolio",
                  "app_id": "trading-client",
                  "catalog": "the trading bot's PORTFOLIO headline numbers — value, P&L, win rate, open positions, cash. Use for \"my portfolio\", \"how is the bot doing\". query ignored"},
    "positions": {"path": f"{os.getenv('TRADING_CLIENT_URL', 'http://10.0.0.16:8888').rstrip('/')}/api/v1/portfolio", "widget": "table", "prefix": "positions",
                  "app_id": "trading-client",
                  "catalog": "the trading bot's OPEN POSITIONS as a table (ticker, qty, entry, price, P&L%, sector). Use for \"my positions\", \"what am I holding\". query ignored"},
    "watchlist": {"path": f"{os.getenv('TRADING_CLIENT_URL', 'http://10.0.0.16:8888').rstrip('/')}/api/v1/watchlist", "widget": "table", "prefix": "watchlist",
                  "app_id": "trading-client",
                  "catalog": "the trading bot's WATCHLIST. Use for \"my watchlist\". query ignored"},
    "market_regime": {"path": f"{os.getenv('TRADING_CLIENT_URL', 'http://10.0.0.16:8888').rstrip('/')}/api/v1/sectors/market-regime", "widget": "kpi_row", "prefix": "regime",
                      "app_id": "trading-client",
                      "catalog": "the MARKET REGIME read — risk-on/off label, breadth, dollar, VIX and yield signals. Use for \"market regime\", \"risk on or off\". query ignored"},
    "garden": {"path": f"{os.getenv('SMART_GARDEN_URL', 'http://10.0.0.16:5050').rstrip('/')}/api/dashboard/stats", "widget": "kpi_row", "prefix": "garden",
               "app_id": "smartgarden",
               "catalog": "the SmartGarden dashboard — active plants, pending tasks, tasks due soon, pests, recent harvests. Use for \"my garden\", \"my plants\". query ignored"},
}

# Deterministic asks, matched in this order. Each pattern is deliberately
# narrow: "launch the trading client" is an app launch, "trending stocks" is
# stock discovery, "moon" alone is a song.
_ASK_TABLE = [
    ("earthquakes", re.compile(r"\b(earthquakes?|quakes?|seismic|tremors?)\b", re.I)),
    ("wildfires", re.compile(r"\b(wild ?fires?|forest fires?|bush ?fires?)\b", re.I)),
    ("iss", re.compile(r"\b(the iss|iss (location|position|right now|now)|international space station|space station)\b", re.I)),
    ("launches", re.compile(r"\b(rocket launch(es)?|rockets?|spacex|starship|falcon 9|space launch(es)?|"
                            r"(upcoming|next|recent|latest) launch(es)?|launch schedule)\b", re.I)),
    ("apod", re.compile(r"\b(apod|astronomy (picture|photo|image)|picture of the day|nasa'?s? (picture|photo|image))\b", re.I)),
    ("moon", re.compile(r"\b(moon phase|phase of the moon|full moon|new moon|the moon tonight|moon tonight|"
                        r"what'?s the moon|how'?s the moon|lunar phase)\b", re.I)),
    ("tides", re.compile(r"\b(tides?|high tide|low tide|tide (chart|times?|table))\b", re.I)),
    ("space_weather", re.compile(r"\b(space weather|solar (flares?|storms?|wind|activity)|geomagnetic|aurora forecast|kp index)\b", re.I)),
    ("commodities", re.compile(r"\b(commodit(y|ies)|crude oil|brent|wti|oil prices?)\b", re.I)),
    ("trends", re.compile(r"(\b(what'?s|whats|what is) trending\b(?!\s+(in\s+)?(stocks?|tickers?|shares?|crypto|coins?|tokens?)))|"
                          r"\btrending (topics|now|today|right now|on the (internet|web))\b|\btop trends\b", re.I)),
    ("spark", re.compile(r"\b(?:how (?:are|is) the (?:sparks?|gpus?|dgx|vllm)\b|(?:sparks?|gpus?|dgx|vllm) (?:status|load|health|doing|busy)\b|gpu status|spark status)", re.I)),
    # "job positions in Seattle" is a job search, not a holdings table: a bare
    # "positions" used to hijack it. Require a trading/portfolio frame.
    ("positions", re.compile(r"\b(?:my|trading|stock|portfolio)(?:\s+(?:open|current))?\s+positions\b|"
                             r"\bwhat (?:do i|am i) hold(?:ing)?\b", re.I)),
    ("watchlist", re.compile(r"\b(?:my|stock|trading|market|portfolio)\s+watch ?list\b", re.I)),
    ("portfolio", re.compile(r"\b(?:my )?portfolio\b|\bhow(?:\s+is|'s) the (?:trading )?bot doing\b", re.I)),
    ("market_regime", re.compile(r"\bmarket regime\b|\brisk[- ]?(?:on|off)\b|\bmarket breadth\b", re.I)),
    ("garden", re.compile(r"\b(?:smart ?garden|my garden|my plants|garden status)\b", re.I)),
]


def toolsvc_kind_for(text: str) -> Optional[str]:
    """The kind a deterministic ask names, or None."""
    t = (text or "").strip()
    if not t:
        return None
    for kind, rx in _ASK_TABLE:
        if rx.search(t):
            return kind
    return None


async def toolsvc_get(path: str, params: Optional[dict] = None, timeout: float = 8.0) -> Any:
    """GET one tools-service route. Returns the parsed JSON, or
    {"is_error": True, "error": ...} — never raises."""
    url = path if path.startswith("http") else f"{TOOLS_SERVICE_URL}{path}"
    try:
        async with httpx.AsyncClient(timeout=timeout) as c:
            r = await c.get(url, params=params or None)
            if r.status_code != 200:
                return {"is_error": True, "error": f"HTTP {r.status_code}"}
            return r.json()
    except Exception as e:
        logger.warning(f"[TOOLSVC] {path} failed: {e}")
        return {"is_error": True, "error": str(e)}


def _bad(payload: Any) -> bool:
    return payload is None or (isinstance(payload, dict) and payload.get("is_error"))


def _when(iso: str, fmt: str = "%b %d %H:%M UTC") -> str:
    try:
        return datetime.fromisoformat(str(iso).replace("Z", "+00:00")).astimezone(timezone.utc).strftime(fmt)
    except Exception:
        return str(iso or "")[:16]


def _coerce_float(raw_value: Any, default: float = 0.0) -> float:
    try:
        return float(raw_value)
    except (TypeError, ValueError):
        return default


def _subject(value: str) -> dict:
    return {"kind": "topic", "value": value}


# ── mappers: payload → (widget_type, id_prefix, config) ─────────────────────

def _map_earthquakes(raw_payload: Any):
    quakes = [q for q in (raw_payload if isinstance(raw_payload, list) else (raw_payload or {}).get("earthquakes") or []) if isinstance(q, dict)]
    quakes.sort(key=lambda quake: _coerce_float(quake.get("magnitude")), reverse=True)
    markers = []
    for quake in quakes[:40]:
        mag = _coerce_float(quake.get("magnitude"))
        color = "#ef4444" if mag >= 5 else "#f59e0b" if mag >= 3 else "#38bdf8"
        markers.append({"lat": quake.get("latitude"), "lon": quake.get("longitude"),
                        "label": f"M{mag:.1f} · {quake.get('place') or quake.get('title') or 'unknown'}",
                        "detail": f"{_when(quake.get('time'))} · depth {_coerce_float(quake.get('depth')):.0f} km",
                        "color": color})
    if not markers:
        return None
    biggest = quakes[0]
    return ("map", "earthquakes", {
        "title": "Recent earthquakes",
        "subtitle": f"{len(quakes)} in the USGS feed · biggest M{_coerce_float(biggest.get('magnitude')):.1f} {biggest.get('place') or ''}".strip(),
        "markers": markers, "zoom": 2, "subject": _subject("earthquakes")})


def _map_wildfires(raw_payload: Any):
    events = [event for event in ((raw_payload or {}).get("events") or []) if isinstance(event, dict)]
    markers = []
    for event in events[:40]:
        coords = event.get("coordinates") or {}
        size = _coerce_float(event.get("magnitudeValue"))
        markers.append({"lat": coords.get("lat"), "lon": coords.get("lng", coords.get("lon")),
                        "label": event.get("title") or "Wildfire",
                        "detail": f"{size:,.0f} {event.get('magnitudeUnit') or 'acres'} · {_when(event.get('date'), '%b %d')}",
                        "emoji": "🔥", "color": "#f97316"})
    if not markers:
        return None
    return ("map", "wildfires", {"title": "Active wildfires",
                                 "subtitle": f"{len(events)} open events · NASA EONET",
                                 "markers": markers, "zoom": 4, "subject": _subject("wildfires")})


def _map_iss(raw_payload: Any):
    position = (raw_payload or {}).get("position") or {}
    if position.get("latitude") is None:
        return None
    astro = (raw_payload or {}).get("astronauts") or {}
    people = [person.get("name") for person in (astro.get("people") or []) if isinstance(person, dict) and person.get("name")]
    total = astro.get("total") or len(people)
    return ("map", "iss", {
        "title": "International Space Station",
        "subtitle": f"{total} people in space · {_when(position.get('timestamp'), '%H:%M UTC')}",
        "markers": [{"lat": position.get("latitude"), "lon": position.get("longitude"), "label": "ISS",
                     "detail": f"{total} people in space: " + ", ".join(people[:6]) + (" …" if len(people) > 6 else ""),
                     "emoji": "🛰️", "color": "#a78bfa"}],
        "zoom": 3, "subject": _subject("the ISS")})


def _map_launches(raw_payload: Any):
    launches = [launch for launch in ((raw_payload or {}).get("launches") or []) if isinstance(launch, dict)]
    items = []
    for launch in launches[:8]:
        bits = [launch.get("status") or "", _when(launch.get("net"))]
        who = " · ".join(part for part in (launch.get("provider"), launch.get("padLocation")) if part)
        desc = " · ".join(bit for bit in bits if bit)
        if launch.get("missionDescription"):
            desc += f" — {str(launch['missionDescription'])[:220]}"
        items.append({"title": launch.get("name") or "Launch", "description": desc,
                      "url": launch.get("webcastUrl") or "", "image": launch.get("imageUrl") or "",
                      "meta": who, "badge": launch.get("statusAbbrev") or ""})
    if not items:
        return None
    return ("data_card", "launches", {"title": "Rocket launches", "icon": "🚀",
                                      "subtitle": f"{len(launches)} in the Launch Library window",
                                      "items": items, "subject": _subject("rocket launches")})


def _map_apod(raw_payload: Any):
    payload = raw_payload or {}
    url = payload.get("url") or payload.get("hdurl") or ""
    if payload.get("status") == "no_data" or not url:
        return ("data_card", "apod", {
            "title": "Astronomy picture of the day", "icon": "🔭",
            "answer": "NASA has not published today's picture yet — try again later in the day.",
            "items": [], "subject": _subject("NASA picture of the day")})
    title = payload.get("title") or "Astronomy picture of the day"
    if str(payload.get("mediaType") or payload.get("media_type") or "").lower() == "video":
        return ("data_card", "apod", {"title": title, "icon": "🔭", "answer": str(payload.get("explanation") or "")[:600],
                                      "items": [{"title": "Watch today's video", "url": url, "description": ""}],
                                      "subject": _subject("NASA picture of the day")})
    return ("image", "apod", {"title": title, "url": url,
                              "caption": str(payload.get("explanation") or "")[:300],
                              "subject": _subject("NASA picture of the day")})


def _map_moon(raw_payload: Any):
    payload = raw_payload or {}
    if not payload.get("phaseName"):
        return None
    return ("kpi_row", "moon", {
        "title": "The moon tonight",
        "metrics": [
            {"label": "Phase", "value": f"{payload.get('phaseEmoji') or ''} {payload.get('phaseName')}".strip()},
            {"label": "Illumination", "value": f"{_coerce_float(payload.get('illuminationPercent')):.0f}", "unit": "%"},
            {"label": "Age", "value": f"{_coerce_float(payload.get('ageInDays')):.1f}", "unit": "days"},
            {"label": "Next new moon", "value": _when(payload.get("nextNewMoonUtc"), "%b %d")},
            {"label": "Next full moon", "value": _when(payload.get("nextFullMoonUtc"), "%b %d")},
        ], "subject": _subject("the moon")})


def _map_tides(raw_payload: Any):
    predictions = [pred for pred in ((raw_payload or {}).get("predictions") or []) if isinstance(pred, dict)]
    if not predictions:
        return None
    metrics = []
    for pred in predictions[:6]:
        kind = str(pred.get("type") or "").lower()
        timestamp = str(pred.get("time") or "")
        metrics.append({"label": f"{'High' if kind == 'high' else 'Low'} tide",
                        "value": f"{_coerce_float(pred.get('height')):.2f}", "unit": "m",
                        "delta": f"at {timestamp[-5:] if len(timestamp) >= 5 else timestamp}",
                        "good": "up" if kind == "high" else "down"})
    station = predictions[0].get("stationId") or ""
    return ("kpi_row", "tides", {"title": "Tides today",
                                 "subtitle": f"NOAA station {station} (San Francisco)" if station else "NOAA",
                                 "metrics": metrics, "subject": _subject("tides")})


def _map_space_weather(raw_payload: Any):
    flares = [flare for flare in ((raw_payload or {}).get("flares") or []) if isinstance(flare, dict)]
    rows = [{"classType": flare.get("classType") or "", "peakTime": _when(flare.get("peakTime")),
             "region": flare.get("sourceLocation") or (f"AR{flare['activeRegionNumber']}" if flare.get("activeRegionNumber") else "—"),
             "link": f"[DONKI]({flare['link']})" if flare.get("link") else ""} for flare in flares[-20:]]
    rows.reverse()
    if not rows:
        return ("data_card", "space-weather", {"title": "Space weather", "icon": "☀️",
                                               "answer": "No solar flares in NASA's recent window — quiet sun.",
                                               "items": [], "subject": _subject("space weather")})
    return ("table", "space-weather", {
        "title": "Solar flares — recent", "icon": "☀️",
        "columns": [{"key": "classType", "label": "Class"}, {"key": "peakTime", "label": "Peak"},
                    {"key": "region", "label": "Region"}, {"key": "link", "label": "Source"}],
        "rows": rows, "subject": _subject("space weather")})


def _map_commodities(raw_payload: Any):
    payload = raw_payload or {}
    rows = []
    for side in ("gainers", "losers"):
        for row in (payload.get(side) or []):
            if isinstance(row, dict):
                rows.append({"ticker": row.get("ticker") or "", "name": row.get("name") or "",
                             "price": row.get("price"), "changePercent": row.get("changePercent"),
                             "unit": row.get("unit") or ""})
    if not rows:
        return None
    return ("table", "commodities", {
        "title": "Commodities & indices — movers",
        "subtitle": f"{payload.get('total') or len(rows)} instruments tracked",
        "columns": [{"key": "ticker", "label": "Ticker"}, {"key": "name", "label": "Name"},
                    {"key": "price", "label": "Price", "format": "number"},
                    {"key": "changePercent", "label": "Change", "format": "percent"},
                    {"key": "unit", "label": "Unit"}],
        "rows": rows, "sort": {"key": "changePercent", "dir": "desc"},
        "subject": _subject("commodities")})


def _map_trends(raw_payload: Any):
    trends = [trend for trend in ((raw_payload or {}).get("trends") or []) if isinstance(trend, dict)]
    trends.sort(key=lambda trend: _coerce_float(trend.get("volume")), reverse=True)
    rows = []
    for trend in trends[:25]:
        name = str(trend.get("name") or "").strip()
        url = trend.get("url") or ""
        rows.append({"name": f"[{name}]({url})" if url else name, "source": trend.get("source") or "",
                     "volume": trend.get("volume")})
    if not rows:
        return ("data_card", "trends", {"title": "Trending now", "icon": "📈",
                                        "answer": "Nothing is trending in the feeds right now.",
                                        "items": [], "subject": _subject("trending topics")})
    sources = (raw_payload or {}).get("sources") or {}
    live = [src_name for src_name, meta in sources.items() if isinstance(meta, dict) and (meta.get("count") or 0) > 0]
    return ("table", "trends", {
        "title": "Trending right now", "icon": "📈",
        "subtitle": f"{len(trends)} items · " + ", ".join(live[:6]) if live else f"{len(trends)} items",
        "columns": [{"key": "name", "label": "Topic"}, {"key": "source", "label": "Source"},
                    {"key": "volume", "label": "Volume", "format": "number"}],
        "rows": rows, "subject": _subject("trending topics")})


def _map_spark(raw_payload: Any):
    payload = raw_payload or {}
    metrics, subtitle = [], []
    for name, box in payload.items():
        if not isinstance(box, dict):
            continue
        activity = box.get("activity") if isinstance(box.get("activity"), dict) else None
        if activity:
            model = str(box.get("id") or name)
            metrics.append({"label": f"{model[:22]} tok/s", "value": f"{_coerce_float(activity.get('tok_s')):.1f}", "unit": "tok/s", "good": "up"})
            metrics.append({"label": "Running / waiting", "value": f"{int(_coerce_float(activity.get('running')))} / {int(_coerce_float(activity.get('waiting')))}"})
            metrics.append({"label": "KV cache", "value": f"{_coerce_float(activity.get('kv_pct')):.0f}", "unit": "%"})
            metrics.append({"label": "Prefix hit", "value": f"{_coerce_float(activity.get('prefix_hit_pct')):.0f}", "unit": "%", "good": "up"})
            metrics.append({"label": "TTFT", "value": f"{_coerce_float(activity.get('ttft_avg_s')):.1f}", "unit": "s", "good": "down"})
            subtitle.append(f"{model} {box.get('phase') or ''} · {box.get('health') or ''}".strip(" ·"))
        elif name.startswith("comfy"):
            queue_len = box.get("queue")
            metrics.append({"label": name.replace("_", " "), "value": "on" if box.get("active") else "off",
                            "delta": f"queue {queue_len}" if queue_len is not None else ""})
    if not metrics:
        return None
    return ("kpi_row", "spark", {"title": "DGX Sparks", "subtitle": " · ".join(subtitle)[:140],
                                 "metrics": metrics[:8], "subject": _subject("the sparks")})


def _map_portfolio(raw_payload: Any):
    payload = raw_payload or {}
    if payload.get("current_value") is None:
        return None
    pnl = _coerce_float(payload.get("pnl")); pct = _coerce_float(payload.get("pnl_pct"))
    return ("kpi_row", "portfolio", {
        "title": "Portfolio", "subtitle": f"bot {payload.get('bot_id') or ''} · {int(_coerce_float(payload.get('total_trades')))} trades",
        "metrics": [
            {"label": "Value", "value": f"{_coerce_float(payload.get('current_value')):,.0f}", "unit": "$"},
            {"label": "P&L", "value": f"{pnl:+,.0f}", "unit": "$", "delta": f"{pct:+.2f}%", "good": "up"},
            {"label": "Realized", "value": f"{_coerce_float(payload.get('realized_pnl')):+,.0f}", "unit": "$", "good": "up"},
            {"label": "Win rate", "value": f"{_coerce_float(payload.get('win_rate')):.0f}", "unit": "%", "good": "up"},
            {"label": "Open positions", "value": f"{int(_coerce_float(payload.get('open_positions')))}"},
            {"label": "Cash", "value": f"{_coerce_float(payload.get('cash')):,.0f}", "unit": "$"},
        ], "subject": _subject("my portfolio")})


def _map_positions(raw_payload: Any):
    rows = []
    for position in ((raw_payload or {}).get("positions") or []):
        if not isinstance(position, dict):
            continue
        entry, cur = _coerce_float(position.get("avg_entry_price")), _coerce_float(position.get("current_price"))
        pnl_pct = ((cur - entry) / entry * 100.0) if entry else 0.0
        rows.append({"ticker": position.get("ticker") or "", "qty": round(_coerce_float(position.get("qty")), 2),
                     "entry": round(entry, 2), "price": round(cur, 2), "pnl_pct": round(pnl_pct, 2),
                     "sector": position.get("sector") or "—"})
    if not rows:
        return None
    return ("table", "positions", {
        "title": "Open positions", "subtitle": f"{len(rows)} positions · ${_coerce_float((raw_payload or {}).get('total_value')):,.0f} total",
        "columns": [{"key": "ticker", "label": "Ticker"}, {"key": "qty", "label": "Qty", "format": "number"},
                    {"key": "entry", "label": "Entry", "format": "currency"}, {"key": "price", "label": "Price", "format": "currency"},
                    {"key": "pnl_pct", "label": "P&L", "format": "percent"}, {"key": "sector", "label": "Sector"}],
        "rows": rows, "sort": {"key": "pnl_pct", "dir": "desc"}, "subject": _subject("my positions")})


def _map_watchlist(raw_payload: Any):
    rows = [{"ticker": entry.get("ticker") or "", "source": entry.get("source") or "",
             "added": str(entry.get("added_at") or "")[:10], "health": entry.get("health_score")}
            for entry in (raw_payload if isinstance(raw_payload, list) else []) if isinstance(entry, dict)]
    if not rows:
        return None
    return ("table", "watchlist", {
        "title": "Watchlist", "subtitle": f"{len(rows)} tickers",
        "columns": [{"key": "ticker", "label": "Ticker"}, {"key": "source", "label": "Source"},
                    {"key": "added", "label": "Added"}, {"key": "health", "label": "Health", "format": "number"}],
        "rows": rows, "subject": _subject("my watchlist")})


def _map_market_regime(raw_payload: Any):
    regime = (raw_payload or {}).get("regime") or {}
    if not regime.get("regime_label"):
        return None
    return ("kpi_row", "regime", {
        "title": "Market regime", "subtitle": f"as of {str(regime.get('date') or '')[:10]}",
        "metrics": [
            {"label": "Regime", "value": str(regime.get("regime_label"))},
            {"label": "S&P breadth", "value": f"{_coerce_float(regime.get('breadth_sp500')):.0f}", "unit": "%"},
            {"label": "Dollar index", "value": f"{_coerce_float(regime.get('dollar_index')):.2f}", "delta": f"{_coerce_float(regime.get('dollar_change_5d')):+.2f}% 5d"},
            {"label": "VIX", "value": str(regime.get("vix_signal") or "—"), "delta": f"term {regime.get('vix_term_signal') or '—'}"},
            {"label": "Yields", "value": str(regime.get("yield_signal") or "—"), "delta": f"2y10y {_coerce_float(regime.get('yield_2y10y_spread')):+.2f}"},
        ], "subject": _subject("the market regime")})


def _map_garden(raw_payload: Any):
    payload = raw_payload or {}
    if "active_plants" not in payload:
        return None
    return ("kpi_row", "garden", {
        "title": "SmartGarden",
        "metrics": [
            {"label": "Active plants", "value": f"{int(_coerce_float(payload.get('active_plants')))}"},
            {"label": "Pending tasks", "value": f"{int(_coerce_float(payload.get('pending_tasks')))}", "good": "down"},
            {"label": "Due soon", "value": f"{int(_coerce_float(payload.get('tasks_due_soon')))}", "good": "down"},
            {"label": "Active pests", "value": f"{int(_coerce_float(payload.get('active_pests')))}", "good": "down"},
            {"label": "Recent harvests", "value": f"{int(_coerce_float(payload.get('recent_harvests')))}", "good": "up"},
        ], "subject": _subject("my garden")})


_MAPPERS = {
    "spark": _map_spark, "portfolio": _map_portfolio, "positions": _map_positions,
    "watchlist": _map_watchlist, "market_regime": _map_market_regime, "garden": _map_garden,
    "earthquakes": _map_earthquakes, "wildfires": _map_wildfires, "iss": _map_iss,
    "launches": _map_launches, "apod": _map_apod, "moon": _map_moon, "tides": _map_tides,
    "space_weather": _map_space_weather, "commodities": _map_commodities, "trends": _map_trends,
}


async def build_toolsvc_config(kind: str) -> Optional[tuple]:
    """(widget_type, id_prefix, config) for a kind, or None when the kind is
    unknown or its source did not answer — the caller falls through, it never
    renders a dead card."""
    spec = TOOLSVC_KINDS.get(kind)
    if not spec:
        return None
    payload = await toolsvc_get(spec["path"])
    if _bad(payload):
        return None
    try:
        return _MAPPERS[kind](payload)
    except Exception as e:
        logger.warning(f"[TOOLSVC] mapper for {kind} failed: {e}")
        return None
