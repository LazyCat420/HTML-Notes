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
    _text_is_explicit_cooking_request,
    commit_widget_to_canvas,
)
from app.harness.tools.music_tools import MusicPlayArgs, _music_play
from app.harness.ui_controls import _persist_ui_reply, _wrap_stream
from app.presentation.speech import first_sentences
from app.presentation.sse.formatter import SSEFormatter
from app.services.hub.music_hub import VALID_SMART_MIXES
logger = logging.getLogger("html_notes.harness.jarvis_skills")
_sse = SSEFormatter.format_event
_MUSIC_VERB_RE = re.compile(r"^\s*(?:please\s+)?(?:play|put\s+on|listen\s+to|start)\b", re.I)
_MUSIC_EXCLUDE_RE = re.compile(
    r"\b(?:videos?|youtube(?!\s+likes)|watch|movies?|trailers?|clips?)\b", re.I)
_MUSIC_FAVORITES_RE = re.compile(
    r"\b(?:my\s+)?(?:favorites|favourites|favorite\s+songs?|favourite\s+songs?|"
    r"liked\s+songs?|my\s+likes)\b", re.I)
_MUSIC_RADIO_RE = re.compile(r"\b(?:radio|station)\b", re.I)
_MUSIC_PLAYLIST_RE = re.compile(r"\bplaylists?\b", re.I)
_MUSIC_LOCAL_RE = re.compile(
    r"\b(?:local(?:ly)?|from\s+my\s+library|in\s+my\s+library|my\s+library)\b", re.I)
_MUSIC_SMART_MIX_RE = re.compile(r"\b(?:smart\s*mix|smartmix)\b", re.I)
_MUSIC_FILLER_RE = re.compile(
    r"\b(?:some|any|my|the|a|an|please|now|all|from|of|on|songs?|tracks?|music|"
    r"radio|stations?)\b", re.I)
_CHART_WORD_RE = re.compile(r"\b(?:chart|charts|graph|graphs|plot|plots)\b", re.I)
_PRICE_WORD_RE = re.compile(r"\b(?:price|prices)\b", re.I)
_STOCK_WORD_RE = re.compile(
    r"\b(?:stock|stocks|share|shares|share\s+price|ticker|equity|equities|"
    r"nasdaq|nyse|dow|s&p|wall\s+street)\b", re.I)
_CHART_EDIT_RE = re.compile(
    r"\b(?:edit|restyle|recolor|recolour|resize|redesign|styl(?:e|ing)|colou?rs?|"
    r"fonts?|themes?|legends?|axis|axes|labels?|titles?|tooltips?|gridlines?|"
    r"smooth(?:ing)?|save|export|download|delete|remove|hide|rename|sort|zoom)\b"
    r"|\b(?:update|change|fix|modify)\b[^.?!]{0,25}\b(?:chart|graph|plot|it|this|"
    r"that|colou?r|style|title|axis|legend|label|range)\b"
    r"|\badd\b[^.?!]{0,25}\b(?:legend|label|title|axis|colou?r|line|series|data|"
    r"chart|graph|plot)\b", re.I)
_CHART_COMPOUND_RE = re.compile(
    r"\b(?:also|plus|as\s+well\s+as)\b|\b(?:and|then)\b[^.?!]{0,30}\b"
    r"(?:play|news|weather|notes?|lists?|videos?|songs?|music|recipes?|remind\w*|"
    r"email|scores?|calendar|search|maps?)\b", re.I)
_NONFIN_CHART_RE = re.compile(
    r"\b(?:expenses?|budget|spending|sales|revenue|profits?|population|temperatures?|"
    r"weather|climate|emissions?|gdp|cpu|ram|memory|disk|bandwidth|latency|battery|"
    r"calories|weight|fitness|workouts?|sleep|study|students?|grades?|scores?|views?|"
    r"followers?|subscribers?|traffic|website|seo|growth|timeline|plan|schedule|"
    r"process|workflow|hierarchy|family|tree|network|mind\s*map|org(?:anization)?|"
    r"function|equation|math|sine|cosine|sin|cos|tan|salary|rent|debt|savings|"
    r"income|pollution|rainfall|market\s+share|exchange\s+rate|currenc(?:y|ies)|forex)\b", re.I)
_AMBIGUOUS_CRYPTO_SYMBOLS = frozenset({
    "sol", "ada", "link", "uni", "dai", "dot", "atom", "near", "apt", "op",
    "ton", "cro", "sui", "sei", "wif", "mog", "arb", "turbo", "brett", "degen",
    "toshi",
})
_NEWS_HAPPENED_RE = re.compile(
    r"\bwhat\s+(?:happened|is going on|is happening)\s+in\s+the\s+news\b", re.I)
_HAPPENED_FILLER = frozenset({"happened", "happening", "going", "on", "what", "in", "news"})
_RECIPE_FOLLOWUP_RE = re.compile(
    r"\b(?:this|that|these|those|it|same|previous|earlier|above|again)\b"
    r"|\b(?:make|turn|change|adjust|modify|edit|update|fix|remove|add|reduce|cut|"
    r"swap|replace|substitute|double|halve|use)\b[^.?!]{0,30}\b(?:the|my|that|this)\s+"
    r"(?:recipe|dish|meal)\b"
    r"|\buse\s+(?:less|more|half)\b", re.I)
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
def _music_subject(text: str) -> str:
    import app.main as main
    return main.extract_music_genre(_MUSIC_FILLER_RE.sub(" ", text or ""))
def _smart_mix_match(text: str) -> Optional[str]:
    low = text.lower()
    for key in VALID_SMART_MIXES:
        phrase = r"[\s_-]*".join(re.escape(part) for part in key.split("-"))
        m = re.search(r"\b" + phrase + r"\b", low)
        if not m:
            continue
        residual = low[:m.start()] + " " + low[m.end():]
        residual = re.sub(
            r"\b(?:smart\s*mix|smartmix|mix|music|songs?|play|some|my|the|a|an|"
            r"please|on|put|listen|to|start)\b", " ", residual)
        if not re.sub(r"[^a-z0-9]+", " ", residual).strip():
            return key
    return None
def _playlist_name(rest: str) -> str:
    s = re.sub(r"\s+", " ", rest or "").strip(" .!?,;:")
    s = re.sub(r"\s+(?:please|now)$", "", s, flags=re.I).strip()
    m = re.match(r"^(?:(?:my|the|a|an)\s+)?playlists?\s+(?:named\s+|called\s+)?(.+)$", s, re.I)
    if not m:
        m = re.search(r"(.+?)\s+playlists?$", s, re.I)
    if not m:
        return ""
    name = re.sub(r"^(?:my|the|a|an)\s+", "", m.group(1).strip(), flags=re.I).strip()
    return "" if not name or name.lower() in {"my", "the", "a", "an", "music", "songs", "favorites"} else name
def _parse_music(text: str) -> Optional[Dict[str, Any]]:
    if not _MUSIC_VERB_RE.search(text) or _MUSIC_EXCLUDE_RE.search(text):
        return None
    rest = text[_MUSIC_VERB_RE.match(text).end():].strip(" .!?,;:")
    if not rest:
        return None
    modes = []
    if _MUSIC_FAVORITES_RE.search(rest): modes.append("favorites")
    if _MUSIC_RADIO_RE.search(rest): modes.append("radio")
    if _MUSIC_PLAYLIST_RE.search(rest): modes.append("playlist")
    if _MUSIC_LOCAL_RE.search(rest): modes.append("local")
    smart_mix = _smart_mix_match(rest)
    if smart_mix or _MUSIC_SMART_MIX_RE.search(rest): modes.append("smart_mix")
    if len(set(modes)) > 1:
        return None
    import app.main as main
    if "favorites" in modes:
        residual = _MUSIC_FILLER_RE.sub(" ", _MUSIC_FAVORITES_RE.sub(" ", rest))
        residual = re.sub(r"[^a-z0-9]+", " ", residual).strip()
        return {"mode": "favorites", "query": "", "kind": ""} if not residual else None
    if "playlist" in modes:
        name = _playlist_name(rest)
        return {"mode": "playlist", "query": name, "kind": ""} if name else None
    if "radio" in modes:
        query = _music_subject(_MUSIC_RADIO_RE.sub(" ", rest))
        return ({"mode": "radio", "query": query, "kind": main.resolve_music_kind(query)}
                if query else None)
    if "local" in modes:
        query = _music_subject(_MUSIC_LOCAL_RE.sub(" ", rest))
        return ({"mode": "local", "query": query, "kind": main.resolve_music_kind(query)}
                if query else None)
    if "smart_mix" in modes:
        return {"mode": "smart_mix", "query": smart_mix, "kind": ""} if smart_mix else None
    query = main.extract_music_genre(rest)
    if not query:
        return None
    return {"mode": "auto", "query": query, "kind": main.resolve_music_kind(query)}
_is_music_ask = lambda text: _parse_music(text) is not None
def _crypto_match(text: str) -> bool:
    import app.main as main
    from app.crypto import MAJORS
    if main.CASHTAG_RE.search(text) or main.EVM_ADDR_RE_MAIN.search(text):
        return True
    strong = ambiguous_hit = ambiguous_upper = False
    for m in main.CRYPTO_WORD_RE.finditer(text):
        token = m.group(0).lower()
        if token in _AMBIGUOUS_CRYPTO_SYMBOLS:
            ambiguous_hit = True
            if m.group(0).isupper():
                ambiguous_upper = True
        else:
            strong = True
    low = text.lower()
    for key in MAJORS:
        if key in _AMBIGUOUS_CRYPTO_SYMBOLS:
            if re.search(r"\b" + re.escape(key) + r"\b", low):
                ambiguous_hit = True
                if re.search(r"\b" + re.escape(key.upper()) + r"\b", text):
                    ambiguous_upper = True
        elif re.search(r"\b" + re.escape(key) + r"\b", low):
            strong = True
    return strong or (ambiguous_hit and ambiguous_upper)
_is_chart_ask = lambda text: _chart_skill(text) is not None
def _chart_skill(text: str) -> Optional[Dict[str, Any]]:
    import app.main as main
    if not (_CHART_WORD_RE.search(text) or _PRICE_WORD_RE.search(text)):
        return None
    if (_CHART_EDIT_RE.search(text) or _CHART_COMPOUND_RE.search(text)
            or _NONFIN_CHART_RE.search(text)):
        return None
    if _STOCK_WORD_RE.search(text):
        spec_type = "stock"
    elif _crypto_match(text):
        spec_type = "crypto"
    elif main._has_ticker_token(text):
        spec_type = "stock"
    else:
        return None
    from app.services.finance import _range_from_message
    requested = _range_from_message(text, default="")
    if requested:
        supported = (requested in main.STOCK_RANGES if spec_type == "stock"
                     else requested in getattr(main, "_CRYPTO_RANGES", {}))
        if not supported:
            return None
    out = {"skill": "chart", "query": text, "spec_type": spec_type,
           "widget_type": "crypto_card" if spec_type == "crypto" else "stock_card"}
    if requested:
        out["range"] = requested
    return out
def classify(message: str) -> Optional[Dict[str, Any]]:
    """Return a skill dict only for conservative, high-confidence asks."""
    text = (message or "").strip()
    if not text:
        return None
    import app.main as main
    ask = main.classify_news_ask(text)
    if ask is not None and ask.kind == "news" and ask.depth == "card" and not ask.finance:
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
    if (_text_is_explicit_cooking_request(text)
            and not _RECIPE_FOLLOWUP_RE.search(text)):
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
    name = skill.get("skill") if isinstance(skill, dict) else (skill or "")
    if name == "recipe":
        prose = str(cfg.get("answer") or cfg.get("content") or cfg.get("summary")
                    or cfg.get("overview") or "")
        return _recipe_answer_is_substantive(prose)
    if name == "news":
        items = cfg.get("items")
        if not isinstance(items, list) or not any(
                isinstance(it, dict) and (it.get("title") or it.get("description"))
                for it in items):
            return False
        prose = (cfg.get("answer") or cfg.get("overview") or cfg.get("summary")
                 or cfg.get("content"))
        return isinstance(prose, str) and bool(prose.strip())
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
    code_text = str(code or "USD").upper()
    return _CURRENCY_SYMBOLS.get(code_text, f"{code_text} ")
def _chart_reply(cfg: Dict[str, Any]) -> str:
    title = _chart_title(cfg)
    price = cfg.get("price_str")
    if not price:
        raw_price = cfg.get("price")
        if isinstance(raw_price, (int, float)):
            price = f"{_currency_symbol(cfg.get('currency'))}{raw_price:,.2f}"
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
        answer = _first_sentences(cfg.get("answer") or cfg.get("content"), count=2)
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
