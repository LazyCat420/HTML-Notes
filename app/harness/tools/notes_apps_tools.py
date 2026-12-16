"""Notes journal, Portal App Hub, and Watch tools for html-notes's in-repo harness."""
from __future__ import annotations

from typing import Any, Dict, List, Optional

from pydantic import BaseModel, Field

from app.harness.hooks import CommittedWidget, HarnessTurnContext
from app.harness.hydration import commit_widget_to_canvas
from app.harness.registry import EmptyToolArgs, ToolRegistry, ToolSpec, tool_registry


EmptyArgs = EmptyToolArgs


class NotesCreateArgs(BaseModel):
    title: str = Field(..., description="Note title.")
    rendered_html: str = Field(..., description="Semantic HTML fragment (<article>, <p>, <ul>, <li>, <table>, etc.; no <script> or on*=).")
    tags: List[str] = Field(default_factory=list, description="Topic tags.")
    links: List[str] = Field(default_factory=list, description="Optional note IDs to link.")


class NotesUpdateArgs(BaseModel):
    note_id: str = Field(..., description="Existing note ID.")
    title: Optional[str] = Field(default=None)
    rendered_html: Optional[str] = Field(default=None)
    tags: Optional[List[str]] = Field(default=None)
    links: Optional[List[str]] = Field(default=None)


class NotesGetArgs(BaseModel):
    note_id: str = Field(..., description="Note ID to retrieve.")


class NotesSearchArgs(BaseModel):
    query: str = Field(..., description="Search phrase across saved note titles, tags, and content.")


class NotesLinkArgs(BaseModel):
    source_note_id: str = Field(...)
    target_note_id: str = Field(...)


class AppsListArgs(BaseModel):
    include_hidden: bool = Field(default=False)


class AppsOpenArgs(BaseModel):
    app_id_or_name: str = Field(..., description="Portal app name or id (e.g., 'trading-client', 'youtube-wallgarden', 'music-player').")


class AppsExecuteActionArgs(BaseModel):
    app_id: str = Field(..., description="Service ID from app_actions.json (e.g., 'spark-console', 'tools-service', 'trading-client').")
    action: str = Field(..., description="Registered action name on that service.")
    params: Dict[str, Any] = Field(default_factory=dict)


class WatchesCancelArgs(BaseModel):
    watch_id: str = Field(..., description="Watch ID to cancel.")


async def _notes_create(args: NotesCreateArgs, ctx: HarnessTurnContext) -> Dict[str, Any]:
    from app.domain.notes.service import notes_service

    return notes_service.create_note(
        title=args.title,
        rendered_html=args.rendered_html,
        tags=args.tags,
        links=args.links,
        session_id=ctx.session_id,
    )


async def _notes_update(args: NotesUpdateArgs, ctx: HarnessTurnContext) -> Dict[str, Any]:
    from app.domain.notes.service import notes_service

    fields = {k: v for k, v in args.model_dump(exclude_none=True).items() if k != "note_id"}
    return notes_service.update_note(note_id=args.note_id, session_id=ctx.session_id, **fields)


async def _notes_get(args: NotesGetArgs, ctx: HarnessTurnContext) -> Dict[str, Any]:
    from app.domain.notes.service import notes_service

    return notes_service.get_note(args.note_id)


async def _notes_search(args: NotesSearchArgs, ctx: HarnessTurnContext) -> Dict[str, Any]:
    from app.domain.notes.service import notes_service

    return notes_service.search_notes(args.query)


async def _notes_link(args: NotesLinkArgs, ctx: HarnessTurnContext) -> Dict[str, Any]:
    from app.domain.notes.service import notes_service

    return notes_service.link_notes(args.source_note_id, args.target_note_id, session_id=ctx.session_id)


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


async def _park_destructive_action(args: AppsExecuteActionArgs, ctx: HarnessTurnContext) -> Dict[str, Any]:
    from app.services.app_actions import build_action_confirm_config, park_pending_action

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


async def _apps_execute_action(args: AppsExecuteActionArgs, ctx: HarnessTurnContext) -> Dict[str, Any]:
    from app.services.app_actions import execute_app_action, get_action_spec

    spec = get_action_spec(args.app_id, args.action)
    if not spec:
        return {"is_error": True, "error": f"Unknown action '{args.app_id}.{args.action}'."}
    if spec.get("destructive"):
        return await _park_destructive_action(args, ctx)
    return await execute_app_action(args.app_id, args.action, args.params)


async def _watches_list(args: EmptyToolArgs, ctx: HarnessTurnContext) -> Dict[str, Any]:
    from app import database

    rows = database.list_watches(ctx.session_id)
    return {"watches": rows, "count": len(rows)}


async def _watches_cancel(args: WatchesCancelArgs, ctx: HarnessTurnContext) -> Dict[str, Any]:
    from app import database

    if not database.delete_watch(args.watch_id, ctx.session_id):
        return {"is_error": True, "error": f"Watch '{args.watch_id}' not found for this session."}
    return {"success": True, "cancelled_watch_id": args.watch_id}


_NOTES_APPS_SPECS = (
    ToolSpec("notes_create", "Create and persist a structured HTML note in the user's knowledge journal.", NotesCreateArgs, _notes_create, "notes", "write"),
    ToolSpec("notes_update", "Update an existing note owned by this session.", NotesUpdateArgs, _notes_update, "notes", "write"),
    ToolSpec("notes_get", "Retrieve a note by its note_id.", NotesGetArgs, _notes_get, "notes", "read"),
    ToolSpec("notes_search", "Search the user's saved notes by keyword.", NotesSearchArgs, _notes_search, "notes", "read"),
    ToolSpec("notes_link", "Link two saved notes in the knowledge graph.", NotesLinkArgs, _notes_link, "notes", "write"),
    ToolSpec("apps_list", "List the user's registered self-hosted apps/services and available container actions.", AppsListArgs, _apps_list, "apps", "read"),
    ToolSpec("apps_open", "Open one of the user's registered Portal apps in a new browser tab.", AppsOpenArgs, _apps_open, "apps", "ui_mutate"),
    ToolSpec(
        "apps_execute_action",
        "Run a registered container action from app_actions.json (e.g. spark-console.spark, smartgarden.garden, tools-service.earthquakes, trading-client.start_cycle). Destructive actions automatically place a confirmation card and wait for user approval.",
        AppsExecuteActionArgs,
        _apps_execute_action,
        "apps",
        "external_action",
    ),
    ToolSpec("watches_list", "List active background watches for the current session.", EmptyToolArgs, _watches_list, "watches", "read"),
    ToolSpec("watches_cancel", "Cancel a standing watch by watch_id.", WatchesCancelArgs, _watches_cancel, "watches", "write"),
)


def register_notes_apps_tools(registry: ToolRegistry = tool_registry) -> None:
    if registry.get("notes_create") is not None:
        return
    for spec in _NOTES_APPS_SPECS:
        registry.register_spec(spec)
