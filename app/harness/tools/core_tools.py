"""Core canvas, notes, apps, watches, and general reference tools for html-notes."""
from __future__ import annotations

import logging
import uuid
from typing import Any, Dict, List, Literal, Optional

from bs4 import BeautifulSoup
from pydantic import BaseModel, Field

from app.harness.hooks import CommittedWidget, HarnessTurnContext
from app.harness.hydration import WIDGET_CATALOG, commit_widget_to_canvas
from app.harness.registry import ToolRegistry, tool_registry
from app.harness.safety import filter_and_rank_news_items

logger = logging.getLogger("html_notes.harness.tools.core")


# ── Pydantic Argument Models ─────────────────────────────────────────────────

class CanvasUpsertWidgetArgs(BaseModel):
    widget_type: str = Field(
        ...,
        description=(
            "Widget type to render: data_card, stock_card, crypto_card, checklist, table, "
            "kpi_row, chart, multi_chart, youtube_player, mini_music_player, weather, map, "
            "scoreboard, image, timeline, versus_card, profile_card, progress, notes, clock, "
            "converter, reminder, app_grid, watch, settings, products."
        ),
    )
    config: Dict[str, Any] = Field(
        default_factory=dict,
        description="Structured widget config dictionary matching the widget type.",
    )
    widget_id: Optional[str] = Field(
        default=None,
        description="Existing widget id to update in place (omit to create a new widget).",
    )


class CanvasRemoveWidgetArgs(BaseModel):
    widget_id: str = Field(..., description="Exact widget id to remove (without leading '#').")


class CanvasModifyDomArgs(BaseModel):
    css_selector: str = Field(..., description="Exact CSS selector targeting an existing canvas node (e.g. '#card-abc123').")
    action: Literal["append", "prepend", "insert_before", "insert_after", "replace", "remove"] = Field(
        ..., description="DOM mutation operation."
    )
    html_snippet: str = Field(default="", description="Safe HTML snippet (no <script> or inline on*= attributes).")


class CanvasReadArgs(BaseModel):
    selector: Optional[str] = Field(default=None, description="Optional CSS selector to inspect a specific node.")


class EmptyArgs(BaseModel):
    pass


class NotesCreateArgs(BaseModel):
    title: str = Field(..., description="Note title.")
    rendered_html: str = Field(..., description="Safe note body HTML (semantic tags only, no <script> or on*=).")
    tags: List[str] = Field(default_factory=list, description="Optional note tags.")
    links: List[str] = Field(default_factory=list, description="Optional linked note IDs.")


class NotesUpdateArgs(BaseModel):
    note_id: str = Field(..., description="Existing note ID owned by this session.")
    title: Optional[str] = Field(default=None)
    rendered_html: Optional[str] = Field(default=None)
    tags: Optional[List[str]] = Field(default=None)
    links: Optional[List[str]] = Field(default=None)


class NotesGetArgs(BaseModel):
    note_id: str = Field(..., description="Note ID to retrieve.")


class NotesSearchArgs(BaseModel):
    query: str = Field(..., description="Search terms to match against note titles, content, and tags.")


class NotesLinkArgs(BaseModel):
    source_note_id: str = Field(..., description="Source note ID.")
    target_note_id: str = Field(..., description="Target note ID.")


class AppsListArgs(BaseModel):
    include_hidden: bool = Field(default=False, description="Include hidden apps from the portal registry.")


class AppsOpenArgs(BaseModel):
    app_id_or_name: str = Field(..., description="App ID, display name, or alias from the Portal catalog.")


class AppsExecuteActionArgs(BaseModel):
    app_id: str = Field(..., description="Container app id (e.g. 'trading-client', 'youtube-wallgarden', 'spark-console', 'smartgarden', 'tools-service').")
    action: str = Field(..., description="Action name registered in app_actions.json.")
    params: Dict[str, Any] = Field(default_factory=dict, description="Action parameters.")


class WatchesCancelArgs(BaseModel):
    watch_id: str = Field(..., description="Watch ID to cancel.")


class WebSearchArgs(BaseModel):
    query: str = Field(..., description="Focused search query.")
    limit: int = Field(default=6, ge=1, le=12, description="Max results to return.")


class ReadWebPageArgs(BaseModel):
    url: str = Field(..., description="Full http(s) URL to fetch and extract readable text from.")
    max_chars: int = Field(default=6000, ge=500, le=12000)


class GetNewsArgs(BaseModel):
    topic: str = Field(default="", description="Topic or subject for general/world/tech/politics news (use market_briefing for stock market news).")
    category: str = Field(default="", description="Optional section: world, business, technology, science, health, sports, entertainment.")
    limit: int = Field(default=8, ge=1, le=15)


class GetWeatherArgs(BaseModel):
    location: str = Field(..., description="City, region, or postal location.")
    units: Literal["fahrenheit", "celsius"] = Field(default="fahrenheit")


class GetSportsScoresArgs(BaseModel):
    league: str = Field(..., description="League name or sport (e.g. nba, nfl, mlb, nhl, ufc, epl, ncaaf).")


class GetImagesArgs(BaseModel):
    query: str = Field(..., description="Subject to search verified images for.")


# ── Tool Registration ────────────────────────────────────────────────────────

def register_core_tools(registry: ToolRegistry = tool_registry) -> None:
    if registry.get("canvas_upsert_widget") is not None:
        return

    @registry.register(
        name="canvas_upsert_widget",
        description=(
            "Place a new widget on the canvas or update an existing widget in place (when widget_id is supplied). "
            "Hydrates configs automatically and commits immediately to the live canvas."
        ),
        args_model=CanvasUpsertWidgetArgs,
        category="canvas",
        side_effect="ui_mutate",
        max_repeats=3,
    )
    async def _canvas_upsert_widget(args: CanvasUpsertWidgetArgs, ctx: HarnessTurnContext) -> Dict[str, Any]:
        rid, evt, wtype, cfg = await commit_widget_to_canvas(
            ctx.session_id,
            args.widget_type,
            args.config,
            widget_id=args.widget_id,
            req_seq=ctx.req_seq,
            user_message=ctx.user_message,
        )
        if not evt:
            return {"is_error": True, "error": f"Failed to commit widget '{wtype}' to canvas."}
        ctx.canvas_mutated = True
        ctx.committed_widgets.append(
            CommittedWidget(
                widget_id=rid,
                widget_type=wtype,
                title=str(cfg.get("title") or cfg.get("symbol") or wtype),
                config=cfg,
            )
        )
        ctx.emit_raw_sse(evt)
        return {
            "success": True,
            "widget_id": rid,
            "widget_type": wtype,
            "title": str(cfg.get("title") or ""),
        }

    @registry.register(
        name="canvas_remove_widget",
        description="Remove one widget from the canvas by its exact widget_id.",
        args_model=CanvasRemoveWidgetArgs,
        category="canvas",
        side_effect="ui_mutate",
    )
    async def _canvas_remove_widget(args: CanvasRemoveWidgetArgs, ctx: HarnessTurnContext) -> Dict[str, Any]:
        from app.canvas_manager import commit_canvas

        wid = args.widget_id.lstrip("#").strip()
        removed = {"ok": False}

        def _rm(soup: BeautifulSoup) -> bool:
            node = soup.find(id=wid)
            if node is None:
                return False
            node.decompose()
            removed["ok"] = True
            return True

        evt = await commit_canvas(ctx.session_id, _rm)
        if not removed["ok"] or not evt:
            return {"is_error": True, "error": f"Widget '#{wid}' was not found on the canvas."}
        ctx.canvas_mutated = True
        ctx.emit_raw_sse(evt)
        return {"success": True, "removed_widget_id": wid}

    @registry.register(
        name="canvas_modify_dom",
        description="Apply a surgical DOM update (append, prepend, insert_before, insert_after, replace, remove) to a canvas node.",
        args_model=CanvasModifyDomArgs,
        category="canvas",
        side_effect="ui_mutate",
    )
    async def _canvas_modify_dom(args: CanvasModifyDomArgs, ctx: HarnessTurnContext) -> Dict[str, Any]:
        from app.canvas_manager import commit_canvas

        outcome: Dict[str, Any] = {"ok": False, "error": "", "candidates": [], "affected": None}

        def _mod(soup: BeautifulSoup) -> bool:
            import app.main as main

            targets = soup.select(args.css_selector)
            if not targets:
                outcome["error"] = f"Selector '{args.css_selector}' not found on canvas."
                return False
            if args.action == "remove":
                widget_hits = [
                    t for t in targets
                    if "widget-container" in (t.get("class") or [])
                    or "glass-card" in (t.get("class") or [])
                    or t.get("data-widget-type")
                ]
                check_set = widget_hits or targets
                if len(check_set) > 1:
                    outcome["candidates"] = [
                        {
                            "id": str(w.get("id") or ""),
                            "type": main._classify_canvas_widget(w),
                            "title": str(w.get("data-widget-title") or w.get("data-title") or ""),
                        }
                        for w in check_set
                    ]
                    outcome["error"] = (
                        f"Selector '{args.css_selector}' matched {len(check_set)} widgets; "
                        "refusing to guess — supply an exact #id selector."
                    )
                    return False
                targets = check_set
            target = targets[0]
            # Invalidate data-sig on containing widget so client reconciler paints the edit
            classes = target.get("class") or []
            root = (
                target
                if ("widget-container" in classes or "glass-card" in classes)
                else (target.find_parent(class_="widget-container") or target.find_parent(class_="glass-card"))
            )
            if root is not None and root.get("data-sig"):
                root["data-sig"] = f"mod-{uuid.uuid4().hex[:12]}"

            if args.action == "remove":
                outcome["affected"] = {
                    "id": str(target.get("id") or ""),
                    "type": main._classify_canvas_widget(target),
                    "title": str(target.get("data-widget-title") or target.get("data-title") or ""),
                }
                target.decompose()
            else:
                frag = BeautifulSoup(args.html_snippet or "", "html.parser")
                if args.action == "append":
                    target.append(frag)
                elif args.action == "prepend":
                    target.insert(0, frag)
                elif args.action == "insert_before":
                    target.insert_before(frag)
                elif args.action == "insert_after":
                    target.insert_after(frag)
                elif args.action == "replace":
                    target.replace_with(frag)
            outcome["ok"] = True
            return True

        evt = await commit_canvas(ctx.session_id, _mod)
        if not outcome["ok"] or not evt:
            err_res: Dict[str, Any] = {
                "is_error": True,
                "error": outcome["error"] or "Canvas DOM modification failed.",
            }
            if outcome["candidates"]:
                err_res["candidates"] = outcome["candidates"]
            return err_res
        ctx.canvas_mutated = True
        ctx.emit_raw_sse(evt)
        res: Dict[str, Any] = {"success": True, "action": args.action, "selector": args.css_selector}
        if outcome["affected"]:
            res["affected"] = outcome["affected"]
        return res

    @registry.register(
        name="canvas_read",
        description="Inspect the widgets currently rendered on the user's canvas.",
        args_model=CanvasReadArgs,
        category="canvas",
        side_effect="read",
    )
    async def _canvas_read(args: CanvasReadArgs, ctx: HarnessTurnContext) -> Dict[str, Any]:
        from app.canvas_manager import get_session_canvas
        from app.domain.canvas.service import canvas_service

        html = get_session_canvas(ctx.session_id) or ctx.current_canvas or ""
        return canvas_service.read_dom(current_canvas_html=html, selector=args.selector)

    @registry.register(
        name="list_widget_types",
        description="List supported canvas widget types and their descriptions.",
        args_model=EmptyArgs,
        category="canvas",
        side_effect="read",
    )
    async def _list_widget_types(args: EmptyArgs, ctx: HarnessTurnContext) -> Dict[str, Any]:
        return {"widgets": list(WIDGET_CATALOG), "count": len(WIDGET_CATALOG)}

    # ── Notes ────────────────────────────────────────────────────────────────

    @registry.register(
        name="notes_create",
        description="Create and persist a structured HTML note in the user's knowledge journal.",
        args_model=NotesCreateArgs,
        category="notes",
        side_effect="write",
    )
    async def _notes_create(args: NotesCreateArgs, ctx: HarnessTurnContext) -> Dict[str, Any]:
        from app.domain.notes.service import notes_service

        return notes_service.create_note(
            title=args.title,
            rendered_html=args.rendered_html,
            tags=args.tags,
            links=args.links,
            session_id=ctx.session_id,
        )

    @registry.register(
        name="notes_update",
        description="Update an existing note owned by this session.",
        args_model=NotesUpdateArgs,
        category="notes",
        side_effect="write",
    )
    async def _notes_update(args: NotesUpdateArgs, ctx: HarnessTurnContext) -> Dict[str, Any]:
        from app.domain.notes.service import notes_service

        fields = {k: v for k, v in args.model_dump(exclude_none=True).items() if k != "note_id"}
        return notes_service.update_note(note_id=args.note_id, session_id=ctx.session_id, **fields)

    @registry.register(
        name="notes_get",
        description="Retrieve a note by its note_id.",
        args_model=NotesGetArgs,
        category="notes",
        side_effect="read",
    )
    async def _notes_get(args: NotesGetArgs, ctx: HarnessTurnContext) -> Dict[str, Any]:
        from app.domain.notes.service import notes_service

        return notes_service.get_note(args.note_id)

    @registry.register(
        name="notes_search",
        description="Search the user's saved notes by keyword.",
        args_model=NotesSearchArgs,
        category="notes",
        side_effect="read",
    )
    async def _notes_search(args: NotesSearchArgs, ctx: HarnessTurnContext) -> Dict[str, Any]:
        from app.domain.notes.service import notes_service

        return notes_service.search_notes(args.query)

    @registry.register(
        name="notes_link",
        description="Link two saved notes in the knowledge graph.",
        args_model=NotesLinkArgs,
        category="notes",
        side_effect="write",
    )
    async def _notes_link(args: NotesLinkArgs, ctx: HarnessTurnContext) -> Dict[str, Any]:
        from app.domain.notes.service import notes_service

        return notes_service.link_notes(args.source_note_id, args.target_note_id, session_id=ctx.session_id)

    # ── Apps & Control Plane ─────────────────────────────────────────────────

    @registry.register(
        name="apps_list",
        description="List the user's registered self-hosted apps/services and available container actions.",
        args_model=AppsListArgs,
        category="apps",
        side_effect="read",
    )
    async def _apps_list(args: AppsListArgs, ctx: HarnessTurnContext) -> Dict[str, Any]:
        from app.services.app_actions import list_app_actions
        from app.services.portal import get_portal_apps

        hub = await get_portal_apps(include_hidden=args.include_hidden)
        apps = [
            {
                "id": a.get("id"),
                "name": a.get("name"),
                "status": a.get("status"),
                "launch_url": a.get("launch_url"),
                "description": a.get("description", ""),
            }
            for a in (hub.get("apps") or [])
        ]
        return {"apps": apps, "actions": list_app_actions()}

    @registry.register(
        name="apps_open",
        description="Open one of the user's registered Portal apps in a new browser tab.",
        args_model=AppsOpenArgs,
        category="apps",
        side_effect="ui_mutate",
    )
    async def _apps_open(args: AppsOpenArgs, ctx: HarnessTurnContext) -> Dict[str, Any]:
        from app.services.portal import get_portal_apps, resolve_portal_app

        hub = await get_portal_apps(include_hidden=True)
        match, cands = resolve_portal_app(args.app_id_or_name, hub.get("apps") or [])
        if not match:
            return {
                "is_error": True,
                "error": f"No registered app matched '{args.app_id_or_name}'.",
                "candidates": [c.get("name") for c in (cands or [])[:5]],
            }
        url = match.get("launch_url") or ""
        if not url:
            return {"is_error": True, "error": f"App '{match.get('name')}' has no exposed web URL."}
        app_id = str(match.get("id") or match.get("name"))
        if app_id not in ctx.emitted_open_apps:
            ctx.emitted_open_apps.add(app_id)
            ctx.emit_sse({"type": "open_url", "url": url, "name": match.get("name") or app_id})
        return {"success": True, "app_id": app_id, "name": match.get("name"), "url": url}

    @registry.register(
        name="apps_execute_action",
        description=(
            "Run a registered container action from app_actions.json (e.g. spark-console.spark, "
            "smartgarden.garden, tools-service.earthquakes, trading-client.start_cycle). "
            "Destructive actions automatically place a confirmation card and wait for user approval."
        ),
        args_model=AppsExecuteActionArgs,
        category="apps",
        side_effect="external_action",
    )
    async def _apps_execute_action(args: AppsExecuteActionArgs, ctx: HarnessTurnContext) -> Dict[str, Any]:
        from app.services.app_actions import (
            build_action_confirm_config,
            execute_app_action,
            get_action_spec,
            park_pending_action,
        )

        spec = get_action_spec(args.app_id, args.action)
        if not spec:
            return {"is_error": True, "error": f"Unknown action '{args.app_id}.{args.action}'."}

        if spec.get("destructive"):
            pending_id = park_pending_action(args.app_id, args.action, args.params)
            cfg = build_action_confirm_config(args.app_id, args.action, args.params, pending_id)
            rid, evt, wtype, final_cfg = await commit_widget_to_canvas(
                ctx.session_id,
                "action_confirm",
                cfg,
                widget_id=f"confirm-{pending_id[:8]}",
                req_seq=ctx.req_seq,
                user_message=ctx.user_message,
            )
            if evt:
                ctx.canvas_mutated = True
                ctx.committed_widgets.append(
                    CommittedWidget(widget_id=rid, widget_type=wtype, title=final_cfg.get("title", "Confirm"), config=final_cfg)
                )
                ctx.emit_raw_sse(evt)
            return {
                "confirmation_required": True,
                "pending_id": pending_id,
                "widget_id": rid,
                "message": f"Action '{args.app_id}.{args.action}' is destructive and parked for user click confirmation.",
            }

        return await execute_app_action(args.app_id, args.action, args.params)

    # ── Watches ──────────────────────────────────────────────────────────────

    @registry.register(
        name="watches_list",
        description="List active background watches for the current session.",
        args_model=EmptyArgs,
        category="watches",
        side_effect="read",
    )
    async def _watches_list(args: EmptyArgs, ctx: HarnessTurnContext) -> Dict[str, Any]:
        from app import database

        rows = database.list_watches(ctx.session_id)
        return {"watches": rows, "count": len(rows)}

    @registry.register(
        name="watches_cancel",
        description="Cancel a standing watch by watch_id.",
        args_model=WatchesCancelArgs,
        category="watches",
        side_effect="write",
    )
    async def _watches_cancel(args: WatchesCancelArgs, ctx: HarnessTurnContext) -> Dict[str, Any]:
        from app import database

        ok = database.delete_watch(args.watch_id, ctx.session_id)
        if not ok:
            return {"is_error": True, "error": f"Watch '{args.watch_id}' not found for this session."}
        return {"success": True, "cancelled_watch_id": args.watch_id}

    # ── General Web / Reference / News / Weather / Sports / Images ───────────

    @registry.register(
        name="web_search",
        description="Search the web for factual information, movies, books, docs, events, or general research.",
        args_model=WebSearchArgs,
        category="research",
        side_effect="read",
    )
    async def _web_search(args: WebSearchArgs, ctx: HarnessTurnContext) -> Dict[str, Any]:
        import app.main as main

        hits, engines_down = await main.web_search_ex(args.query, limit=args.limit)
        if engines_down:
            return {
                "is_error": True,
                "query": args.query,
                "results": [],
                "count": 0,
                "message": "Web search backends are currently unreachable — do not retry searching.",
            }
        hits = filter_and_rank_news_items(hits or [])
        if not hits:
            return {
                "query": args.query,
                "results": [],
                "count": 0,
                "message": "No web results found for that query; you may try rewording one more time.",
            }
        return {"query": args.query, "results": hits[: args.limit], "count": len(hits[: args.limit])}

    @registry.register(
        name="read_web_page",
        description="Fetch and extract clean readable text from a public URL (SSRF-guarded).",
        args_model=ReadWebPageArgs,
        category="research",
        side_effect="read",
    )
    async def _read_web_page(args: ReadWebPageArgs, ctx: HarnessTurnContext) -> Dict[str, Any]:
        import app.main as main

        return await main.read_web_page(args.url, max_chars=args.max_chars)

    @registry.register(
        name="get_news",
        description=(
            "Fetch current general/world/politics/tech/sports headlines (via LAS news_search + Google News RSS fallback) "
            "filtered through the unified quality & PR-spam guardrail. For stock market or finance news, prefer market_briefing."
        ),
        args_model=GetNewsArgs,
        category="research",
        side_effect="read",
    )
    async def _get_news(args: GetNewsArgs, ctx: HarnessTurnContext) -> Dict[str, Any]:
        import app.main as main

        items = await main.news_search(args.topic, limit=max(args.limit * 2, 12), category=args.category, country="us")
        filtered = filter_and_rank_news_items(items or [])[: args.limit]
        return {"topic": args.topic or args.category or "top stories", "items": filtered, "count": len(filtered)}

    @registry.register(
        name="get_weather",
        description="Get live current weather and forecast for a location.",
        args_model=GetWeatherArgs,
        category="utility",
        side_effect="read",
    )
    async def _get_weather(args: GetWeatherArgs, ctx: HarnessTurnContext) -> Dict[str, Any]:
        import app.main as main

        return await main.get_weather(args.location, units=args.units)

    @registry.register(
        name="get_sports_scores",
        description="Get live sports scores and schedules from ESPN for a league (nba, nfl, mlb, nhl, ufc, epl, etc.).",
        args_model=GetSportsScoresArgs,
        category="utility",
        side_effect="read",
    )
    async def _get_sports_scores(args: GetSportsScoresArgs, ctx: HarnessTurnContext) -> Dict[str, Any]:
        import app.main as main

        return await main.sports_scores(args.league)

    @registry.register(
        name="get_images",
        description="Find verified images for a visual subject (only use when the user wants pictures or as supplemental media alongside an answer).",
        args_model=GetImagesArgs,
        category="research",
        side_effect="read",
    )
    async def _get_images(args: GetImagesArgs, ctx: HarnessTurnContext) -> Dict[str, Any]:
        import app.main as main

        built = await main.build_image_config(args.query)
        if not built or not built.get("images"):
            return {"query": args.query, "images": [], "count": 0}
        return {"query": args.query, "title": built.get("title", args.query), "images": built["images"], "count": len(built["images"])}
