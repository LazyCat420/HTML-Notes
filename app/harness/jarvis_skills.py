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
from app.fast_prompts import is_valid_publisher_url
from app.harness.hooks import HarnessTurnContext
from app.harness.hydration import commit_widget_to_canvas
from app.harness.live_results import live_request, performance_card, score_summary
from app.harness.tools.music_tools import MusicPlayArgs, _music_play
from app.harness.ui_controls import _persist_ui_reply, _wrap_stream
from app.jarvis_intent import (
    COMPARE_RE,
    NEWS_WORD_RE,
    _equity_symbols,
    chart_asset_kind,
    is_compound_request,
    is_negated_request,
    is_news_prompt,
    is_recipe_prompt,
    parse_music_intent,
)
from app.presentation.speech import first_sentences, trim_spoken_summary
from app.presentation.sse.formatter import SSEFormatter
from app.recipe_extract import build_recipe_card, is_complete_recipe_answer
from app.services.ticker_news import build_ticker_news_card
logger = logging.getLogger("html_notes.harness.jarvis_skills")
_sse = SSEFormatter.format_event
_NEWS_HAPPENED_RE = re.compile(
    r"\bwhat\s+(?:happened|is going on|is happening)\s+in\s+the\s+news\b", re.I)
_HAPPENED_FILLER = frozenset({"happened", "happening", "going", "on", "what", "in", "news"})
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
    if re.fullmatch(r"(?:please )?(?:shuffle (?:my |the )?(?:music|library)|play (?:some )?music from (?:my |the )?local library)[.!?]*", text, re.I):
        return {"mode": "local", "query": "", "kind": ""}
    text = re.sub(r"^(?:can you |could you |i(?:’|')d like to )(?=play |listen to )", "", text, flags=re.I)
    parsed = parse_music_intent(text)
    if parsed is None:
        return None
    import app.main as main
    query = parsed["query"]
    kind = main.resolve_music_kind(query) if parsed["mode"] in ("auto", "radio", "local") else ""
    if query in ("electronic dance", "smooth jazz", "instrumental piano"):
        kind = "genre"
    return {"mode": parsed["mode"], "query": query, "kind": kind}
_is_music_ask = lambda text: _parse_music(text) is not None
def _requested_range(text: str) -> Optional[str]:
    """Return range tag, "" for none, or None for an unsupported/ambiguous window."""
    from app.services.finance import _range_from_message
    return _range_from_message(text, default="")
_EXPLICIT_FIVE_DAY_RE = re.compile(r"\b(?:5|five)\s*[- ]?\s*days?\b|\b5\s*d\b", re.I)


def _chart_range(text: str, spec_type: str) -> Optional[str]:
    """Normalize a requested range; None defers unsupported/explicit windows."""
    import app.main as main
    requested = _requested_range(text)
    if requested is None:
        return None
    if spec_type == "crypto":
        if requested:
            if requested == "5d" and _EXPLICIT_FIVE_DAY_RE.search(text or ""):
                return None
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
def _stock_news_skill(text: str, ask: Any) -> Optional[Dict[str, Any]]:
    if not (ask is not None and ask.kind == "news" and ask.depth == "card"
            and ask.finance and not ask.general):
        return None
    if not NEWS_WORD_RE.search(text) or is_negated_request(text) or COMPARE_RE.search(text):
        return None
    tickers = sorted(s.upper() for s in _equity_symbols(text))
    if len(tickers) != 1:
        return None
    return {"skill": "stock_news", "widget_type": "data_card",
            "ticker": tickers[0], "query": text, "ask": ask}


def _news_skill(text: str, main: Any) -> Optional[Dict[str, Any]]:
    ask = main.classify_news_ask(text)
    if (ask is None and is_news_prompt(text)
            and not main.NEWS_ASK_RE.search(text.lower())
            and main._is_general_news_ask(text)):
        ask = main.NewsAsk(finance=False, general=True, depth="card", kind="news",
                           subject_hint="", category=main._news_category(text) or "")
    stock_skill = _stock_news_skill(text, ask)
    if stock_skill is not None:
        return stock_skill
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
    live = live_request(text)
    if live:
        return live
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
        items = _items_of(cfg)
        distinct_urls = {str(it.get("url") or "").strip() for it in items if is_valid_publisher_url(it.get("url"))}
        return is_complete_recipe_answer(_data_card_prose(cfg)) and len(distinct_urls) >= 2
    if name == "news":
        items = _items_of(cfg)
        if not any(it.get("title") or it.get("description") for it in items):
            return False
        return bool(_data_card_prose(cfg))
    if name == "stock_news":
        items = _items_of(cfg)
        valid_links = [it for it in items if is_valid_publisher_url(it.get("url"))]
        return len(valid_links) >= 3 and len(_data_card_prose(cfg)) >= 120
    if name == "chart":
        return _chart_has_data(cfg)
    return not (isinstance(cfg.get("items"), list) and not cfg["items"])
async def _prepare_live_result(skill, main):
    if skill["skill"] == "scores":
        board = await main.sports_scores(skill["query"])
        return ("scoreboard", board) if board.get("events") and not board.get("is_error") else None
    if skill["skill"] == "returns":
        card = await performance_card(skill["symbols"], skill["range"])
        return ("versus_card", card) if card else None


async def _prepare_canvas_skill(
    skill: Dict[str, Any], req: Any
) -> Optional[Tuple[str, Dict[str, Any]]]:
    """Run and validate the deterministic builder before any canvas mutation."""
    import app.main as main
    name = skill["skill"]
    if name in ("scores", "returns"):
        return await _prepare_live_result(skill, main)
    if name == "news":
        ask = skill["ask"]
        cfg = await main.build_news_card(
            req.message, general=bool(ask.general or ask.category),
            category=ask.category or "", finance=False)
        return ("data_card", cfg) if _valid_cfg(cfg, skill) else None
    if name == "stock_news":
        cfg = await build_ticker_news_card(skill["ticker"], req.message)
        return ("data_card", cfg) if _valid_cfg(cfg, skill) else None
    if name == "recipe":
        cfg = await build_recipe_card(req.message)
        return ("data_card", cfg) if _valid_cfg(cfg, skill) else None
    if name == "chart":
        query = req.message
        if skill["spec_type"] == "stock":
            from app.jarvis_intent import COMPARE_RE, _equity_symbols
            from app.news_builder_helpers import clean_stock_query
            from app.services.finance import _extract_compare_tickers
            tickers = _extract_compare_tickers(req.message)
            cleaned_parts = []
            for seg in main._COMPARE_SPLIT_RE.split(req.message):
                no_greet = re.sub(
                    r"\b(?:hey|hi|hello)\s+jarvis\b|\bjarvis\b|\b(?:thanks?|thank\s+you)\b",
                    " ", seg, flags=re.I)
                cleaned = clean_stock_query(no_greet)
                if cleaned:
                    cleaned_parts.append(cleaned)
            is_compare = bool(COMPARE_RE.search(req.message) or len(cleaned_parts) > 1)
            if is_compare:
                needed = max(2, len(cleaned_parts))
                if len(tickers) < needed:
                    logger.info("jarvis-skill mixed stock comparison deferred")
                    return None
            else:
                if not tickers:
                    tickers = sorted(s.upper() for s in _equity_symbols(req.message))
                if len(tickers) == 1:
                    query = tickers[0]
                    skill["ticker"] = tickers[0]
                elif not tickers:
                    logger.info("jarvis-skill stock chart without an explicit ticker deferred")
                    return None
        spec: Dict[str, Any] = {"type": skill["spec_type"], "query": query}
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
    return text + "." if text and text[-1] not in ".!?…" else text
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
        return f"Queued {label}, starting with {title}{by}."
    if label:
        return f"No tracks queued yet. Checking {label} radio availability."
    if title:
        return f"Queued {title}{by}."
    return "Looking for music. No tracks queued yet."
def _canvas_reply(
    skill: Dict[str, Any], widget_type: str, cfg: Dict[str, Any], question: str
) -> str:
    name = skill["skill"]
    if name == "recipe":
        overview = str(cfg.get("overview") or cfg.get("subtitle") or "").strip()
        if overview:
            spoken = trim_spoken_summary(overview)
            if spoken:
                return _sentence(spoken)
        title = _chart_title(cfg)
        if title:
            phrase = f"Here is {title}" if "recipe" in title.lower() else f"Here is the {title} recipe"
            return _sentence(trim_spoken_summary(phrase) or phrase)
        return "Here is your recipe."
    if name == "scores":
        return score_summary(cfg)
    if name == "returns":
        return cfg["verdict"]
    if name in ("news", "stock_news"):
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
async def _fallback_to_harness(req: Any, req_seq: int, *, recipe_synthesis_attempted: bool = False):
    """Run the shared harness turn inside the already-open SSE stream."""
    from app.routes.message import stream_harness_turn
    async for line in stream_harness_turn(
        req, req_seq, recipe_synthesis_attempted=recipe_synthesis_attempted
    ):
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
    commit_kwargs: Dict[str, Any] = {"req_seq": req_seq, "user_message": req.message}
    if widget_type == "stock_card":
        symbol = str(cfg.get("symbol") or skill.get("ticker") or "").strip()
        if symbol:
            commit_kwargs["widget_id"] = f"stock-{symbol.lower()}"
    try:
        rid, evt, wtype, final_cfg = await commit_widget_to_canvas(
            req.session_id, widget_type, cfg, **commit_kwargs)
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
            if skill["skill"] in ("stock_news", "scores", "returns"):
                label = {"stock_news": "linked headlines", "scores": "scores",
                         "returns": "price history for that period"}[skill["skill"]]
                yield _chunk_frame(f"I couldn't verify {label} right now.")
                yield _done_frame()
                return
            is_recipe = skill["skill"] == "recipe"
            async for line in _fallback_to_harness(
                req, req_seq, recipe_synthesis_attempted=is_recipe
            ):
                yield line
            return
        skill["widget_type"] = prepared[0]
        async for line in _stream_canvas_skill(
            skill, req, req_seq, prepared[0], prepared[1]
        ):
            yield line
    return _wrap_stream(req, _stream)
