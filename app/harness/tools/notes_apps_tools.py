"""Notes journal, Portal App Hub, and Watch tools for html-notes's in-repo harness."""
from __future__ import annotations

from typing import Any, Dict, List, Optional

from pydantic import BaseModel, Field

from app.harness.hooks import CommittedWidget, HarnessTurnContext
from app.harness.hydration import claim_and_commit_widget, commit_widget_to_canvas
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


def _read_vault_note_body(slug: str, fallback_excerpt: str = "") -> tuple[str, str]:
    import pathlib
    import app.main as _main
    import app.routes.notes as _notes_route

    vault_dir = pathlib.Path(getattr(_notes_route, "OBSIDIAN_VAULT_DIR", _main.OBSIDIAN_VAULT_DIR))
    path = vault_dir / f"{_main._note_slug(slug)}.md"
    if not path.exists():
        alt = _main._note_path(slug)
        if alt is not None and alt.exists():
            path = alt
    if path.exists():
        try:
            fm = _main._parse_frontmatter(path.read_text(encoding="utf-8"))
            return str(fm.get("body") or fallback_excerpt), str(fm.get("created") or "")
        except (OSError, ValueError):
            pass
    return fallback_excerpt, ""


def _get_vault_note_by_slug_or_title(note_id: str) -> Optional[Dict[str, Any]]:
    import app.main as _main
    from app.routes.notes import list_vault_notes

    key = (note_id or "").strip()
    if not key:
        return None
    slug_cand = _main._note_slug(key)
    key_low = key.lower()
    for n in list_vault_notes(include_body=True):
        slug = str(n.get("slug") or "")
        title = str(n.get("title") or "")
        if slug.lower() == key_low or slug.lower() == slug_cand.lower() or title.lower() == key_low:
            body, created = _read_vault_note_body(slug, str(n.get("excerpt") or ""))
            return {
                "source": "vault",
                "note_id": slug,
                "slug": slug,
                "title": title or slug,
                "tags": n.get("tags") or [],
                "content": body[:4000],
                "created": created,
                "updated": n.get("updated") or "",
            }
    return None


async def _notes_get(args: NotesGetArgs, ctx: HarnessTurnContext) -> Dict[str, Any]:
    from app.domain.notes.service import notes_service

    res = notes_service.get_note(args.note_id)
    if isinstance(res, dict) and res.get("is_error"):
        vault_note = _get_vault_note_by_slug_or_title(args.note_id)
        if vault_note is not None:
            return vault_note
    return res


def _list_vault_notes_sync(*, include_full_content: bool = False) -> List[Dict[str, Any]]:
    import app.main as _main
    _ = _main
    from app.routes.notes import list_vault_notes

    notes = [{"source": "vault", **n} for n in list_vault_notes(include_body=True)]
    if include_full_content and len(notes) <= 10:
        for n in notes:
            body, _ = _read_vault_note_body(str(n.get("slug") or ""), str(n.get("excerpt") or ""))
            if body:
                n["content"] = body[:1200]
    return notes


async def _notes_list(args: EmptyToolArgs, ctx: HarnessTurnContext) -> Dict[str, Any]:
    from app import database

    sqlite_rows = database.list_all_notes() or []
    vault_all = _list_vault_notes_sync(include_full_content=True)
    journal = [
        {"source": "journal", "note_id": r.get("id"), "title": r.get("title"), "tags": r.get("tags") or []}
        for r in sqlite_rows[:30]
    ]
    vault = [
        {k: v for k, v in n.items() if k != "_body_lower"}
        for n in vault_all[:30]
    ]
    total_journal = len(sqlite_rows)
    total_vault = len(vault_all)
    return {
        "journal_notes": journal,
        "vault_notes": vault,
        "journal_count": total_journal,
        "vault_count": total_vault,
        "total_notes_count": total_journal + total_vault,
        "truncated": total_journal > 30 or total_vault > 30,
    }


async def _notes_search(args: NotesSearchArgs, ctx: HarnessTurnContext) -> Dict[str, Any]:
    from app import database
    from app.domain.notes.service import notes_service

    q = (args.query or "").strip()
    q_low = q.lower()
    sqlite_res = notes_service.search_notes(q)
    journal_hits = sqlite_res.get("results") if isinstance(sqlite_res, dict) else []
    if not isinstance(journal_hits, list):
        journal_hits = []

    vault_all = _list_vault_notes_sync()
    vault_hits = [
        {k: v for k, v in n.items() if k != "_body_lower"}
        for n in vault_all
        if not q_low
        or q_low in n["title"].lower()
        or q_low in n["slug"].lower()
        or q_low in n["_body_lower"]
        or any(q_low in str(t).lower() for t in n["tags"])
    ]

    all_journal = database.list_all_notes() or []
    total_count = len(all_journal) + len(vault_all)
    result: Dict[str, Any] = {
        "query": q,
        "journal_matches": journal_hits[:20],
        "vault_matches": vault_hits[:20],
        "match_count": len(journal_hits) + len(vault_hits),
        "total_notes_count": total_count,
    }
    if result["match_count"] == 0:
        sample_vault = [{"source": "vault", "slug": n["slug"], "title": n["title"]} for n in vault_all[:10]]
        sample_journal = [{"source": "journal", "note_id": r.get("id"), "title": r.get("title")} for r in all_journal[:10]]
        available = sample_vault + sample_journal
        is_sample = len(vault_all) > 10 or len(all_journal) > 10
        result["available_notes"] = available
        result["available_notes_truncated"] = is_sample
        result["note"] = (
            "No notes matched that keyword. "
            + (
                f"Showing a recent sample ({len(available)} of {total_count}) in `available_notes`; use `notes_list` or a narrower keyword if needed."
                if is_sample
                else "All existing notes are listed in `available_notes` above — summarize directly for the user."
            )
        )
    return result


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

    if ctx.remaining_widget_slots() < 1:
        return {
            "is_error": True,
            "error": (
                f"Cannot mount confirmation card for '{args.app_id}.{args.action}': "
                f"turn widget limit reached ({ctx.max_turn_widgets} widgets already mounted)."
            ),
        }
    pending_id = park_pending_action(args.app_id, args.action, args.params)
    cfg = build_action_confirm_config(args.app_id, args.action, args.params, pending_id)
    confirm_id = f"confirm-{pending_id[:8]}"
    rid, evt, wtype, final_cfg, claimed = await claim_and_commit_widget(
        ctx,
        "action_confirm",
        cfg,
        widget_id=confirm_id,
        commit_fn=commit_widget_to_canvas,
    )
    if not claimed:
        return {
            "is_error": True,
            "error": f"Cannot mount confirmation card for '{args.app_id}.{args.action}': turn widget limit reached.",
        }
    if not evt:
        return {
            "is_error": True,
            "error": f"Failed to mount confirmation card for '{args.app_id}.{args.action}'.",
        }
    ctx.canvas_mutated = True
    ctx.record_committed_widget(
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
    ToolSpec("notes_get", "Retrieve a saved journal note by note_id or a vault markdown note by slug/title.", NotesGetArgs, _notes_get, "notes", "read"),
    ToolSpec("notes_search", "Search the user's saved journal and vault markdown notes by keyword (also returns available note titles when 0 matches are found).", NotesSearchArgs, _notes_search, "notes", "read"),
    ToolSpec("notes_list", "List all saved journal and markdown vault notes.", EmptyToolArgs, _notes_list, "notes", "read"),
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
