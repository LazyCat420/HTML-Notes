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
        from app.crypto import resolve_crypto
        from app.services.finance import _crypto_snapshot

        coin_id = str(cfg.get("coin_id") or "").strip().lower()
        if not coin_id or len(coin_id) <= 5:
            resolved = await resolve_crypto(raw_ref)
            if resolved and resolved.get("coin_id"):
                coin_id = str(resolved["coin_id"])
        data = await _crypto_snapshot(coin_id or raw_ref.lower(), str(cfg.get("range") or "30d"))
        if data and not data.get("is_error"):
            return {**data, **cfg, "coin_id": data.get("coin_id", coin_id)}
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
        hits = await wallgarden_hub.filter_videos(hits or [])
        if hits:
            top_id = hits[0].get("video_id") or hits[0].get("id") or ""
            cfg["video_id"] = top_id
            cfg.setdefault("title", hits[0].get("title") or cfg["query"])
            cfg["candidates"] = [h.get("video_id") or h.get("id") for h in hits[1:5] if h.get("video_id") or h.get("id")]
    except Exception as e:
        logger.warning("youtube_player hydration failed: %s", e)
    return cfg


_RECIPE_WORD_RE = re.compile(r"\b(?:recipe|recipes)\b", re.I)
_INGREDIENT_WORD_RE = re.compile(r"\bingredients?\b", re.I)
_FALSE_RECIPE_RE = re.compile(
    r"\brecipe for (?:disaster|failure|success|trouble)\b", re.I)
_COOK_VERB_RE = re.compile(
    r"\b(?:cook|cooking|bake|baking|make|making|prepare|preparing|roast|grill|fry|boil|simmer)\b",
    re.I)
# Unambiguous cooking terms only. Consumable words like cookies, pie, bread,
# eggs or salmon also appear in privacy, finance, health and news queries.
_FOOD_WORD_RE = re.compile(
    r"\b(?:chicken|beef|pork|lamb|shrimp|tofu|soup|stew|chili|curry|pasta|"
    r"noodles?|rice|salad|sauce|marinade|dough|batter|beans?|lentils?|"
    r"potatoes?|tomatoes?|vegetables?|dinner|lunch|breakfast|meal|dish)\b", re.I)
_DISH_QUERY_RE = re.compile(
    r"\b(?:chicken|beef|pork|lamb|shrimp|tofu|soup|stew|chili|curry|pasta|"
    r"noodles?|rice|salad|sauce|marinade|beans?|lentils?|potatoes?|tomatoes?|"
    r"vegetables?)\b.*\b(?:with|and|style)\b", re.I)
_DISH_PAIR_RE = re.compile(
    r"\b(?:chicken|beef|pork|lamb|shrimp|tofu|beans?|lentils?|potatoes?|"
    r"tomatoes?|vegetables?)\s+(?:soup|stew|chili|curry|pasta|salad|rice|sauce)\b",
    re.I)
_NON_COOKING_INTENT_RE = re.compile(
    r"\b(?:news|headlines?|prices?|pricing|inflation|business|stocks?|markets?|"
    r"finance|financial|economy|economic|histor(?:y|ical|ic)|recalls?|recalled|"
    r"charts?|graphs?|plots?|diagrams?|privacy|browsers?|tracking|sunscreen|"
    r"skincare|cosmetics?)\b", re.I)
_NUTRITION_INTENT_RE = re.compile(
    r"\b(?:calories?|nutrition(?:al)?|macros?|low[- ]calorie|low[- ]carb)\b",
    re.I)
_CULINARY_STOCK_RE = re.compile(
    r"\b(?:chicken|beef|pork|lamb|turkey|ham|fish|seafood|vegetable|veggie|"
    r"bone|mushroom)\s+stock\b", re.I)
_COOKABLE_FOOD_RE = re.compile(
    r"\b(?:chicken|beef|pork|lamb|fish|salmon|shrimp|tofu|eggs?|bread|cake|"
    r"cookies?|cheese|butter|soup|stew|chili|curry|pasta|noodles?|rice|salad|"
    r"sauce|marinade|dough|batter|beans?|lentils?|potatoes?|tomatoes?|"
    r"vegetables?)\b", re.I)
_STEP_VERB_RE = re.compile(
    r"(?i)^\s*(?:brown|simmer|fry|saut[eé]|add|mix|stir|combine|bake|cook|"
    r"boil|heat|whisk|beat|blend|chop|dice|mince|slice|peel|season|drain|"
    r"rinse|preheat|roast|grill|serve|garnish|cover|cool|melt|fold|knead|"
    r"pour|place|transfer|bring|reduce|toss)\b")
_INGREDIENT_HEADING_RE = re.compile(
    r"(?i)^\s*(?:>\s*)?(?:#{1,6}\s*)?[*_]*(?:\d+[.)]\s*)?ingredients?[*_]*\s*:?\s*(.*)$")
_STEP_HEADING_RE = re.compile(
    r"(?i)^\s*(?:>\s*)?(?:#{1,6}\s*)?[*_]*(?:steps?|method|instructions?|"
    r"directions?|preparation)[*_]*\s*:?\s*(.*)$")
_OTHER_SECTION_RE = re.compile(
    r"(?i)^\s*(?:>\s*)?(?:#{1,6}\s*)?[*_]*(?:notes?|tips?|nutrition|serves?|"
    r"servings?|yield|source|sources|links?|video|more|equipment)\b")
_MARKDOWN_HEADING_RE = re.compile(r"^\s*(#{1,6})\s+")
_NUMBERED_STEP_LINE_RE = re.compile(r"^\s*\d+[.)]\s+(.*)$")
_BULLET_LINE_RE = re.compile(r"^\s*[-*•]\s+(.*)$")
_PLACEHOLDER_RE = re.compile(
    r"(?i)\b(?:see|follow|refer(?:\s+to)?|check|click|visit|view|open|read)\b"
    r".*\b(?:source|sources|link|links|recipe|site|website|page|url|article|"
    r"video|below|above)\b|https?://|www\.")


def _text_has_non_cooking_intent(text: str) -> bool:
    cleaned = _CULINARY_STOCK_RE.sub("", text or "")
    return bool(_NON_COOKING_INTENT_RE.search(cleaned))


_HOW_TO_COOK_RE = re.compile(
    r"\b(?:how\s+(?:do\s+i|to|can\s+i)|ways?\s+to)\s+"
    r"(?:make|making|cook|cooking|bake|baking|prepare|preparing|boil|simmer|"
    r"roast|grill|fry)\b", re.I)
_DIRECT_NUTRITION_QUESTION_RE = re.compile(
    r"\bhow\s+(?:many|much)\s+(?:calories|carbs?|protein|fat)\b|"
    r"\bcalorie\s+count\b|\bcalories\s+in\b", re.I)
_CALORIE_CONSTRAINT_RE = re.compile(
    r"\b(?:under|below|less\s+than|at\s+most|max(?:imum)?|up\s+to|"
    r"no\s+more\s+than)\s+\d+\s*(?:kcal|calories?|cal|carbs?)\b",
    re.I)


def _text_is_explicit_cooking_request(text: str) -> bool:
    text = (text or "").strip()
    if not text or _FALSE_RECIPE_RE.search(text):
        return False
    if _DIRECT_NUTRITION_QUESTION_RE.search(text) or _text_has_non_cooking_intent(text):
        return False
    if _RECIPE_WORD_RE.search(text):
        return True
    if _HOW_TO_COOK_RE.search(text) and _COOKABLE_FOOD_RE.search(text):
        return True
    if (_NUTRITION_INTENT_RE.search(text)
            and not _CALORIE_CONSTRAINT_RE.search(text)):
        return False
    return bool(_COOK_VERB_RE.search(text) and _COOKABLE_FOOD_RE.search(text))


def _text_has_cooking_intent(text: str) -> bool:
    text = (text or "").strip()
    if (not text or _DIRECT_NUTRITION_QUESTION_RE.search(text)
            or _text_has_non_cooking_intent(text)):
        return False
    if _text_is_explicit_cooking_request(text):
        return True
    if (_NUTRITION_INTENT_RE.search(text)
            and not _CALORIE_CONSTRAINT_RE.search(text)):
        return False
    if _DISH_QUERY_RE.search(text) or _DISH_PAIR_RE.search(text):
        return True
    return bool(_INGREDIENT_WORD_RE.search(text)
                and (_FOOD_WORD_RE.search(text) or _COOK_VERB_RE.search(text)))


def _is_recipe_request(query_hint: str, cfg: Dict[str, Any]) -> bool:
    from app.utils import _data_card_prose, _items_of

    query = str(query_hint or "").strip()
    title = str(cfg.get("title") or "").strip()
    if _FALSE_RECIPE_RE.search(query) or _DIRECT_NUTRITION_QUESTION_RE.search(query):
        return False
    if _text_has_non_cooking_intent(query):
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


def _recipe_inline_entries(match: re.Match, state: str) -> list:
    inline = (match.group(1) or "").strip()
    if not inline:
        return []
    if state == "ingredients":
        return [part.strip() for part in re.split(r"[,;]", inline) if part.strip()]
    return [inline]


def _is_headingless_step_line(numbered: re.Match, ingredients: list,
                              numbered_ingredients: bool,
                              has_step_heading: bool) -> bool:
    return bool(not numbered_ingredients and ingredients and not has_step_heading
                and _STEP_VERB_RE.match(numbered.group(1).strip()))


def _recipe_sections(text: str) -> tuple[list, list]:
    lines = text.splitlines()
    has_step_heading = any(_STEP_HEADING_RE.match(line) for line in lines)
    ingredients: list = []
    steps: list = []
    state = ""
    level = 0
    numbered_ingredients = False
    for raw in lines:
        ing = _INGREDIENT_HEADING_RE.match(raw)
        stp = _STEP_HEADING_RE.match(raw)
        md = _MARKDOWN_HEADING_RE.match(raw)
        md_level = len(md.group(1)) if md else 0
        if ing or stp:
            same = (state == "ingredients" and ing) or (state == "steps" and stp)
            if state and same:
                continue
            match = ing or stp
            state = "ingredients" if ing else "steps"
            level = md_level
            entries = _recipe_inline_entries(match, state)
            target = ingredients if state == "ingredients" else steps
            target.extend(entries)
            continue
        if not state:
            continue
        if _OTHER_SECTION_RE.match(raw):
            state = ""
            continue
        if md:
            if state and level and md_level > level:
                continue
            state = ""
            continue
        if not raw.strip():
            continue
        if state == "ingredients":
            numbered = _NUMBERED_STEP_LINE_RE.match(raw)
            if numbered and _is_headingless_step_line(
                    numbered, ingredients, numbered_ingredients, has_step_heading):
                state = "steps"
                steps.append(raw.strip())
            else:
                numbered_ingredients = numbered_ingredients or bool(numbered)
                ingredients.append(raw.strip())
        else:
            steps.append(raw.strip())
    return ingredients, steps


def _clean_recipe_entry(line: str) -> str:
    return re.sub(r"^\s*[-*•]\s+|\s*\d+[.)]\s+", "", line or "").strip("*_ ").strip()


def _substantive_ingredients(body: list) -> list:
    return [entry for line in body
            if (entry := _clean_recipe_entry(line))
            and len(entry) >= 3 and re.search(r"[A-Za-z]", entry)
            and not _PLACEHOLDER_RE.search(entry)]


def _substantive_steps(body: list) -> list:
    numbered = [m.group(1).strip() for line in body
                if (m := _NUMBERED_STEP_LINE_RE.match(line))]
    bullets = [m.group(1).strip() for line in body
               if (m := _BULLET_LINE_RE.match(line))]
    valid = lambda entries: [
        entry for entry in entries
        if len(entry) >= 8 and len(re.findall(r"[A-Za-z]{2,}", entry)) >= 2
        and not _PLACEHOLDER_RE.search(entry)
    ]
    strong_numbered = valid(numbered)
    if len(strong_numbered) >= 2:
        return strong_numbered
    return valid(bullets)


def _recipe_answer_is_substantive(answer: str) -> bool:
    text = (answer or "").strip()
    if not text:
        return False
    ingredients, steps = _recipe_sections(text)
    return (len(_substantive_ingredients(ingredients)) >= 2
            and len(_substantive_steps(steps)) >= 2)


async def _synthesize_recipe_card(cfg: Dict[str, Any], query_hint: str,
                                  main: Any) -> Optional[Dict[str, Any]]:
    q = (query_hint or cfg.get("title") or "").strip()
    builder = getattr(main, "build_answer_config", None)
    if not q or not callable(builder):
        return None
    try:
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
    for key in ("title", "subtitle", "icon", "image"):
        if built.get(key) and not merged.get(key):
            merged[key] = built[key]
    logger.info("[QUALITY] synthesized a substantive recipe answer for %r", q)
    return merged


async def _hydrate_data_card(cfg: Dict[str, Any], query_hint: str, main: Any) -> Dict[str, Any]:
    from app.utils import _data_card_prose

    cfg = _sanitize_data_card_items(cfg)
    hint = query_hint or cfg.get("title", "")
    if _is_recipe_request(hint, cfg):
        answer = _data_card_prose(cfg)
        if not _recipe_answer_is_substantive(answer):
            synthesized = await _synthesize_recipe_card(cfg, hint, main)
            if synthesized is None:
                raise ValueError(
                    "Incomplete recipe data_card rejected: a recipe request must commit a "
                    "substantive `answer` containing ingredients and numbered steps. "
                    "`items`/`sources` are supporting links only — write "
                    "the full recipe into `answer` and retry."
                )
            return synthesized
        # Normalize prose carried in summary/overview so the quality floor and
        # bare-link backstop treat it as the committed recipe answer.
        cfg["answer"] = answer
    try:
        if main._data_card_quality_gap(cfg):
            return await main._ensure_data_card_quality(cfg, query_hint=hint)
    except Exception as e:
        logger.debug("data_card quality floor check skipped: %s", e)
    return cfg


async def hydrate_widget_config(
    widget_type: str,
    config: Dict[str, Any],
    *,
    query_hint: str = "",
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
    elif wtype == "checklist":
        cfg = _hydrate_checklist(cfg)
    elif wtype == "mini_music_player":
        cfg.setdefault("autoplay", True)
    elif wtype == "data_card":
        cfg = await _hydrate_data_card(cfg, query_hint, main)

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
) -> Tuple[str, Optional[str], str, Dict[str, Any]]:
    """Hydrate, render, commit to live session canvas, and return `(resolved_id, sse_event, wtype, cfg)`."""
    import app.main as main
    from app.canvas_manager import commit_canvas, remember_widget_recipe, remember_widget_subject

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
