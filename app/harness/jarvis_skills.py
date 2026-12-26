"""Deterministic high-confidence JARVIS skills that skip the LLM tool loop.
Only unambiguous asks reach here: general news cards, explicit new recipe
requests, explicit music playback, and clear crypto/stock chart or price asks.
Every builder result is validated before it is committed; a miss or a
recoverable hydration/commit failure falls back to the agent harness inside
the already-open SSE stream.
"""
from __future__ import annotations
import asyncio
import logging
import re
from typing import Any, Dict, Optional, Tuple
from fastapi.responses import StreamingResponse
from app.harness.hooks import HarnessTurnContext
from app.harness.hydration import (
    _recipe_answer_is_substantive,
    commit_widget_to_canvas,
)
from app.harness.tools.music_tools import MusicPlayArgs, _music_play
from app.harness.ui_controls import _persist_ui_reply, _wrap_stream
from app.jarvis_intent import (
    chart_asset_kind,
    is_compound_request,
    is_news_prompt,
    is_recipe_prompt,
    parse_music_intent,
)
from app.presentation.speech import first_sentences
from app.presentation.sse.formatter import SSEFormatter
logger = logging.getLogger("html_notes.harness.jarvis_skills")
_sse = SSEFormatter.format_event
_NEWS_HAPPENED_RE = re.compile(
    r"\bwhat\s+(?:happened|is going on|is happening)\s+in\s+the\s+news\b", re.I)
_HAPPENED_FILLER = frozenset({"happened", "happening", "going", "on", "what", "in", "news"})
_RANGE_NUMBERS = {
    "a": 1, "an": 1, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5,
    "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10, "eleven": 11,
    "twelve": 12,
}
_QUANTIFIED_WINDOW_RE = re.compile(
    r"\b(a|an|one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|\d+)"
    r"\s*[- ]?\s*(hours?|days?|weeks?|months?|quarters?|years?|decades?)\b", re.I)
_COMPACT_WINDOW_RE = re.compile(r"\b(\d+)\s*(mo|[hdwmy])\b", re.I)
_DAY_PHRASE_RE = re.compile(r"\b(?:today|24\s*h)\b", re.I)
from app.intent_lexicon import CRYPTO_RANGE_ALIASES as _CRYPTO_RANGE_ALIASES
_CURRENCY_SYMBOLS = {
    "USD": "$", "EUR": "€", "GBP": "£", "JPY": "¥", "CNY": "¥", "CAD": "C$",
    "AUD": "A$", "NZD": "NZ$", "CHF": "CHF ", "INR": "₹", "KRW": "₩", "BRL": "R$",
    "MXN": "MX$", "SEK": "kr ", "NOK": "kr ", "DKK": "kr ", "ZAR": "R",
    "HKD": "HK$", "SGD": "S$", "TWD": "NT$",
}
def _run_turn(session_id, current_canvas, generator_factory, client_version=None):
    """Lazy proxy: importing this module must not trigger `app.main`'s route cycle."""
    from app.canvas_manager import _run_turn as run_turn
    return run_turn(session_id, current_canvas, generator_factory, client_version)
def _spoken_summary(widget_type, config, question=""):
    from app.canvas_manager import _spoken_summary as summarize
    return summarize(widget_type, config, question)
def record_turn(session_id, message, route, widgets, assistant_reply=""):
    from app.canvas_manager import record_turn as append_turn
    return append_turn(session_id, message, route, widgets, assistant_reply=assistant_reply)
def _parse_music(text: str) -> Optional[Dict[str, Any]]:
    parsed = parse_music_intent(text)
    if parsed is None:
        return None
    import app.main as main
    query = parsed["query"]
    kind = main.resolve_music_kind(query) if parsed["mode"] in ("auto", "radio", "local") else ""
    return {"mode": parsed["mode"], "query": query, "kind": kind}
_is_music_ask = lambda text: _parse_music(text) is not None
def _range_from_quantity(amount: str, unit: str) -> Optional[str]:
    qty = int(amount) if amount.isdigit() else _RANGE_NUMBERS.get(amount.lower())
    unit = unit.lower().rstrip("s")
    if qty is None:
        return None
    if unit == "hour":
        return "1d" if qty == 24 else None
    if unit == "day":
        return {1: "1d", 7: "7d", 30: "30d", 90: "90d"}.get(qty)
    if unit == "week":
        return "5d" if qty == 1 else None
    if unit == "month":
        return {1: "1mo", 3: "3mo", 6: "6mo", 12: "1y"}.get(qty)
    if unit == "quarter":
        return "3mo" if qty == 1 else None
    if unit == "year":
        return "1y" if qty == 1 else None
    return None
def _range_from_compact(amount: str, unit: str) -> Optional[str]:
    names = {"h": "hour", "d": "day", "w": "week", "m": "month", "mo": "month", "y": "year"}
    return _range_from_quantity(amount, names.get(unit.lower(), ""))
def _requested_range(text: str) -> Optional[str]:
    """Return range tag, "" for none, or None for an unrecognized window."""
    low = (text or "").lower()
    if re.search(r"\bhalf\s+(?:a\s+)?year\b", low):
        return "6mo"
    for pattern, convert in (
            (_QUANTIFIED_WINDOW_RE, _range_from_quantity),
            (_COMPACT_WINDOW_RE, _range_from_compact)):
        matches = list(pattern.finditer(low))
        if matches:
            found = set()
            for match in matches:
                value = convert(match.group(1), match.group(2))
                if value is None:
                    return None
                found.add(value)
            return found.pop() if len(found) == 1 else None
    if _DAY_PHRASE_RE.search(low):
        return "1d"
    if re.search(r"\bweek\b", low):
        return "5d"
    if re.search(r"\bquarter\b", low):
        return "3mo"
    if re.search(r"\b(?:year|ytd|year[- ]to[- ]date)\b", low):
        return "1y"
    if re.search(r"\bmonth\b", low):
        return "1mo"
    if re.search(r"\b(?:all[- ]time|max(?:imum)?|since\s+inception|decades?)\b", low):
        return None
    if re.search(r"\b(?:hours|days|weeks|months|quarters|years)\b", low):
        return None
    return ""
def _chart_range(text: str, spec_type: str) -> Optional[str]:
    """Normalize a requested range; None defers unsupported/explicit windows."""
    import app.main as main
    requested = _requested_range(text)
    if requested is None:
        return None
    if spec_type == "crypto":
        if requested:
            requested = _CRYPTO_RANGE_ALIASES.get(requested, requested)
            return requested if requested in getattr(main, "_CRYPTO_RANGES", {}) else None
        return ""
    if requested:
        return requested if requested in main.STOCK_RANGES else None
    return ""
_is_chart_ask = lambda text: _chart_skill(text) is not None
def _chart_skill(text: str) -> Optional[Dict[str, Any]]:
    spec_type = chart_asset_kind(text)
    if spec_type not in ("stock", "crypto"):
        return None
    requested = _chart_range(text, spec_type)
    if requested is None:
        return None
    out = {"skill": "chart", "query": text, "spec_type": spec_type,
           "widget_type": "crypto_card" if spec_type == "crypto" else "stock_card"}
    if requested:
        out["range"] = requested
    return out
def _news_skill(text: str, main: Any) -> Optional[Dict[str, Any]]:
    ask = main.classify_news_ask(text)
    if (ask is None and is_news_prompt(text)
            and not main.NEWS_ASK_RE.search(text.lower())
            and main._is_general_news_ask(text)):
        ask = main.NewsAsk(finance=False, general=True, depth="card", kind="news",
                           subject_hint="", category=main._news_category(text) or "")
    if not (ask is not None and ask.kind == "news" and ask.depth == "card"
            and not ask.finance):
        return None
    happened = (
        bool(_NEWS_HAPPENED_RE.search(text))
        or str(ask.subject_hint or "").strip().lower() in {"happened", "happening", "going"}
    )
    if happened:
        residual = [w for w in str(ask.subject_hint or "").lower().split()
                    if w not in _HAPPENED_FILLER]
        if not residual:
            if not ask.category:
                ask.category = main._news_category(text) or ""
            ask.general = True
        # An explicit subject stays a subject ask (general=False); it defers
        # to the harness instead of being rewritten into a front page.
    if ask.general or ask.category:
        return {"skill": "news", "widget_type": "data_card", "query": "", "ask": ask}
    return None
def classify(message: str) -> Optional[Dict[str, Any]]:
    """Return a skill dict only for conservative, high-confidence asks."""
    text = (message or "").strip()
    if not text or is_compound_request(text):
        return None
    import app.main as main
    news = _news_skill(text, main)
    if news is not None:
        return news
    if is_recipe_prompt(text):
        return {"skill": "recipe", "widget_type": "data_card", "query": text}
    music = _parse_music(text)
    if music is not None:
        return {"skill": "music", "widget_type": "mini_music_player",
                "query": music["query"], "mode": music["mode"], "kind": music["kind"]}
    return _chart_skill(text)
def _chart_has_data(cfg: Dict[str, Any]) -> bool:
    chart = cfg.get("chart")
    if isinstance(chart, dict):
        data = chart.get("data")
        if isinstance(data, dict) and (data.get("datasets") or data.get("labels")):
            return True
        if chart.get("datasets") or chart.get("series") or chart.get("values"):
            return True
    values = cfg.get("values")
    if isinstance(values, (list, tuple)) and len(values) > 0:
        return True
    return any(isinstance(cfg.get(k), (list, tuple, dict)) and len(cfg[k]) > 0
               for k in ("series", "datasets", "points"))
def _valid_cfg(cfg: Any, skill: Any = None, widget_type: str = "") -> bool:
    if not isinstance(cfg, dict) or not cfg or cfg.get("is_error"):
        return False
    from app.utils import _data_card_prose, _items_of
    name = skill.get("skill") if isinstance(skill, dict) else (skill or "")
    if name == "recipe":
        return _recipe_answer_is_substantive(_data_card_prose(cfg))
    if name == "news":
        items = _items_of(cfg)
        if not any(it.get("title") or it.get("description") for it in items):
            return False
        return bool(_data_card_prose(cfg))
    if name == "chart":
        return _chart_has_data(cfg)
    return not (isinstance(cfg.get("items"), list) and not cfg["items"])
async def _prepare_canvas_skill(
    skill: Dict[str, Any], req: Any
) -> Optional[Tuple[str, Dict[str, Any]]]:
    """Run and validate the deterministic builder before any canvas mutation."""
    import app.main as main
    name = skill["skill"]
    if name == "news":
        ask = skill["ask"]
        cfg = await main.build_news_card(
            req.message, general=bool(ask.general or ask.category),
            category=ask.category or "", finance=False)
        return ("data_card", cfg) if _valid_cfg(cfg, skill) else None
    if name == "recipe":
        cfg = await main.build_answer_config(req.message, read_top=2)
        return ("data_card", cfg) if _valid_cfg(cfg, skill) else None
    if name == "chart":
        spec: Dict[str, Any] = {"type": skill["spec_type"], "query": req.message}
        if skill.get("range"):
            spec["range"] = skill["range"]
        built = await main.build_router_widget(spec, req.session_id, req.message)
        if not (isinstance(built, tuple) and len(built) >= 3):
            return None
        cfg = built[2]
        if skill.get("range") and str(cfg.get("range") or "") != skill["range"]:
            logger.info("jarvis-skill chart builder ignored range %s, falling back",
                        skill["range"])
            return None
        if not _valid_cfg(cfg, skill):
            return None
        return str(built[0]), cfg
    return None
_first_sentences = first_sentences
def _sentence(text: str) -> str:
    text = (text or "").strip()
    return text + "." if text and text[-1] not in ".!?" else text
def _chart_title(cfg: Dict[str, Any]) -> str:
    return str(cfg.get("title") or cfg.get("name") or cfg.get("symbol") or "").strip()
def _currency_symbol(code: Any) -> str:
    raw = str(code or "USD").strip()
    if raw == "GBp":
        return "p"
    code_text = raw.upper()
    return _CURRENCY_SYMBOLS.get(code_text, f"{code_text} ")
def _format_price(value: float, code: Any) -> str:
    raw = str(code or "USD").strip()
    if raw == "GBp":
        return f"{value:,.2f}p"
    return f"{_currency_symbol(raw)}{value:,.2f}"
def _chart_reply(cfg: Dict[str, Any]) -> str:
    title = _chart_title(cfg)
    price = cfg.get("price_str")
    if not price:
        raw_price = cfg.get("price")
        if isinstance(raw_price, (int, float)):
            price = _format_price(raw_price, cfg.get("currency"))
    if title and price:
        return f"{title}: {price}."
    return _sentence(title)
def _music_reply(result: Dict[str, Any]) -> str:
    label = str(result.get("label") or "").strip()
    first = result.get("first_track") if isinstance(result.get("first_track"), dict) else {}
    title = str(first.get("title") or "").strip()
    artist = str(first.get("artist") or "").strip()
    by = f" by {artist}" if artist else ""
    if label and title:
        return f"Playing {label}, starting with {title}{by}."
    if label:
        return f"Playing {label}."
    if title:
        return f"Playing {title}{by}."
    return "Playing music."
def _canvas_reply(
    skill: Dict[str, Any], widget_type: str, cfg: Dict[str, Any], question: str
) -> str:
    name = skill["skill"]
    if name in ("news", "recipe"):
        from app.utils import _data_card_prose
        answer = _first_sentences(_data_card_prose(cfg), count=2)
        if answer:
            return answer
    if name == "chart":
        spoken = _chart_reply(cfg)
        if spoken:
            return spoken
    spoken = _spoken_summary(widget_type, cfg, question)
    if spoken:
        return spoken
    return _sentence(_chart_title(cfg) or name.title())
def _done_frame() -> str:
    return SSEFormatter.done_frame()
def _error_frame(message: str) -> str:
    return SSEFormatter.error_frame(message, code="JARVIS_SKILL_FAILED")
def _chunk_frame(content: str, widget_id: str = "") -> str:
    if widget_id:
        return _sse({"type": "chunk", "content": content, "widget_id": widget_id})
    return SSEFormatter.chunk_frame(content)
async def _fallback_to_harness(req: Any, req_seq: int):
    """Run the shared harness turn inside the already-open SSE stream."""
    from app.routes.message import stream_harness_turn
    async for line in stream_harness_turn(req, req_seq):
        yield line
async def _stream_music(skill: Dict[str, Any], req: Any, req_seq: int):
    import app.main as main
    ctx = HarnessTurnContext(
        session_id=req.session_id,
        user_message=req.message,
        current_canvas=getattr(req, "current_canvas", "") or "",
        req_seq=req_seq,
    )
    args = MusicPlayArgs(
        query=skill.get("query") or "",
        mode=skill.get("mode") or "auto",
        kind=skill.get("kind") or "",
    )
    try:
        result = await _music_play(args, ctx)
    except Exception as exc:
        logger.exception("jarvis-skill music failed: %s", exc)
        if ctx.canvas_mutated or ctx.committed_widgets:
            yield _error_frame("Music playback failed.")
            yield _done_frame()
            return
        async for line in _fallback_to_harness(req, req_seq):
            yield line
        return
    for line in ctx.drain_sse():
        yield line
    if not isinstance(result, dict) or result.get("is_error"):
        msg = (result or {}).get("error") if isinstance(result, dict) else ""
        if ctx.canvas_mutated or ctx.committed_widgets:
            yield _error_frame(str(msg or "Music playback failed."))
            yield _done_frame()
            return
        async for line in _fallback_to_harness(req, req_seq):
            yield line
        return
    reply = _music_reply(result)
    widgets = []
    for widget in ctx.committed_widgets:
        cfg = getattr(widget, "config", None) or {}
        widgets.append((widget.widget_id, widget.widget_type, widget.title,
                        main._widget_detail(cfg)))
    widget_id = str(result.get("widget_id") or (widgets[0][0] if widgets else ""))
    if not widgets and widget_id:
        label = str(result.get("label") or "Music")
        widgets = [(widget_id, "mini_music_player", label,
                    main._widget_detail({"answer": label}))]
    try:
        _persist_ui_reply(req.session_id, reply)
        record_turn(req.session_id, req.message, "jarvis-skill:music", widgets,
                    assistant_reply=reply)
    except Exception as exc:
        logger.warning("jarvis-skill music persistence skipped: %s", exc)
    yield _chunk_frame(reply, widget_id)
    yield _done_frame()
async def _stream_canvas_skill(
    skill: Dict[str, Any], req: Any, req_seq: int, widget_type: str, cfg: Dict[str, Any],
):
    import app.main as main
    try:
        rid, evt, wtype, final_cfg = await commit_widget_to_canvas(
            req.session_id, widget_type, cfg, req_seq=req_seq, user_message=req.message)
    except Exception as exc:
        logger.exception("jarvis-skill %s commit failed, falling back: %s",
                         skill["skill"], exc)
        async for line in _fallback_to_harness(req, req_seq):
            yield line
        return
    if not evt:
        logger.info("jarvis-skill %s produced no canvas mutation, falling back",
                    skill["skill"])
        async for line in _fallback_to_harness(req, req_seq):
            yield line
        return
    yield evt
    reply = _canvas_reply(skill, wtype, final_cfg, req.message)
    title = str(final_cfg.get("title") or _chart_title(final_cfg) or skill["skill"])
    try:
        _persist_ui_reply(req.session_id, reply)
        record_turn(
            req.session_id, req.message, f"jarvis-skill:{skill['skill']}",
            [(rid, wtype, title, main._widget_detail(final_cfg))],
            assistant_reply=reply,
        )
    except Exception as exc:
        logger.warning("jarvis-skill %s persistence skipped: %s", skill["skill"], exc)
    yield _chunk_frame(reply, rid)
    yield _done_frame()
async def try_handle_jarvis_skill(req: Any, req_seq: int) -> Optional[StreamingResponse]:
    """Return a fast deterministic StreamingResponse, or None for agent fallback."""
    skill = classify(getattr(req, "message", ""))
    if skill is None:
        return None
    import app.main as main
    try:
        main.capture_user_facts(req.message)
    except Exception as exc:
        logger.debug("capture_user_facts skipped for jarvis-skill: %s", exc)
    async def _stream():
        yield _sse({"type": "debug", "path": "jarvis-skill", "skill": skill["skill"],
                    "widget_type": skill["widget_type"], "query": req.message})
        yield SSEFormatter.status_frame(f"preparing {skill['skill']}…", phase="routing")
        if skill["skill"] == "music":
            async for line in _stream_music(skill, req, req_seq):
                yield line
            return
        # Start the builder INSIDE the _run_turn semaphore, after the initial
        # frames, and cancel it if the client closes the stream mid-flight.
        task: asyncio.Task = asyncio.create_task(_prepare_canvas_skill(skill, req))
        try:
            prepared = await task
        except Exception as exc:
            logger.info("jarvis-skill %s builder failed, falling back: %s",
                        skill["skill"], exc)
            prepared = None
        finally:
            if not task.done():
                task.cancel()
                try:
                    await task
                except (asyncio.CancelledError, Exception):
                    pass
        if prepared is None:
            async for line in _fallback_to_harness(req, req_seq):
                yield line
            return
        skill["widget_type"] = prepared[0]
        async for line in _stream_canvas_skill(
            skill, req, req_seq, prepared[0], prepared[1]
        ):
            yield line
    return _wrap_stream(req, _stream)
