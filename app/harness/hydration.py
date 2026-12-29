"""Unified server-side widget hydration, quality floor, and canvas commit helper.

Every widget placed by the in-repo harness passes through one hydration and
commit pipeline: live config enrichment, image re-sourcing, toolsvc telemetry,
sandboxed custom widget persistence, data-card quality floor, and recipe/subject
bookkeeping.
"""
from __future__ import annotations

import json
import logging
import re
import uuid
from typing import Any, Dict, Optional, Tuple

from bs4 import BeautifulSoup

from app.canvas_dismiss import sanitize_widget_id
from app.recipe_text import (  # noqa: F401 — re-exported for existing callers/tests
    _BULLET_LINE_RE,
    _CALORIE_CONSTRAINT_RE,
    _COOKABLE_FOOD_RE,
    _COOK_VERB_RE,
    _CULINARY_STOCK_RE,
    _DIRECT_NUTRITION_QUESTION_RE,
    _DISH_PAIR_RE,
    _DISH_QUERY_RE,
    _FALSE_RECIPE_RE,
    _FOOD_WORD_RE,
    _HOW_TO_COOK_RE,
    _INGREDIENT_HEADING_RE,
    _INGREDIENT_WORD_RE,
    _MARKDOWN_HEADING_RE,
    _NON_COOKING_INTENT_RE,
    _NUMBERED_STEP_LINE_RE,
    _NUTRITION_INTENT_RE,
    _OTHER_SECTION_RE,
    _PLACEHOLDER_RE,
    _RECIPE_WORD_RE,
    _STEP_HEADING_RE,
    _STEP_VERB_RE,
    _clean_recipe_entry,
    _is_headingless_step_line,
    _recipe_answer_is_substantive,
    _recipe_inline_entries,
    _recipe_sections,
    _substantive_ingredients,
    _substantive_steps,
    _text_has_cooking_intent,
    _text_has_non_cooking_intent,
    _text_is_explicit_cooking_request,
)
from app.widgets.factory import WIDGET_RENDERERS, generate_widget_html
from app.widgets.versus_normalize import normalize_versus_card_config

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

_SINGLETON_IDS: Dict[str, str] = {
    "settings": "settings-panel",
    "watch": "watch-list",
    "app_grid": "app-hub",
    "mini_music_player": "music-player",
    "youtube_player": "youtube-player",
}

WIDGET_CATALOG: Tuple[Dict[str, Any], ...] = (
    {"type": "data_card", "description": "Rich structured briefing, news list, or research card (title, subtitle, answer/content, items[], sources[])", "is_singleton": False},
    {"type": "stock_card", "description": "Live interactive stock quote, range chart, technicals, and fundamentals card", "is_singleton": False},
    {"type": "crypto_card", "description": "Crypto token price, chart, and on-chain stats card", "is_singleton": False},
    {"type": "checklist", "description": "Interactive checklist / list of items (title, items[])", "is_singleton": False},
    {"type": "table", "description": "Structured sortable/scannable table (title, columns[], rows[][])", "is_singleton": False},
    {"type": "kpi_row", "description": "Compact row of headline metric KPIs (title, metrics[{label, value, delta}])", "is_singleton": False},
    {"type": "chart", "description": "Line/bar/pie chart (title, chart_type, labels[], datasets[])", "is_singleton": False},
    {"type": "multi_chart", "description": "Multi-series comparison chart", "is_singleton": False},
    {"type": "youtube_player", "description": "16:9 TV video widget (video_id, title, candidates[], query)", "is_singleton": True},
    {"type": "mini_music_player", "description": "2D Paper Negative music card supporting explicit track queues (local/favorites/playlists/smart mixes) or genre/artist SSE radio", "is_singleton": True},
    {"type": "weather", "description": "Weather forecast card (location, current, hourly, daily)", "is_singleton": True},
    {"type": "map", "description": "Interactive Leaflet map with markers and optional traffic", "is_singleton": True},
    {"type": "scoreboard", "description": "Live sports scores card", "is_singleton": False},
    {"type": "image", "description": "Visual image gallery (ONLY when pictures are requested or paired with an answer)", "is_singleton": False},
    {"type": "timeline", "description": "Chronological timeline card (title, events[])", "is_singleton": False},
    {"type": "versus_card", "description": "Side-by-side comparison card (title, subtitle?, entities:[{name, caption?, image?}], rows:[{label, values:[...], winner?: 0|1|null}], verdict?)", "is_singleton": False},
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


async def _hydrate_toolsvc(wtype: str, cfg: Dict[str, Any]) -> Tuple[str, Dict[str, Any]]:
    kind = str(cfg.get("toolsvc") or "").strip()
    if not kind:
        return wtype, cfg
    try:
        from app.services.toolsvc import build_toolsvc_config

        built = await build_toolsvc_config(kind)
        if built and len(built) == 3 and built[0] and isinstance(built[2], dict):
            return built[0], built[2]
    except Exception as e:
        logger.warning("toolsvc hydration failed for %s: %s", kind, e)
    return wtype, cfg


def _extract_image_query(cfg: Dict[str, Any]) -> str:
    for key in ("image_query", "query", "title"):
        val = str(cfg.get(key) or "").strip()
        if val:
            return val
    imgs = cfg.get("images")
    if not isinstance(imgs, list):
        return ""
    for im in imgs:
        if isinstance(im, dict):
            cap = str(im.get("caption") or im.get("alt") or "").strip()
            if cap:
                return cap
    return ""


async def _hydrate_image(cfg: Dict[str, Any], main: Any) -> Dict[str, Any]:
    if cfg.get("_verified_images"):
        return cfg
    raw_query = _extract_image_query(cfg)
    if not raw_query:
        return cfg
    try:
        built_img = await main.build_image_config(raw_query)
        if built_img and built_img.get("images"):
            preserved = {k: v for k, v in cfg.items() if k not in ("image_query", "query", "images")}
            return {**preserved, **built_img, "_verified_images": True}
    except Exception as e:
        logger.warning("image hydration failed for %s: %s", raw_query, e)
    return cfg


async def _hydrate_stock_card(cfg: Dict[str, Any], main: Any) -> Dict[str, Any]:
    if not cfg.get("symbol") or cfg.get("values"):
        return cfg
    sym = str(cfg["symbol"]).strip().upper()
    try:
        snap = await main.stock_snapshot(sym, range_=str(cfg.get("range") or "1mo"))
        if snap and not snap.get("is_error"):
            return {**snap, **cfg, "symbol": sym}
    except Exception as e:
        logger.warning("stock_card hydration failed for %s: %s", sym, e)
    return cfg


async def _hydrate_crypto_card(cfg: Dict[str, Any], main: Any) -> Dict[str, Any]:
    if cfg.get("price") is not None and cfg.get("values"):
        return cfg
    raw_ref = str(cfg.get("coin_id") or cfg.get("symbol") or cfg.get("title") or "").strip()
    if not raw_ref:
        return cfg
    try:
        data = await main.build_crypto_card_config(raw_ref, range_=str(cfg.get("range") or "30d"))
        if data and not data.get("is_error"):
            # Authoritative market data takes precedence over null/empty model placeholders.
            overrides = {k: v for k, v in cfg.items() if k in ("title", "subtitle", "range") and v not in (None, "")}
            return {**data, **overrides}
    except Exception as e:
        logger.warning("crypto_card hydration failed: %s", e)
    return cfg


async def _hydrate_weather(cfg: Dict[str, Any], main: Any) -> Dict[str, Any]:
    if not cfg.get("location") or cfg.get("current"):
        return cfg
    try:
        wx = await main.get_weather(str(cfg["location"]))
        if wx and not wx.get("is_error"):
            return {**wx, **cfg}
    except Exception as e:
        logger.warning("weather hydration failed: %s", e)
    return cfg


def _hydrate_versus_card(cfg: Dict[str, Any]) -> Dict[str, Any]:
    return normalize_versus_card_config(cfg)


def _hydrate_checklist(cfg: Dict[str, Any]) -> Dict[str, Any]:
    raw_items = cfg.get("items")
    if isinstance(raw_items, list):
        norm_items = []
        for it in raw_items:
            if isinstance(it, str) and it.strip():
                norm_items.append({"text": it.strip(), "done": False, "checked": False})
            elif isinstance(it, dict):
                label = str(it.get("text") or it.get("title") or it.get("label") or "").strip()
                if label:
                    is_done = bool(it.get("done", it.get("checked", False)))
                    norm_items.append({"text": label, "done": is_done, "checked": is_done})
        cfg["items"] = norm_items
    cfg.setdefault("title", "Checklist")
    return cfg


def _sanitize_data_card_items(cfg: Dict[str, Any]) -> Dict[str, Any]:
    """Ensure `data_card` items only carry valid http(s) URLs; move non-URL values into description."""
    for key in ("items", "sources"):
        raw = cfg.get(key)
        if not isinstance(raw, list):
            continue
        cleaned = []
        for it in raw:
            if not isinstance(it, dict):
                cleaned.append(it)
                continue
            item = dict(it)
            raw_url = str(item.get("url") or "").strip()
            if raw_url and not raw_url.lower().startswith(("http://", "https://")):
                item.pop("url", None)
                if raw_url != "#" and not item.get("description"):
                    item["description"] = raw_url
            cleaned.append(item)
        cfg[key] = cleaned
    return cfg


async def _hydrate_youtube_player(cfg: Dict[str, Any], main: Any) -> Dict[str, Any]:
    if cfg.get("video_id") or not cfg.get("query"):
        return cfg
    try:
        from app.services.hub.wallgarden_hub import wallgarden_hub

        hits = await main.search_youtube_videos(str(cfg["query"]), limit=6)
        from app.services.youtube_helpers import prefer_footage
        hits = prefer_footage(await wallgarden_hub.filter_videos(hits or []), str(cfg["query"]))
        if hits:
            top_id = hits[0].get("video_id") or hits[0].get("id") or ""
            cfg["video_id"] = top_id
            cfg.setdefault("title", hits[0].get("title") or cfg["query"])
            cfg["candidates"] = [h.get("video_id") or h.get("id") for h in hits[1:5] if h.get("video_id") or h.get("id")]
    except Exception as e:
        logger.warning("youtube_player hydration failed: %s", e)
    return cfg


def _is_recipe_request(query_hint: str, cfg: Dict[str, Any]) -> bool:
    from app.recipe_text import _text_is_excluded_from_recipe
    from app.utils import _data_card_prose, _items_of

    query = str(query_hint or "").strip()
    title = str(cfg.get("title") or "").strip()
    if query and _text_is_excluded_from_recipe(query):
        return False
    if query and _text_has_cooking_intent(query):
        return True
    if (_NUTRITION_INTENT_RE.search(query)
            and not _RECIPE_WORD_RE.search(query)
            and not _CALORIE_CONSTRAINT_RE.search(query)):
        return False
    if _text_has_non_cooking_intent(title) and not _text_is_explicit_cooking_request(title):
        return False
    if _RECIPE_WORD_RE.search(title) and _text_has_cooking_intent(title):
        return True
    if _data_card_prose(cfg):
        return False
    if _text_has_cooking_intent(title):
        return True
    return any(_text_has_cooking_intent(str(it.get("title") or ""))
               for it in _items_of(cfg))


async def _synthesize_recipe_card(cfg: Dict[str, Any], query_hint: str,
                                  main: Any) -> Optional[Dict[str, Any]]:
    q = (query_hint or cfg.get("title") or "").strip()
    if not q:
        return None
    builder = getattr(main, "build_answer_config", None)
    try:
        from app.recipe_extract import build_recipe_card
        built = await build_recipe_card(q)
        if built is None and callable(builder):
            built = await builder(q)
    except Exception as e:
        logger.warning("recipe answer synthesis failed for %r: %s", q, e)
        return None
    if not isinstance(built, dict):
        return None
    from app.utils import _data_card_prose

    answer = _data_card_prose(built)
    if not _recipe_answer_is_substantive(answer):
        return None
    merged = dict(cfg)
    merged["answer"] = answer
    if "content" in merged:
        merged["content"] = answer
    sources = built.get("items") or built.get("sources")
    if sources:
        merged["items"] = sources
        merged.pop("sources", None)
    for key in ("title", "subtitle", "overview", "icon", "image"):
        if built.get(key) and not merged.get(key):
            merged[key] = built[key]
    logger.info("[QUALITY] synthesized a substantive recipe answer for %r", q)
    from app.recipe_extract import clean_recipe_card
    return clean_recipe_card(merged, answer)


async def _hydrate_data_card(
    cfg: Dict[str, Any], query_hint: str, main: Any, *, allow_recipe_synthesis: bool = True
) -> Dict[str, Any]:
    from app.utils import _data_card_prose

    cfg = _sanitize_data_card_items(cfg)
    hint = query_hint or cfg.get("title", "")
    if _is_recipe_request(hint, cfg):
        answer = _data_card_prose(cfg)
        if not _recipe_answer_is_substantive(answer):
            synthesized = (
                await _synthesize_recipe_card(cfg, hint, main)
                if allow_recipe_synthesis
                else None
            )
            if synthesized is None:
                raise ValueError(
                    "Recipe data_card requires '## Ingredients' (with measurements) and "
                    "'## Steps' (with numbered instructions and bake temperature if baked) "
                    "inside config.answer."
                )
            return synthesized
        # Normalize prose carried in summary/overview so the quality floor and
        # bare-link backstop treat it as the committed recipe answer.
        from app.recipe_extract import clean_recipe_card
        cfg = clean_recipe_card(cfg, answer)
    try:
        if main._data_card_quality_gap(cfg):
            return await main._ensure_data_card_quality(cfg, query_hint=hint)
    except Exception as e:
        logger.debug("data_card quality floor check skipped: %s", e)
    return cfg


def _check_table_budget(cfg: dict, query: str) -> None:
    """Give the agent a chance to correct price ranges before claiming a match."""
    amount = r"([0-9][0-9,]*(?:\.\d+)?)"
    limit = re.search(r"\b(under|below|less than|up to|at most)\s*\$\s*" + amount, query, re.I)
    if not limit:
        return
    ceiling = float(limit[2].replace(",", ""))
    strict = limit[1].lower() not in ("up to", "at most")
    for index, column in enumerate(cfg.get("columns") or []):
        if not re.search(r"\b(price|cost)\b", str(column), re.I):
            continue
        for row in cfg.get("rows") or []:
            if not isinstance(row, list) or len(row) <= index:
                continue
            price = str(row[index]).strip()
            match = re.match(r"(?:USD\s*)?[~$ ]*" + amount + r"(?:\s*(?:[-–—]|to)\s*\$?\s*" + amount + r")?", price, re.I)
            if not match:
                continue
            high = max(float(v.replace(",", "")) for v in match.groups() if v)
            if high > ceiling or (strict and high == ceiling):
                raise ValueError(f"Remove prices outside {limit[0]} including ranges, then retry the table.")


async def hydrate_widget_config(
    widget_type: str,
    config: Dict[str, Any],
    *,
    query_hint: str = "",
    allow_recipe_synthesis: bool = True,
) -> Tuple[str, Dict[str, Any]]:
    """Hydrate shorthand or partial widget configs and enforce the quality floor."""
    import app.main as main

    cfg = dict(config or {})
    wtype = (widget_type or "data_card").strip()
    if wtype not in WIDGET_RENDERERS:
        cfg.setdefault("title", wtype.replace("_", " ").title())
        wtype = "data_card"

    wtype, cfg = await _hydrate_toolsvc(wtype, cfg)

    async_hydrators = {
        "image": _hydrate_image,
        "stock_card": _hydrate_stock_card,
        "crypto_card": _hydrate_crypto_card,
        "weather": _hydrate_weather,
        "youtube_player": _hydrate_youtube_player,
    }
    if wtype in async_hydrators:
        cfg = await async_hydrators[wtype](cfg, main)
    elif wtype == "scoreboard" and not cfg.get("events"):
        league = main.resolve_league(query_hint) or main.resolve_league(cfg.get("league") or "")
        cfg = await main.sports_scores(league) if league else {}
        if not cfg.get("events"):
            raise ValueError("No verified fixtures available. Report unavailable scores without a scoreboard.")
    elif wtype == "table":
        _check_table_budget(cfg, query_hint)
    elif wtype == "checklist":
        cfg = _hydrate_checklist(cfg)
    elif wtype == "versus_card":
        cfg = _hydrate_versus_card(cfg)
        if re.search(r"\b(?:backend|framework|throughput|latency|streaming|benchmark)\b", query_hint, re.I):
            rows = str(cfg.get("rows") or [])
            if re.search(r"\d[\d.,]*\s*(?:ms|req/s|rps|connections|streams|%)", rows, re.I) and "https://" not in rows:
                raise ValueError("Use qualitative tradeoffs or cite the benchmark URL and setup in the comparison rows.")
    elif wtype == "mini_music_player":
        cfg.setdefault("autoplay", True)
    elif wtype == "data_card":
        cfg = await _hydrate_data_card(cfg, query_hint, main, allow_recipe_synthesis=allow_recipe_synthesis)

    return wtype, cfg


def _resolve_widget_id(wtype: str, widget_id: Optional[str]) -> str:
    if widget_id:
        return sanitize_widget_id(widget_id)
    if wtype in _SINGLETON_IDS:
        return _SINGLETON_IDS[wtype]
    prefix = "widget" if wtype == "custom" else wtype.replace("_", "-")
    return sanitize_widget_id(f"{prefix}-{uuid.uuid4().hex[:8]}")


def _pick_custom_field(cfg: Dict[str, Any], prev: Dict[str, Any], key: str, alt_key: str) -> str:
    if cfg.get(key) is not None:
        return str(cfg[key])
    if cfg.get(alt_key) is not None:
        return str(cfg[alt_key])
    return str(prev.get(key, ""))


def _persist_custom_widget(resolved_id: str, cfg: Dict[str, Any]) -> Dict[str, Any]:
    from app import database

    prev: Dict[str, Any] = {}
    prev_raw = database.get_widget_state(f"custom:{resolved_id}")
    if prev_raw:
        try:
            loaded = json.loads(prev_raw)
            if isinstance(loaded, dict):
                prev = loaded
        except Exception:
            prev = {}
    merged = {
        "title": cfg.get("title") or prev.get("title") or "Custom Widget",
        "html": _pick_custom_field(cfg, prev, "html", "htmlContent"),
        "css": _pick_custom_field(cfg, prev, "css", "cssContent"),
        "js": _pick_custom_field(cfg, prev, "js", "jsContent"),
    }
    database.set_widget_state(f"custom:{resolved_id}", json.dumps(merged))
    return merged


def _place_widget_node(
    soup: BeautifulSoup,
    main: Any,
    wtype: str,
    resolved_id: str,
    cfg: Dict[str, Any],
    req_seq: int,
) -> None:
    if main._place_media_widget(soup, wtype, resolved_id, cfg, req_seq):
        return
    grid = soup.select_one("#dashboard-grid")
    if grid is None:
        soup.append(BeautifulSoup('<div id="dashboard-grid" class="dashboard-grid"></div>', "html.parser"))
        grid = soup.select_one("#dashboard-grid")
    node = BeautifulSoup(generate_widget_html(wtype, resolved_id, cfg), "html.parser")
    main._stamp_media_seq(node, wtype, req_seq)
    existing = soup.find(id=resolved_id)
    if existing is None and is_singleton_widget(wtype):
        existing = soup.find(attrs={"data-widget-type": wtype})
    if existing is not None:
        existing.replace_with(node)
    else:
        grid.insert(0, node)


async def commit_widget_to_canvas(
    session_id: str,
    widget_type: str,
    config: Dict[str, Any],
    *,
    widget_id: Optional[str] = None,
    req_seq: int = 0,
    user_message: str = "",
    already_hydrated: bool = False,
) -> Tuple[str, Optional[str], str, Dict[str, Any]]:
    """Hydrate (unless already hydrated), render, commit to live session canvas, and return `(resolved_id, sse_event, wtype, cfg)`."""
    import app.main as main
    from app.canvas_manager import commit_canvas, remember_widget_recipe, remember_widget_subject

    if already_hydrated:
        wtype, cfg = widget_type, dict(config or {})
    else:
        wtype, cfg = await hydrate_widget_config(widget_type, config, query_hint=user_message)
    resolved_id = _resolve_widget_id(wtype, widget_id)
    if wtype == "custom":
        cfg = _persist_custom_widget(resolved_id, cfg)

    sse_event = await commit_canvas(
        session_id,
        lambda soup: _place_widget_node(soup, main, wtype, resolved_id, cfg, req_seq),
    )
    if sse_event:
        try:
            remember_widget_recipe(session_id, resolved_id, wtype, cfg)
            remember_widget_subject(session_id, resolved_id, wtype, cfg)
        except Exception as e:
            logger.debug("widget recipe/subject bookkeeping skipped: %s", e)
    return resolved_id, sse_event, wtype, cfg


async def claim_and_commit_widget(
    ctx: Any,
    widget_type: str,
    config: Dict[str, Any],
    *,
    widget_id: Optional[str] = None,
    already_hydrated: bool = False,
    commit_fn: Any = None,
) -> Tuple[Optional[str], Optional[str], str, Dict[str, Any], bool]:
    """Claim a turn widget slot, commit to canvas, and release the claim on any failure/exception."""
    slot_id = widget_id or _resolve_widget_id(widget_type, None)
    if not ctx.try_claim_widget_slot(slot_id):
        return None, None, widget_type, dict(config or {}), False
    committed = False
    commit_impl = commit_fn or commit_widget_to_canvas
    try:
        rid, evt, wtype, cfg = await commit_impl(
            ctx.session_id,
            widget_type,
            config,
            widget_id=slot_id,
            req_seq=ctx.req_seq,
            user_message=ctx.user_message,
            already_hydrated=already_hydrated,
        )
        committed = bool(evt)
        return rid, evt, wtype, cfg, True
    finally:
        if not committed:
            ctx.release_widget_slot(slot_id)
