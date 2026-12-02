"""Thin deterministic intercepts for unambiguous local UI controls ONLY.

Everything else — ALL informational questions, lists, stocks, news, research,
YouTube videos, and music asks — goes straight to the in-repo `AgentHarness`.
This prevents regex hijacking (such as turning "top movies of 2026" or
"list of jackie chan movies" into a YouTube search).
"""
from __future__ import annotations

import json
import logging
import re
import uuid
from typing import Any, Optional

from bs4 import BeautifulSoup
from fastapi.responses import StreamingResponse

logger = logging.getLogger("html_notes.harness.ui_controls")


async def try_handle_ui_control(req: Any, req_seq: int) -> Optional[StreamingResponse]:
    """Return a StreamingResponse if `req.message` is an unambiguous local UI control, else None."""
    import app.main as main
    from app import database
    from app.canvas_manager import commit_canvas, get_session_canvas, record_turn, _run_turn
    from app.services.portal import get_portal_apps, resolve_portal_app

    text_clean = (req.message or "").strip().lower()
    if not text_clean:
        return None

    wants_removal = bool(main.REMOVAL_INTENT_RE.search(text_clean))
    has_list_item_remove = bool(main.LIST_ITEM_REMOVE_RE.search(text_clean))

    # 1. Remove item from an existing on-canvas checklist in place
    if has_list_item_remove:
        existing_list = main._extract_existing_checklist(req.session_id)
        if existing_list:
            ex_id, ex_title, ex_items = existing_list

            async def _stream_list_remove():
                yield "data: " + json.dumps({
                    "type": "debug", "path": "ui-control", "action": "checklist_item_remove",
                    "widget_id": ex_id, "query": req.message,
                }) + "\n\n"
                yield f'data: {json.dumps({"type": "status", "message": f"updating {ex_title}…"})}\n\n'
                cfg = await main.build_list_remove_config(req.message, ex_title, ex_items)
                from app.harness.hydration import commit_widget_to_canvas

                rid, evt, wtype, final_cfg = await commit_widget_to_canvas(
                    req.session_id, "checklist", cfg, widget_id=ex_id, req_seq=req_seq, user_message=req.message
                )
                reply = f"Updated your \"{final_cfg.get('title') or ex_title}\" checklist."
                if evt:
                    yield evt
                    database.save_chat_message(
                        message_id=f"msg_{uuid.uuid4().hex[:8]}",
                        session_id=req.session_id,
                        role="assistant",
                        content=f"{reply}\n\n<!--CANVAS_HTML_START-->\n{get_session_canvas(req.session_id)}\n<!--CANVAS_HTML_END-->",
                    )
                    record_turn(req.session_id, req.message, "ui-control:checklist", [(rid, wtype, ex_title, "")], assistant_reply=reply)
                yield f'data: {json.dumps({"type": "chunk", "content": reply, "widget_id": rid})}\n\n'
                yield 'data: {"type": "done"}\n\n'

            return StreamingResponse(
                _run_turn(req.session_id, req.current_canvas or "", _stream_list_remove, req.canvas_version),
                media_type="text/event-stream",
            )

    # 2. Clear all widgets on canvas ("close everything", "clear canvas")
    if main.CLEAR_ALL_RE.search(text_clean) and not has_list_item_remove:
        async def _stream_clear():
            yield "data: " + json.dumps({
                "type": "debug", "path": "ui-control", "action": "clear_all",
                "widget_type": "clear_all", "id_prefix": "clear", "query": req.message
            }) + "\n\n"
            yield f'data: {json.dumps({"type": "status", "message": "clearing canvas…"})}\n\n'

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
                database.save_chat_message(
                    message_id=f"msg_{uuid.uuid4().hex[:8]}",
                    session_id=req.session_id,
                    role="assistant",
                    content=f"{reply}\n\n<!--CANVAS_HTML_START-->\n{get_session_canvas(req.session_id)}\n<!--CANVAS_HTML_END-->",
                )
                yield evt
            yield f'data: {json.dumps({"type": "chunk", "content": reply})}\n\n'
            yield 'data: {"type": "done"}\n\n'

        return StreamingResponse(
            _run_turn(req.session_id, req.current_canvas or "", _stream_clear, req.canvas_version),
            media_type="text/event-stream",
        )

    # 3. Deterministic single-widget removal ("close the clock", "remove weather", "dismiss it")
    if wants_removal and not has_list_item_remove:
        target_text = re.sub(
            r"\b(remove|delete|close|hide|clear|dismiss|drop|kill|stop|"
            r"widget|widgets|card|cards|window|panel|the|it|that|this|my|"
            r"a|an|get rid of|please)\b",
            "",
            text_clean,
            flags=re.I,
        ).strip()
        target_tokens = [t.lower() for t in re.findall(r"\w+", target_text) if len(t) > 1]
        token_res = [re.compile(r"\b" + re.escape(t) + r"\b") for t in target_tokens]

        def _label(w) -> str:
            return str(w.get("data-widget-title") or w.get("data-title") or w.get("id") or "widget").strip()

        async def _stream_remove():
            yield "data: " + json.dumps({
                "type": "debug", "path": "ui-control", "action": "remove_widget",
                "widget_type": "remove", "id_prefix": "remove",
                "targets": target_tokens, "query": req.message,
            }) + "\n\n"
            yield f'data: {json.dumps({"type": "status", "message": "closing widget…"})}\n\n'
            removed: list[str] = []

            def _remove_matching(soup: BeautifulSoup):
                widgets = soup.select(
                    ".canvas-widget, .glass-card, .widget-container, [id^='widget-'], [data-widget-type]"
                )
                if not target_tokens:
                    focus = str(req.focus_widget_id or "").lstrip("#").strip()
                    chosen = soup.find(id=focus) if focus else None
                    if chosen is None and widgets:
                        chosen = widgets[-1]
                    if chosen is not None:
                        removed.append(_label(chosen))
                        chosen.decompose()
                    return bool(removed)
                for w in widgets:
                    hay = " ".join(
                        str(w.get(k) or "") for k in ("id", "data-widget-type", "data-widget-title", "data-title")
                    ).lower()
                    if any(rx.search(hay) for rx in token_res):
                        removed.append(_label(w))
                        w.decompose()
                return bool(removed)

            evt = await commit_canvas(req.session_id, _remove_matching)
            if removed:
                reply = (
                    "Closed " + ", ".join(removed) + "."
                    if len(removed) <= 3
                    else f"Closed {len(removed)} widgets."
                )
            elif target_tokens:
                reply = f"Nothing matched “{' '.join(target_tokens)}” — the canvas is unchanged."
            else:
                reply = "There is no widget on the canvas to close."
            if evt:
                database.save_chat_message(
                    message_id=f"msg_{uuid.uuid4().hex[:8]}",
                    session_id=req.session_id,
                    role="assistant",
                    content=f"{reply}\n\n<!--CANVAS_HTML_START-->\n{get_session_canvas(req.session_id)}\n<!--CANVAS_HTML_END-->",
                )
                yield evt
            yield f'data: {json.dumps({"type": "chunk", "content": reply})}\n\n'
            yield 'data: {"type": "done"}\n\n'

        return StreamingResponse(
            _run_turn(req.session_id, req.current_canvas or "", _stream_remove, req.canvas_version),
            media_type="text/event-stream",
        )

    # 4. Theme / Appearance settings (strictly guarded against widget color edits & media asks)
    widget_color_noun = bool(re.search(
        r"\b(chart|graph|card|widget|line|bar|pie|series|axis|label|title|border|panel|text)\b",
        text_clean,
    ))
    widget_color_edit = bool(
        ((req.focus_widget_id and req.focus_widget_id != "settings-panel") or widget_color_noun)
        and re.search(r"\b(make|set|change|switch|turn)\b", text_clean)
        and not re.search(
            r"\b(theme|themes|appearance|palette|colou?r ?scheme|skin|mode|settings|dashboard|canvas|everything)\b",
            text_clean,
        )
    )
    if (
        main.THEME_INTENT_RE.search(text_clean)
        and not widget_color_edit
        and not re.search(r"\b(music|radio|song|playlist|video|watch)\b", text_clean)
    ):
        apply = main.pick_theme(req.message)
        cfg = {
            "themes": [{"name": t["name"], "label": t["label"], "swatch": t["swatch"]} for t in main.THEME_CATALOG],
            "active": apply or "hud",
            "apply": apply or "",
        }
        reply = f"Switched to the {apply} theme." if apply else "Opened your appearance settings."

        async def _stream_settings():
            yield "data: " + json.dumps({
                "type": "debug", "path": "ui-control", "action": "settings",
                "widget_type": "settings", "id_prefix": "settings",
                "theme": apply or "", "query": req.message
            }) + "\n\n"
            yield f'data: {json.dumps({"type": "status", "message": "updating appearance…"})}\n\n'
            from app.harness.hydration import commit_widget_to_canvas

            rid, evt, wtype, _ = await commit_widget_to_canvas(
                req.session_id, "settings", cfg, widget_id="settings-panel", req_seq=req_seq, user_message=req.message
            )
            if evt:
                record_turn(req.session_id, req.message, "ui-control:settings", [(rid, wtype, "settings", "")], assistant_reply=reply)
                database.save_chat_message(
                    message_id=f"msg_{uuid.uuid4().hex[:8]}",
                    session_id=req.session_id,
                    role="assistant",
                    content=f"{reply}\n\n<!--CANVAS_HTML_START-->\n{get_session_canvas(req.session_id)}\n<!--CANVAS_HTML_END-->",
                )
                yield evt
            yield f'data: {json.dumps({"type": "chunk", "content": reply, "widget_id": rid})}\n\n'
            yield 'data: {"type": "done"}\n\n'

        return StreamingResponse(
            _run_turn(req.session_id, req.current_canvas or "", _stream_settings, req.canvas_version),
            media_type="text/event-stream",
        )

    # 5. App Hub launcher grid ("show my apps", "open app hub")
    if main.APP_HUB_INTENT_RE.search(text_clean):
        async def _stream_app_hub():
            yield "data: " + json.dumps({
                "type": "debug", "path": "ui-control", "action": "app_hub", "query": req.message
            }) + "\n\n"
            yield f'data: {json.dumps({"type": "status", "message": "fetching your apps from portal…"})}\n\n'
            cfg = await main.build_app_grid_config(req.message)
            from app.harness.hydration import commit_widget_to_canvas

            rid, evt, wtype, _ = await commit_widget_to_canvas(
                req.session_id, "app_grid", cfg, widget_id="app-hub", req_seq=req_seq, user_message=req.message
            )
            reply = "Loaded your App Hub on the canvas."
            if evt:
                record_turn(req.session_id, req.message, "ui-control:app_hub", [(rid, wtype, "App Hub", "")], assistant_reply=reply)
                database.save_chat_message(
                    message_id=f"msg_{uuid.uuid4().hex[:8]}",
                    session_id=req.session_id,
                    role="assistant",
                    content=f"{reply}\n\n<!--CANVAS_HTML_START-->\n{get_session_canvas(req.session_id)}\n<!--CANVAS_HTML_END-->",
                )
                yield evt
            yield f'data: {json.dumps({"type": "chunk", "content": reply, "widget_id": rid})}\n\n'
            yield 'data: {"type": "done"}\n\n'

        return StreamingResponse(
            _run_turn(req.session_id, req.current_canvas or "", _stream_app_hub, req.canvas_version),
            media_type="text/event-stream",
        )

    # 6. Exact portal app launcher ("open trading client", "launch wallgarden")
    open_target = main.extract_open_app_target(text_clean)
    if not open_target:
        bare = main.extract_bare_app_name(text_clean)
        if bare:
            hub = await get_portal_apps()
            bare_app, _ = resolve_portal_app(bare, hub["apps"], strict=True, exact_only=True)
            if bare_app:
                return _build_open_app_response(req, bare_app)
    else:
        open_name, explicit, has_widget_noun = open_target
        hub = await get_portal_apps()
        open_app, open_cands = resolve_portal_app(open_name, hub["apps"], strict=True)
        exact = bool(open_app) and main._norm_key(open_name) in (
            {main._norm_key(open_app["id"]), main._norm_key(open_app["name"])}
            | {main._norm_key(x) for x in (open_app.get("aliases") or [])}
        )
        if open_app and (exact or explicit or not has_widget_noun):
            return _build_open_app_response(req, open_app)
        if open_cands and len(open_cands) > 1 and (explicit or not has_widget_noun):
            lines = "\n".join(
                f"- {c.get('icon') or '🌐'} [{c['name']}]({c['launch_url']})"
                for c in open_cands[:4] if c.get("launch_url")
            )
            text = f"Which app did you want to open?\n\n{lines}"

            async def _stream_cands():
                yield "data: " + json.dumps({
                    "type": "debug", "path": "ui-control", "action": "open_app_candidates", "query": req.message
                }) + "\n\n"
                yield f'data: {json.dumps({"type": "chunk", "content": text})}\n\n'
                database.save_chat_message(
                    message_id=f"msg_{uuid.uuid4().hex[:8]}",
                    session_id=req.session_id,
                    role="assistant",
                    content=text,
                )
                yield 'data: {"type": "done"}\n\n'

            return StreamingResponse(
                _run_turn(req.session_id, req.current_canvas or "", _stream_cands, req.canvas_version),
                media_type="text/event-stream",
            )

    # 7. Standing Watch creation ("tell me when NVDA drops 3%", "top stories every morning at 8")
    if main.WATCH_INTENT_RE.search(text_clean):
        defaults = main.canvas_defaults(req.session_id, req.current_canvas or "")
        wspec = await main.parse_watch(req.message, defaults, focus_widget_id=req.focus_widget_id or "")
        if wspec:
            wrow = main.create_watch(
                req.session_id,
                wspec["kind"],
                wspec["spec"],
                label=wspec["label"],
                interval_s=wspec.get("interval_s"),
            )

            async def _stream_watch():
                yield "data: " + json.dumps({
                    "type": "debug", "path": "ui-control", "action": "watch",
                    "widget_type": "watch", "id_prefix": "watch", "query": req.message
                }) + "\n\n"
                if wrow is None:
                    msg = "You already have the maximum number of watches — cancel one from the Watches card first."
                    yield f'data: {json.dumps({"type": "chunk", "content": msg})}\n\n'
                    yield 'data: {"type": "done"}\n\n'
                    return
                from app.harness.hydration import commit_widget_to_canvas

                cfg = main.build_watch_list_config(req.session_id)
                rid, evt, wtype, _ = await commit_widget_to_canvas(
                    req.session_id, "watch", cfg, widget_id="watch-list", req_seq=req_seq, user_message=req.message
                )
                reply = f"Created a watch: {wrow['label']}."
                if evt:
                    record_turn(req.session_id, req.message, "ui-control:watch", [(rid, wtype, "Watches", "")], assistant_reply=reply)
                    database.save_chat_message(
                        message_id=f"msg_{uuid.uuid4().hex[:8]}",
                        session_id=req.session_id,
                        role="assistant",
                        content=f"{reply}\n\n<!--CANVAS_HTML_START-->\n{get_session_canvas(req.session_id)}\n<!--CANVAS_HTML_END-->",
                    )
                    yield evt
                yield f'data: {json.dumps({"type": "chunk", "content": reply, "widget_id": rid})}\n\n'
                yield 'data: {"type": "done"}\n\n'

            return StreamingResponse(
                _run_turn(req.session_id, req.current_canvas or "", _stream_watch, req.canvas_version),
                media_type="text/event-stream",
            )

    return None


def _build_open_app_response(req: Any, app_info: dict) -> StreamingResponse:
    from app import database
    from app.canvas_manager import _run_turn

    app_name = app_info.get("name") or app_info.get("id") or "App"
    app_url = app_info.get("launch_url") or ""

    async def _stream():
        yield "data: " + json.dumps({
            "type": "debug", "path": "ui-control", "action": "open_app",
            "app_id": app_info.get("id", ""), "query": req.message,
        }) + "\n\n"
        if app_url:
            yield f'data: {json.dumps({"type": "status", "message": f"opening {app_name}…"})}\n\n'
            yield f'data: {json.dumps({"type": "open_url", "url": app_url, "name": app_name})}\n\n'
            reply = f"Opening {app_name} in a new tab."
        else:
            device = app_info.get("device") or "the NAS"
            reply = f"Container **{app_name}** is on {device}, but has no exposed public web port to open."
        yield f'data: {json.dumps({"type": "chunk", "content": reply})}\n\n'
        database.save_chat_message(
            message_id=f"msg_{uuid.uuid4().hex[:8]}",
            session_id=req.session_id,
            role="assistant",
            content=reply,
        )
        yield 'data: {"type": "done"}\n\n'

    return StreamingResponse(
        _run_turn(req.session_id, req.current_canvas or "", _stream, req.canvas_version),
        media_type="text/event-stream",
    )
