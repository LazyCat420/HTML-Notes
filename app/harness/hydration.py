"""Unified server-side widget hydration, quality floor, and canvas commit helper.

Previously, legacy `/agent` ran ~450 lines of hydration while `USE_SHARED_RUNTIME`
(`local_executor.py` -> `canvas_service.upsert_widget`) skipped ALL hydration and
quality floors. Now EVERY widget placed by the harness goes through one function.
"""
from __future__ import annotations

import json
import logging
import uuid
from typing import Any, Dict, Optional, Tuple

from bs4 import BeautifulSoup

from app.canvas_dismiss import sanitize_widget_id
from app.widgets.factory import WIDGET_RENDERERS, generate_widget_html

logger = logging.getLogger("html_notes.harness.hydration")

SINGLETON_WIDGET_TYPES = frozenset({
    "weather",
    "map",
    "settings",
    "watch",
    "app_grid",
    "quality_profile",
    "mini_music_player",
    "youtube_player",
})

WIDGET_CATALOG: Tuple[Dict[str, Any], ...] = (
    {"type": "data_card", "description": "Rich structured briefing, news list, or research card (title, subtitle, answer/content, items[], sources[])", "is_singleton": False},
    {"type": "stock_card", "description": "Live interactive stock quote, range chart, technicals, and fundamentals card", "is_singleton": False},
    {"type": "crypto_card", "description": "Crypto token price, chart, and on-chain stats card", "is_singleton": False},
    {"type": "checklist", "description": "Interactive checklist / list of items (title, items[])", "is_singleton": False},
    {"type": "table", "description": "Structured sortable/scannable table (title, columns[], rows[][])", "is_singleton": False},
    {"type": "kpi_row", "description": "Compact row of headline metric KPIs (title, metrics[{label, value, delta}])", "is_singleton": False},
    {"type": "chart", "description": "Line/bar/pie chart (title, chart_type, labels[], datasets[])", "is_singleton": False},
    {"type": "multi_chart", "description": "Multi-series comparison chart", "is_singleton": False},
    {"type": "youtube_player", "description": "3D CRT YouTube video player (video_id, title, candidates[], query)", "is_singleton": True},
    {"type": "mini_music_player", "description": "3D Walkman music player supporting explicit track queues (local/favorites/playlists/smart mixes) or genre/artist SSE radio", "is_singleton": True},
    {"type": "weather", "description": "Weather forecast card (location, current, hourly, daily)", "is_singleton": True},
    {"type": "map", "description": "Interactive Leaflet map with markers and optional traffic", "is_singleton": True},
    {"type": "scoreboard", "description": "Live sports scores card", "is_singleton": False},
    {"type": "image", "description": "Visual image gallery (ONLY when pictures are requested or paired with an answer)", "is_singleton": False},
    {"type": "timeline", "description": "Chronological timeline card (title, events[])", "is_singleton": False},
    {"type": "versus_card", "description": "Side-by-side comparison card", "is_singleton": False},
    {"type": "profile_card", "description": "Entity or person profile summary card", "is_singleton": False},
    {"type": "progress", "description": "Progress bar / tracker card", "is_singleton": False},
    {"type": "notes", "description": "Editable note viewer/editor card", "is_singleton": False},
    {"type": "clock", "description": "Live clock or timer widget", "is_singleton": False},
    {"type": "converter", "description": "Unit or currency converter widget", "is_singleton": False},
    {"type": "reminder", "description": "Countdown / reminder widget", "is_singleton": False},
    {"type": "app_grid", "description": "Portal App Hub launcher grid", "is_singleton": True},
    {"type": "watch", "description": "Active standing watches manager", "is_singleton": True},
    {"type": "settings", "description": "Theme and appearance settings panel", "is_singleton": True},
    {"type": "action_confirm", "description": "Human-in-the-loop confirmation card for destructive container actions", "is_singleton": False},
    {"type": "products", "description": "Product comparison cards", "is_singleton": False},
    {"type": "wallet_graph", "description": "On-chain token holder graph", "is_singleton": False},
    {"type": "iframe_app", "description": "Sandboxed reader/embed app window", "is_singleton": False},
    {"type": "quality_profile", "description": "Learned source quality & burned domains panel", "is_singleton": True},
    {"type": "custom", "description": "Sandboxed custom interactive HTML/CSS/JS widget", "is_singleton": False},
)


def is_singleton_widget(widget_type: str) -> bool:
    return widget_type in SINGLETON_WIDGET_TYPES


async def hydrate_widget_config(
    widget_type: str,
    config: Dict[str, Any],
    *,
    query_hint: str = "",
) -> Tuple[str, Dict[str, Any]]:
    """Hydrate shorthand or partial widget configs and enforce the quality floor.

    Returns `(effective_widget_type, hydrated_config)`.
    """
    import app.main as main

    cfg = dict(config or {})
    wtype = (widget_type or "data_card").strip()

    # Coerce unknown widget types cleanly to data_card
    if wtype not in WIDGET_RENDERERS:
        cfg.setdefault("title", wtype.replace("_", " ").title())
        wtype = "data_card"

    # Hydrate toolsvc shorthand (e.g., {"toolsvc": "earthquakes"})
    if cfg.get("toolsvc"):
        try:
            from app.services.toolsvc import build_toolsvc_config

            built = await build_toolsvc_config(str(cfg["toolsvc"]).strip())
            if built and len(built) == 3 and built[0] and isinstance(built[2], dict):
                wtype, cfg = built[0], built[2]
        except Exception as e:
            logger.warning("toolsvc hydration failed for %s: %s", cfg.get("toolsvc"), e)

    # Hydrate image widgets: always verify/re-source rather than trusting raw model URLs
    if wtype == "image":
        raw_query = str(cfg.get("image_query") or cfg.get("query") or cfg.get("title") or "").strip()
        if not raw_query and isinstance(cfg.get("images"), list):
            caps = [
                str(im.get("caption") or im.get("alt") or "").strip()
                for im in cfg["images"]
                if isinstance(im, dict)
            ]
            raw_query = next((c for c in caps if c), "")
        if raw_query and not cfg.get("_verified_images"):
            try:
                built_img = await main.build_image_config(raw_query)
                if built_img and built_img.get("images"):
                    preserved = {k: v for k, v in cfg.items() if k not in ("image_query", "query", "images")}
                    cfg = {**preserved, **built_img, "_verified_images": True}
            except Exception as e:
                logger.warning("image hydration failed for %s: %s", raw_query, e)

    # Hydrate stock_card if caller passed only symbol / range
    if wtype == "stock_card" and cfg.get("symbol") and not cfg.get("values"):
        sym = str(cfg["symbol"]).strip().upper()
        rng = str(cfg.get("range") or "1mo")
        try:
            snap = await main.stock_snapshot(sym, rng)
            if isinstance(snap, dict) and not snap.get("is_error"):
                merged = dict(snap)
                merged.update({k: v for k, v in cfg.items() if v is not None})
                cfg = merged
        except Exception as e:
            logger.warning("stock_card hydration failed for %s: %s", sym, e)

    # Hydrate weather if caller passed only location/city without temperature data
    if wtype == "weather" and (cfg.get("location") or cfg.get("city")) and not cfg.get("current"):
        loc = str(cfg.get("location") or cfg.get("city"))
        try:
            wdata = await main.get_weather(loc)
            if isinstance(wdata, dict) and not wdata.get("is_error"):
                cfg = {**wdata, **{k: v for k, v in cfg.items() if k not in ("current", "daily", "hourly") or v}}
        except Exception as e:
            logger.warning("weather hydration failed for %s: %s", loc, e)

    # Hydrate image gallery if caller supplied image_query without images[]
    if wtype == "image" and cfg.get("image_query") and not cfg.get("images"):
        try:
            built = await main.build_image_config(str(cfg["image_query"]))
            if isinstance(built, dict) and built.get("images"):
                cfg = {**built, **{k: v for k, v in cfg.items() if k != "images"}}
        except Exception as e:
            logger.warning("image hydration failed: %s", e)

    # Hydrate map if caller supplied map_query without markers/center
    if wtype == "map" and cfg.get("map_query") and not cfg.get("markers"):
        try:
            built = await main.build_map_config(str(cfg["map_query"]))
            if isinstance(built, dict):
                cfg = {**built, **cfg}
        except Exception as e:
            logger.warning("map hydration failed: %s", e)

    # Hydrate checklist: coerce string items to {text, checked} dicts if needed
    if wtype == "checklist":
        raw_items = cfg.get("items") or []
        norm_items = []
        for it in raw_items:
            if isinstance(it, str) and it.strip():
                norm_items.append({"text": it.strip(), "checked": False})
            elif isinstance(it, dict) and (it.get("text") or it.get("title") or it.get("label")):
                norm_items.append({
                    "text": str(it.get("text") or it.get("title") or it.get("label")).strip(),
                    "checked": bool(it.get("checked", False)),
                })
        cfg["items"] = norm_items
        cfg.setdefault("title", "Checklist")

    # Hydrate youtube_player: ensure video_id is populated when only query provided
    if wtype == "youtube_player" and not cfg.get("video_id") and cfg.get("query"):
        try:
            from app.services.hub.wallgarden_hub import wallgarden_hub

            hits = await main.search_youtube_videos(str(cfg["query"]), limit=6)
            hits = await wallgarden_hub.filter_videos(hits or [])
            if hits:
                cfg["video_id"] = hits[0].get("video_id") or hits[0].get("id") or ""
                cfg.setdefault("title", hits[0].get("title") or cfg["query"])
                cfg["candidates"] = [h.get("video_id") or h.get("id") for h in hits[1:5] if h.get("video_id") or h.get("id")]
        except Exception as e:
            logger.warning("youtube_player hydration failed: %s", e)

    # Normalize mini_music_player config defaults
    if wtype == "mini_music_player":
        cfg.setdefault("autoplay", True)

    # Enforce unified quality floor on data_card (no bare link walls / empty summaries)
    if wtype == "data_card":
        try:
            if main._data_card_quality_gap(cfg):
                cfg = await main._ensure_data_card_quality(cfg, query_hint=query_hint or cfg.get("title", ""))
        except Exception as e:
            logger.debug("data_card quality floor check skipped: %s", e)

    return wtype, cfg


async def commit_widget_to_canvas(
    session_id: str,
    widget_type: str,
    config: Dict[str, Any],
    *,
    widget_id: Optional[str] = None,
    req_seq: int = 0,
    user_message: str = "",
) -> Tuple[str, Optional[str], str, Dict[str, Any]]:
    """Hydrate, render, commit to live session canvas, and return `(resolved_id, sse_event, wtype, cfg)`."""
    import app.main as main
    from app.canvas_manager import commit_canvas, remember_widget_recipe, remember_widget_subject

    wtype, cfg = await hydrate_widget_config(widget_type, config, query_hint=user_message)

    if widget_id:
        resolved_id = sanitize_widget_id(widget_id)
    elif wtype == "settings":
        resolved_id = "settings-panel"
    elif wtype == "watch":
        resolved_id = "watch-list"
    elif wtype == "app_grid":
        resolved_id = "app-hub"
    elif wtype == "mini_music_player":
        resolved_id = "music-player"
    elif wtype == "youtube_player":
        resolved_id = "youtube-player"
    elif wtype == "custom":
        resolved_id = sanitize_widget_id(f"widget-{uuid.uuid4().hex[:8]}")
    else:
        prefix = wtype.replace("_", "-")
        resolved_id = sanitize_widget_id(f"{prefix}-{uuid.uuid4().hex[:8]}")

    # Persist sandboxed custom widget documents under widget_state so /widgets/custom/<id> serves them
    if wtype == "custom":
        from app import database

        prev_raw = database.get_widget_state(f"custom:{resolved_id}")
        prev: Dict[str, Any] = {}
        if prev_raw:
            try:
                loaded = json.loads(prev_raw)
                if isinstance(loaded, dict):
                    prev = loaded
            except Exception:
                prev = {}
        merged_custom = {
            "title": cfg.get("title") or prev.get("title") or "Custom Widget",
            "html": cfg.get("html") if cfg.get("html") is not None else (
                cfg.get("htmlContent") if cfg.get("htmlContent") is not None else prev.get("html", "")
            ),
            "css": cfg.get("css") if cfg.get("css") is not None else (
                cfg.get("cssContent") if cfg.get("cssContent") is not None else prev.get("css", "")
            ),
            "js": cfg.get("js") if cfg.get("js") is not None else (
                cfg.get("jsContent") if cfg.get("jsContent") is not None else prev.get("js", "")
            ),
        }
        database.set_widget_state(f"custom:{resolved_id}", json.dumps(merged_custom))
        cfg = merged_custom

    def _mutate(soup: BeautifulSoup) -> None:
        if main._place_media_widget(soup, wtype, resolved_id, cfg, req_seq):
            return
        grid = soup.select_one("#dashboard-grid")
        if grid is None:
            grid_node = BeautifulSoup('<div id="dashboard-grid" class="dashboard-grid"></div>', "html.parser")
            soup.append(grid_node)
            grid = soup.select_one("#dashboard-grid")
        html = generate_widget_html(wtype, resolved_id, cfg)
        node = BeautifulSoup(html, "html.parser")
        main._stamp_media_seq(node, wtype, req_seq)
        existing = soup.find(id=resolved_id)
        if existing is None and is_singleton_widget(wtype):
            existing = soup.find(attrs={"data-widget-type": wtype})
            if existing is not None and existing.get("id"):
                existing.replace_with(node)
                return
        if existing is not None:
            existing.replace_with(node)
        else:
            grid.insert(0, node)

    sse_event = await commit_canvas(session_id, _mutate)
    if sse_event:
        try:
            remember_widget_recipe(session_id, resolved_id, wtype, cfg)
            remember_widget_subject(session_id, resolved_id, wtype, cfg)
        except Exception as e:
            logger.debug("Widget memory bookkeeping skipped: %s", e)
    return resolved_id, sse_event, wtype, cfg
