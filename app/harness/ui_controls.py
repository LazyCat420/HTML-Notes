"""Thin deterministic intercepts for unambiguous local UI controls ONLY.

Request routing runs local UI controls first, then JARVIS deterministic skills
(news, recipes, music, finance charts), and finally the in-repo `AgentHarness`
for the remaining open-ended asks (research, lists, informational questions,
and anything a skill cannot handle). Keeping UI controls narrow prevents regex
hijacking (such as turning "top movies of 2026" or "list of jackie chan
movies" into a YouTube search).
"""
from __future__ import annotations

import json
import logging
import re
import uuid
from typing import Any, List, Optional

from bs4 import BeautifulSoup
from fastapi.responses import StreamingResponse

logger = logging.getLogger("html_notes.harness.ui_controls")

_REMOVE_STOPWORDS_RE = re.compile(
    r"\b(remove|delete|close|hide|clear|dismiss|drop|kill|stop|"
    r"widget|widgets|card|cards|window|panel|the|it|that|this|my|"
    r"a|an|get rid of|please)\b",
    re.I,
)
_WIDGET_COLOR_NOUN_RE = re.compile(
    r"\b(chart|graph|card|widget|line|bar|pie|series|axis|label|title|border|panel|text)\b"
)
_COLOR_EDIT_VERB_RE = re.compile(r"\b(make|set|change|switch|turn)\b")
_APP_THEME_NOUN_RE = re.compile(
    r"\b(theme|themes|appearance|palette|colou?r ?scheme|skin|mode|settings|dashboard|canvas|everything)\b"
)
_MEDIA_GUARD_RE = re.compile(r"\b(music|radio|song|playlist|video|watch)\b")


from app.presentation.sse.formatter import SSEFormatter

_sse = SSEFormatter.format_event


def _persist_ui_reply(session_id: str, reply: str, include_canvas: bool = True) -> None:
    from app import database
    from app.canvas_manager import get_session_canvas

    content = reply
    if include_canvas:
        content = f"{reply}\n\n<!--CANVAS_HTML_START-->\n{get_session_canvas(session_id)}\n<!--CANVAS_HTML_END-->"
    database.save_chat_message(
        message_id=f"msg_{uuid.uuid4().hex[:8]}",
        session_id=session_id,
        role="assistant",
        content=content,
    )


def _wrap_stream(req: Any, stream_fn: Any) -> StreamingResponse:
    from app.canvas_manager import _run_turn

    return StreamingResponse(
        _run_turn(req.session_id, req.current_canvas or "", stream_fn, req.canvas_version),
        media_type="text/event-stream",
    )


async def _try_list_item_remove(req: Any, text_clean: str, req_seq: int, main: Any) -> Optional[StreamingResponse]:
    if not main.LIST_ITEM_REMOVE_RE.search(text_clean):
        return None
    existing_list = main._extract_existing_checklist(req.session_id)
    if not existing_list:
        return None
    ex_id, ex_title, ex_items = existing_list

    async def _stream():
        from app.canvas_manager import record_turn
        from app.harness.hydration import commit_widget_to_canvas

        yield _sse({"type": "debug", "path": "ui-control", "action": "checklist_item_remove", "widget_id": ex_id, "query": req.message})
        yield _sse({"type": "status", "message": f"updating {ex_title}…"})
        cfg = await main.build_list_remove_config(req.message, ex_title, ex_items)
        rid, evt, wtype, final_cfg = await commit_widget_to_canvas(
            req.session_id, "checklist", cfg, widget_id=ex_id, req_seq=req_seq, user_message=req.message
        )
        reply = f"Updated your \"{final_cfg.get('title') or ex_title}\" checklist."
        if evt:
            yield evt
            _persist_ui_reply(req.session_id, reply)
            record_turn(req.session_id, req.message, "ui-control:checklist", [(rid, wtype, ex_title, "")], assistant_reply=reply)
        yield _sse({"type": "chunk", "content": reply, "widget_id": rid})
        yield 'data: {"type": "done"}\n\n'

    return _wrap_stream(req, _stream)


async def _try_clear_all(req: Any, text_clean: str, req_seq: int, main: Any) -> Optional[StreamingResponse]:
    if not main.CLEAR_ALL_RE.search(text_clean) or main.LIST_ITEM_REMOVE_RE.search(text_clean):
        return None

    async def _stream():
        from app.canvas_manager import commit_canvas, record_turn

        yield _sse({"type": "debug", "path": "ui-control", "action": "clear_all", "widget_type": "clear_all", "id_prefix": "clear", "query": req.message})
        yield _sse({"type": "status", "message": "clearing canvas…"})

        def _clear(soup: BeautifulSoup):
            grid = soup.select_one("#dashboard-grid")
            if grid is not None:
                grid.clear()
            else:
                for c in soup.select(".glass-card, .widget-container"):
                    c.decompose()

        evt = await commit_canvas(req.session_id, _clear)
        reply = "Cleared all widgets from your canvas."
        if evt:
            main._session_turn_ledger.pop(req.session_id, None)
            record_turn(req.session_id, req.message, "ui-control:clear", [], assistant_reply=reply)
            _persist_ui_reply(req.session_id, reply)
            yield evt
        yield _sse({"type": "chunk", "content": reply})
        yield 'data: {"type": "done"}\n\n'

    return _wrap_stream(req, _stream)


def _widget_label(w: Any) -> str:
    return str(w.get("data-widget-title") or w.get("data-title") or w.get("id") or "widget").strip()


def _remove_widgets_from_soup(
    soup: BeautifulSoup,
    target_tokens: List[str],
    focus_widget_id: str,
    removed: List[str],
) -> bool:
    widgets = soup.select(".canvas-widget, .glass-card, .widget-container, [id^='widget-'], [data-widget-type]")
    if not target_tokens:
        focus = focus_widget_id.lstrip("#").strip()
        chosen = (soup.find(id=focus) if focus else None) or (widgets[-1] if widgets else None)
        if chosen is not None:
            removed.append(_widget_label(chosen))
            chosen.decompose()
        return bool(removed)

    token_res = [re.compile(r"\b" + re.escape(t) + r"\b") for t in target_tokens]
    for w in widgets:
        hay = " ".join(str(w.get(k) or "") for k in ("id", "data-widget-type", "data-widget-title", "data-title")).lower()
        if any(rx.search(hay) for rx in token_res):
            removed.append(_widget_label(w))
            w.decompose()
    return bool(removed)


def _format_remove_reply(removed: List[str], target_tokens: List[str]) -> str:
    if removed:
        return "Closed " + ", ".join(removed) + "." if len(removed) <= 3 else f"Closed {len(removed)} widgets."
    if target_tokens:
        return f"Nothing matched “{' '.join(target_tokens)}” — the canvas is unchanged."
    return "There is no widget on the canvas to close."


async def _try_remove_widget(req: Any, text_clean: str, req_seq: int, main: Any) -> Optional[StreamingResponse]:
    if not main.REMOVAL_INTENT_RE.search(text_clean) or main.LIST_ITEM_REMOVE_RE.search(text_clean):
        return None
    target_text = _REMOVE_STOPWORDS_RE.sub("", text_clean).strip()
    target_tokens = [t.lower() for t in re.findall(r"\w+", target_text) if len(t) > 1]

    async def _stream():
        from app.canvas_manager import commit_canvas

        yield _sse({
            "type": "debug", "path": "ui-control", "action": "remove_widget",
            "widget_type": "remove", "id_prefix": "remove", "targets": target_tokens, "query": req.message,
        })
        yield _sse({"type": "status", "message": "closing widget…"})
        removed: List[str] = []
        evt = await commit_canvas(
            req.session_id,
            lambda soup: _remove_widgets_from_soup(soup, target_tokens, str(req.focus_widget_id or ""), removed),
        )
        reply = _format_remove_reply(removed, target_tokens)
        if evt:
            _persist_ui_reply(req.session_id, reply)
            yield evt
        yield _sse({"type": "chunk", "content": reply})
        yield 'data: {"type": "done"}\n\n'

    return _wrap_stream(req, _stream)


def _is_widget_color_edit(req: Any, text_clean: str) -> bool:
    has_focus = bool(req.focus_widget_id and req.focus_widget_id != "settings-panel")
    has_target = has_focus or bool(_WIDGET_COLOR_NOUN_RE.search(text_clean))
    return has_target and bool(_COLOR_EDIT_VERB_RE.search(text_clean)) and not bool(_APP_THEME_NOUN_RE.search(text_clean))


async def _try_settings(req: Any, text_clean: str, req_seq: int, main: Any) -> Optional[StreamingResponse]:
    if not main.THEME_INTENT_RE.search(text_clean) or _is_widget_color_edit(req, text_clean) or _MEDIA_GUARD_RE.search(text_clean):
        return None
    apply = main.pick_theme(req.message)
    cfg = {
        "themes": [{"name": t["name"], "label": t["label"], "swatch": t["swatch"]} for t in main.THEME_CATALOG],
        "active": apply or "hud",
        "apply": apply or "",
    }
    reply = f"Switched to the {apply} theme." if apply else "Opened your appearance settings."

    async def _stream():
        from app.canvas_manager import record_turn
        from app.harness.hydration import commit_widget_to_canvas

        yield _sse({
            "type": "debug", "path": "ui-control", "action": "settings",
            "widget_type": "settings", "id_prefix": "settings", "theme": apply or "", "query": req.message,
        })
        yield _sse({"type": "status", "message": "updating appearance…"})
        rid, evt, wtype, _ = await commit_widget_to_canvas(
            req.session_id, "settings", cfg, widget_id="settings-panel", req_seq=req_seq, user_message=req.message
        )
        if evt:
            record_turn(req.session_id, req.message, "ui-control:settings", [(rid, wtype, "settings", "")], assistant_reply=reply)
            _persist_ui_reply(req.session_id, reply)
            yield evt
        yield _sse({"type": "chunk", "content": reply, "widget_id": rid})
        yield 'data: {"type": "done"}\n\n'

    return _wrap_stream(req, _stream)


async def _try_app_hub(req: Any, text_clean: str, req_seq: int, main: Any) -> Optional[StreamingResponse]:
    if not main.APP_HUB_INTENT_RE.search(text_clean):
        return None

    async def _stream():
        from app.canvas_manager import record_turn
        from app.harness.hydration import commit_widget_to_canvas

        yield _sse({"type": "debug", "path": "ui-control", "action": "app_hub", "query": req.message})
        yield _sse({"type": "status", "message": "fetching your apps from portal…"})
        cfg = await main.build_app_grid_config(req.message)
        rid, evt, wtype, _ = await commit_widget_to_canvas(
            req.session_id, "app_grid", cfg, widget_id="app-hub", req_seq=req_seq, user_message=req.message
        )
        reply = "Loaded your App Hub on the canvas."
        if evt:
            record_turn(req.session_id, req.message, "ui-control:app_hub", [(rid, wtype, "App Hub", "")], assistant_reply=reply)
            _persist_ui_reply(req.session_id, reply)
            yield evt
        yield _sse({"type": "chunk", "content": reply, "widget_id": rid})
        yield 'data: {"type": "done"}\n\n'

    return _wrap_stream(req, _stream)


async def _try_open_app(req: Any, text_clean: str, req_seq: int, main: Any) -> Optional[StreamingResponse]:
    from app.services.portal import get_portal_apps, resolve_portal_app

    open_target = main.extract_open_app_target(text_clean)
    if not open_target:
        bare = main.extract_bare_app_name(text_clean)
        if not bare:
            return None
        hub = await get_portal_apps()
        bare_app, _ = resolve_portal_app(bare, hub["apps"], strict=True, exact_only=True)
        return _build_open_app_response(req, bare_app) if bare_app else None

    open_name, explicit, has_widget_noun = open_target
    hub = await get_portal_apps()
    open_app, open_cands = resolve_portal_app(open_name, hub["apps"], strict=True)
    if open_app and (_is_exact_app_match(open_name, open_app, main) or explicit or not has_widget_noun):
        return _build_open_app_response(req, open_app)
    if open_cands and len(open_cands) > 1 and (explicit or not has_widget_noun):
        return _build_open_candidates_response(req, open_cands)
    return None


def _is_exact_app_match(open_name: str, app_info: dict, main: Any) -> bool:
    keys = {main._norm_key(app_info["id"]), main._norm_key(app_info["name"])}
    keys |= {main._norm_key(x) for x in (app_info.get("aliases") or [])}
    return main._norm_key(open_name) in keys


def _build_open_candidates_response(req: Any, open_cands: list) -> StreamingResponse:
    lines = "\n".join(
        f"- {c.get('icon') or '🌐'} [{c['name']}]({c['launch_url']})"
        for c in open_cands[:4]
        if c.get("launch_url")
    )
    text = f"Which app did you want to open?\n\n{lines}"

    async def _stream():
        yield _sse({"type": "debug", "path": "ui-control", "action": "open_app_candidates", "query": req.message})
        yield _sse({"type": "chunk", "content": text})
        _persist_ui_reply(req.session_id, text, include_canvas=False)
        yield 'data: {"type": "done"}\n\n'

    return _wrap_stream(req, _stream)


async def _try_watch(req: Any, text_clean: str, req_seq: int, main: Any) -> Optional[StreamingResponse]:
    if not main.WATCH_INTENT_RE.search(text_clean):
        return None
    defaults = main.canvas_defaults(req.session_id, req.current_canvas or "")
    wspec = await main.parse_watch(req.message, defaults, focus_widget_id=req.focus_widget_id or "")
    if not wspec:
        return None
    wrow = main.create_watch(
        req.session_id, wspec["kind"], wspec["spec"], label=wspec["label"], interval_s=wspec.get("interval_s")
    )

    async def _stream():
        from app.canvas_manager import record_turn
        from app.harness.hydration import commit_widget_to_canvas

        yield _sse({"type": "debug", "path": "ui-control", "action": "watch", "widget_type": "watch", "id_prefix": "watch", "query": req.message})
        if wrow is None:
            msg = "You already have the maximum number of watches — cancel one from the Watches card first."
            yield _sse({"type": "chunk", "content": msg})
            yield 'data: {"type": "done"}\n\n'
            return
        cfg = main.build_watch_list_config(req.session_id)
        rid, evt, wtype, _ = await commit_widget_to_canvas(
            req.session_id, "watch", cfg, widget_id="watch-list", req_seq=req_seq, user_message=req.message
        )
        reply = f"Created a watch: {wrow['label']}."
        if evt:
            record_turn(req.session_id, req.message, "ui-control:watch", [(rid, wtype, "Watches", "")], assistant_reply=reply)
            _persist_ui_reply(req.session_id, reply)
            yield evt
        yield _sse({"type": "chunk", "content": reply, "widget_id": rid})
        yield 'data: {"type": "done"}\n\n'

    return _wrap_stream(req, _stream)


def _build_open_app_response(req: Any, app_info: dict) -> StreamingResponse:
    app_name = app_info.get("name") or app_info.get("id") or "App"
    app_url = app_info.get("launch_url") or ""

    async def _stream():
        yield _sse({"type": "debug", "path": "ui-control", "action": "open_app", "app_id": app_info.get("id", ""), "query": req.message})
        if app_url:
            yield _sse({"type": "status", "message": f"opening {app_name}…"})
            yield _sse({"type": "open_url", "url": app_url, "name": app_name})
            reply = f"Opening {app_name} in a new tab."
        else:
            device = app_info.get("device") or "the NAS"
            reply = f"Container **{app_name}** is on {device}, but has no exposed public web port to open."
        yield _sse({"type": "chunk", "content": reply})
        _persist_ui_reply(req.session_id, reply, include_canvas=False)
        yield 'data: {"type": "done"}\n\n'

    return _wrap_stream(req, _stream)


_CONTROL_HANDLERS = (
    _try_list_item_remove,
    _try_clear_all,
    _try_remove_widget,
    _try_settings,
    _try_app_hub,
    _try_open_app,
    _try_watch,
)


async def try_handle_ui_control(req: Any, req_seq: int) -> Optional[StreamingResponse]:
    """Return a StreamingResponse if `req.message` is an unambiguous local UI control, else None."""
    import app.main as main

    text_clean = (req.message or "").strip().lower()
    if not text_clean:
        return None
    for handler in _CONTROL_HANDLERS:
        resp = await handler(req, text_clean, req_seq, main)
        if resp is not None:
            return resp
    return None
