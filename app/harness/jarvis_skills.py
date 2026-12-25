"""Deterministic high-confidence JARVIS skills that skip the LLM tool loop.

Only unambiguous asks reach here: general news cards, explicit cooking
requests, music playback, and chart/price requests. Any builder error or
empty result returns None so `send_message` falls back to the agent harness.
"""
from __future__ import annotations

import asyncio
import logging
import re
from typing import Any, Dict, Optional, Tuple

from fastapi.responses import StreamingResponse

from app.harness.hooks import HarnessTurnContext
from app.harness.hydration import _text_is_explicit_cooking_request, commit_widget_to_canvas
from app.harness.tools.music_tools import MusicPlayArgs, _music_play
from app.harness.ui_controls import _persist_ui_reply
from app.presentation.sse.formatter import SSEFormatter

logger = logging.getLogger("html_notes.harness.jarvis_skills")

_sse = SSEFormatter.format_event
_DONE = 'data: {"type": "done"}\n\n'

_MUSIC_VERB_RE = re.compile(r"^\s*(?:please\s+)?(?:play|put\s+on|listen\s+to|start)\b", re.I)
_MUSIC_SUBJECT_RE = re.compile(
    r"\b(?:music|songs?|tracks?|playlists?|albums?|radio|jazz|rock|pop|hip[- ]?hop|"
    r"lofi|lo-fi|classical|blues|funk|soul|reggae|country|metal|electronic|ambient)\b"
    r"|\bmy\s+favorites\b", re.I)
_MUSIC_EXCLUDE_RE = re.compile(r"\b(?:videos?|youtube|watch|movies?|trailers?|clips?)\b", re.I)
_CHART_WORD_RE = re.compile(r"\b(?:chart|graph|plot)\b", re.I)
_PRICE_WORD_RE = re.compile(r"\bprice\b", re.I)
_CRYPTO_RE = re.compile(
    r"\b(?:bitcoin|btc|ethereum|eth|solana|sol|doge|dogecoin|xrp|cardano|"
    r"crypto|coin|token)\b", re.I)
_STOCK_WORD_RE = re.compile(
    r"\b(?:stock|stocks|share|shares|ticker|equity|equities|nasdaq|nyse|dow|s&p|market)\b", re.I)
_NEWS_HAPPENED_RE = re.compile(
    r"\bwhat\s+(?:happened|is going on|is happening)\s+in\s+the\s+news\b", re.I)

_MD_LINK_RE = re.compile(r"\[([^\]]+)\]\([^)]*\)")
_URL_RE = re.compile(r"https?://\S+")
_MD_MARK_RE = re.compile(r"[*_`#>]")
_SENTENCE_SPLIT_RE = re.compile(r"(?<=[.!?])\s+")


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


def _is_music_ask(text: str) -> bool:
    if not _MUSIC_VERB_RE.search(text) or _MUSIC_EXCLUDE_RE.search(text):
        return False
    return bool(_MUSIC_SUBJECT_RE.search(text))


def _is_chart_ask(text: str) -> bool:
    if _CHART_WORD_RE.search(text):
        return True
    if not _PRICE_WORD_RE.search(text):
        return False
    if _CRYPTO_RE.search(text) or _STOCK_WORD_RE.search(text):
        return True
    import app.main as main

    return bool(main._has_ticker_token(text))


def classify(message: str) -> Optional[Dict[str, Any]]:
    """Return a skill dict only for conservative, high-confidence asks."""
    text = (message or "").strip()
    if not text:
        return None
    import app.main as main

    ask = main.classify_news_ask(text)
    happened = (
        ask is not None
        and (str(ask.subject_hint or "").strip().lower() in {"happened", "happening", "going"}
             or bool(_NEWS_HAPPENED_RE.search(text)))
    )
    if happened and ask is not None and not ask.general:
        ask.general = True
        ask.category = ""
    if (ask is not None and ask.kind == "news" and ask.depth == "card"
            and (ask.general or ask.category) and not ask.finance):
        return {"skill": "news", "widget_type": "data_card", "query": "", "ask": ask}

    if _text_is_explicit_cooking_request(text):
        return {"skill": "recipe", "widget_type": "data_card", "query": text}

    if _is_music_ask(text):
        query = main.extract_music_genre(text)
        return {"skill": "music", "widget_type": "mini_music_player", "query": query,
                "kind": main.resolve_music_kind(query)}

    if _is_chart_ask(text):
        crypto = bool(_CRYPTO_RE.search(text))
        return {"skill": "chart", "widget_type": "crypto_card" if crypto else "stock_card",
                "query": text, "spec_type": "crypto" if crypto else "stock"}
    return None


def _valid_cfg(cfg: Any) -> bool:
    return isinstance(cfg, dict) and bool(cfg) and not cfg.get("is_error")


async def _prepare_canvas_skill(
    skill: Dict[str, Any], req: Any
) -> Optional[Tuple[str, Dict[str, Any]]]:
    """Run the deterministic builder before streaming starts so failures fall back."""
    import app.main as main

    name = skill["skill"]
    if name == "news":
        ask = skill["ask"]
        cfg = await main.build_news_card(
            req.message, general=True, category=ask.category or "", finance=False)
        return ("data_card", cfg) if _valid_cfg(cfg) else None
    if name == "recipe":
        cfg = await main.build_answer_config(req.message, read_top=2)
        return ("data_card", cfg) if _valid_cfg(cfg) else None
    if name == "chart":
        spec = {"type": skill["spec_type"], "query": req.message}
        built = await main.build_router_widget(spec, req.session_id, req.message)
        if not (isinstance(built, tuple) and len(built) >= 3 and _valid_cfg(built[2])):
            return None
        return str(built[0]), built[2]
    return None


def _first_sentences(text: Any, count: int = 2, limit: int = 280) -> str:
    out = str(text or "").replace("→", " to ").replace("->", " to ")
    out = _MD_LINK_RE.sub(r"\1", out)
    out = _URL_RE.sub("", out)
    out = _MD_MARK_RE.sub("", out)
    out = re.sub(r"\s+", " ", out).strip()
    if not out:
        return ""
    parts = [p.strip() for p in _SENTENCE_SPLIT_RE.split(out) if p.strip()]
    joined = " ".join(parts[:count]).strip()
    if len(joined) > limit:
        joined = joined[:limit].rsplit(" ", 1)[0].rstrip(".,;:") + "…"
    return joined


def _sentence(text: str) -> str:
    text = (text or "").strip()
    if text and text[-1] not in ".!?":
        return text + "."
    return text


def _chart_title(cfg: Dict[str, Any]) -> str:
    return str(cfg.get("title") or cfg.get("name") or cfg.get("symbol") or "").strip()


def _chart_reply(cfg: Dict[str, Any]) -> str:
    title = _chart_title(cfg)
    price = cfg.get("price_str")
    if not price:
        raw_price = cfg.get("price")
        if isinstance(raw_price, (int, float)):
            price = f"${raw_price:,.2f}"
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


def _error_frame(message: str) -> str:
    return _sse({"type": "error", "code": "JARVIS_SKILL_FAILED", "message": message})


async def _stream_music(skill: Dict[str, Any], req: Any, req_seq: int):
    ctx = HarnessTurnContext(
        session_id=req.session_id,
        user_message=req.message,
        current_canvas=getattr(req, "current_canvas", "") or "",
        req_seq=req_seq,
    )
    args = MusicPlayArgs(
        query=skill.get("query") or "",
        mode="auto",
        kind=skill.get("kind") or "",
    )
    try:
        result = await _music_play(args, ctx)
    except Exception as exc:
        logger.exception("jarvis-skill music failed: %s", exc)
        yield _error_frame("Music playback failed.")
        yield _DONE
        return
    for line in ctx.drain_sse():
        yield line
    if not isinstance(result, dict) or result.get("is_error"):
        msg = (result or {}).get("error") if isinstance(result, dict) else ""
        yield _error_frame(str(msg or "Music playback failed."))
        yield _DONE
        return
    reply = _music_reply(result)
    widgets = [(w.widget_id, w.widget_type, w.title, "") for w in ctx.committed_widgets]
    widget_id = str(result.get("widget_id") or (widgets[0][0] if widgets else ""))
    if not widgets and widget_id:
        widgets = [(widget_id, "mini_music_player", result.get("label") or "Music", "")]
    try:
        _persist_ui_reply(req.session_id, reply)
        record_turn(req.session_id, req.message, "jarvis-skill:music", widgets,
                    assistant_reply=reply)
    except Exception as exc:
        logger.warning("jarvis-skill music persistence skipped: %s", exc)
    yield _sse({"type": "chunk", "content": reply, "widget_id": widget_id})
    yield _DONE


async def _stream_canvas_skill(
    skill: Dict[str, Any],
    req: Any,
    req_seq: int,
    widget_type: str,
    cfg: Dict[str, Any],
):
    try:
        rid, evt, wtype, final_cfg = await commit_widget_to_canvas(
            req.session_id, widget_type, cfg, req_seq=req_seq, user_message=req.message)
    except Exception as exc:
        logger.exception("jarvis-skill %s commit failed: %s", skill["skill"], exc)
        yield _error_frame("Could not place the result on your canvas.")
        yield _DONE
        return
    if not evt:
        yield _error_frame("Could not place the result on your canvas.")
        yield _DONE
        return
    yield evt
    reply = _canvas_reply(skill, wtype, final_cfg, req.message)
    title = str(final_cfg.get("title") or _chart_title(final_cfg) or skill["skill"])
    try:
        _persist_ui_reply(req.session_id, reply)
        record_turn(
            req.session_id,
            req.message,
            f"jarvis-skill:{skill['skill']}",
            [(rid, wtype, title, "")],
            assistant_reply=reply,
        )
    except Exception as exc:
        logger.warning("jarvis-skill %s persistence skipped: %s", skill["skill"], exc)
    yield _sse({"type": "chunk", "content": reply, "widget_id": rid})
    yield _DONE


async def _fallback_to_harness(req: Any, req_seq: int):
    """Run the repo AgentHarness inside the already-open SSE stream."""
    from app import database
    from app.harness import AgentHarness, HarnessTurnContext, get_llm_gateway
    from app.harness.tools import register_all_tools

    registry = register_all_tools()
    harness = AgentHarness(registry=registry, gateway=get_llm_gateway())
    history = database.get_session_messages(req.session_id, limit=20)
    ctx = HarnessTurnContext(
        session_id=req.session_id,
        user_message=req.message,
        current_canvas=req.current_canvas or "",
        focus_widget_id=getattr(req, "focus_widget_id", None),
        canvas_version=req.canvas_version,
        provider=getattr(req, "provider", None),
        model=getattr(req, "model", None),
        req_seq=req_seq,
    )
    async for line in harness.run_turn(ctx, history=history):
        yield line


async def try_handle_jarvis_skill(req: Any, req_seq: int) -> Optional[StreamingResponse]:
    """Return a fast deterministic StreamingResponse, or None for agent fallback."""
    skill = classify(getattr(req, "message", ""))
    if skill is None:
        return None
    prepare_task: Optional[asyncio.Task] = None
    if skill["skill"] != "music":
        # Start the deterministic builder immediately, but stream the debug
        # frame before awaiting it: the browser gets headers/feedback at once,
        # and a builder miss still falls back to the harness in this stream.
        prepare_task = asyncio.create_task(_prepare_canvas_skill(skill, req))

    async def _stream():
        yield _sse({"type": "debug", "path": "jarvis-skill", "skill": skill["skill"],
                    "widget_type": skill["widget_type"], "query": req.message})
        yield _sse({"type": "status", "message": f"preparing {skill['skill']}…",
                    "phase": "routing"})
        if skill["skill"] == "music":
            async for line in _stream_music(skill, req, req_seq):
                yield line
            return
        assert prepare_task is not None
        try:
            prepared = await prepare_task
        except Exception as exc:
            logger.info("jarvis-skill %s builder failed, falling back: %s",
                        skill["skill"], exc)
            prepared = None
        if prepared is None:
            async for line in _fallback_to_harness(req, req_seq):
                yield line
            return
        skill["widget_type"] = prepared[0]
        async for line in _stream_canvas_skill(
            skill, req, req_seq, prepared[0], prepared[1]
        ):
            yield line

    return StreamingResponse(
        _run_turn(
            req.session_id,
            getattr(req, "current_canvas", "") or "",
            _stream,
            getattr(req, "canvas_version", None),
        ),
        media_type="text/event-stream",
    )
