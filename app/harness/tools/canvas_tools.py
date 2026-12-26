"""Canvas DOM & widget management tools for html-notes's in-repo harness."""
from __future__ import annotations

import json
import re
import uuid
from typing import Any, Dict, Literal, Optional, Tuple

from bs4 import BeautifulSoup
from pydantic import BaseModel, Field, field_validator, model_validator

from app.canvas_dismiss import sanitize_widget_id
from app.harness.hooks import CommittedWidget, HarnessTurnContext
from app.harness.hydration import WIDGET_CATALOG, commit_widget_to_canvas
from app.harness.json_repair import parse_llm_json_object
from app.harness.registry import EmptyToolArgs, ToolRegistry, ToolSpec, tool_registry

_CANVAS_UPSERT_TOP_KEYS = frozenset({"widget_type", "config", "widget_id", "spoken_summary", "turn_complete"})
_ABBREV_RE = re.compile(r"\b(?:Mr|Mrs|Ms|Dr|Prof|Sr|Jr|St|vs|etc|e\.g|i\.e|U\.S|U\.K)\.$", re.IGNORECASE)
_SPOKEN_MAX_SENTENCES = 2
_SPOKEN_MAX_WORDS = 25


def _coerce_config_dict(raw: Any) -> Any:
    """Repair JSON-stringified `config` payloads emitted by smaller local models."""
    parsed, err = parse_llm_json_object(raw, allow_truncated_strings=False)
    if err is None and parsed is not None:
        return parsed
    return raw


def _split_sentences(text: str) -> list[str]:
    sentences: list[str] = []
    start = 0
    for m in re.finditer(r"[.!?]+(?:\s+|$)", text):
        candidate = text[start : m.end()].strip()
        if _ABBREV_RE.search(candidate):
            continue
        sentences.append(candidate)
        start = m.end()
    tail = text[start:].strip()
    if tail:
        sentences.append(tail)
    return sentences or [text]


def _trim_spoken_summary(text: Optional[str]) -> str:
    """Clamp spoken_summary to <=2 sentences and <=25 words on word boundaries."""
    clean = " ".join(str(text or "").split()).strip()
    if not clean:
        return ""
    clipped = " ".join(_split_sentences(clean)[:_SPOKEN_MAX_SENTENCES]).strip()
    words = clipped.split()
    if len(words) <= _SPOKEN_MAX_WORDS:
        return clipped
    short = " ".join(words[:_SPOKEN_MAX_WORDS]).rstrip(",;:-")
    return short if short.endswith((".", "!", "?")) else f"{short}…"


class CanvasUpsertWidgetArgs(BaseModel):
    widget_type: Literal[
        "data_card", "stock_card", "crypto_card", "checklist", "table", "kpi_row",
        "chart", "multi_chart", "youtube_player", "mini_music_player", "weather",
        "map", "scoreboard", "image", "timeline", "versus_card", "profile_card",
        "progress", "notes", "clock", "converter", "reminder", "app_grid", "watch",
        "settings", "action_confirm", "products", "wallet_graph", "iframe_app",
        "quality_profile", "custom",
    ] = Field(..., description="Registered canvas widget type from WIDGET_CATALOG.")
    config: Dict[str, Any] = Field(
        default_factory=dict,
        description=(
            "Widget payload JSON object (hydrated server-side). Common shapes: "
            "data_card={title, overview, answer, items:[{title,url,description}]}; "
            "checklist={title, items:[str]}; table={title, columns:[str], rows:[[...]]}; "
            "stock_card={symbol}; youtube_player={video_id, title, query}."
        ),
    )
    widget_id: Optional[str] = Field(
        default=None,
        description="Optional existing widget ID to update in place instead of creating a new card.",
    )
    spoken_summary: Optional[str] = Field(
        default=None,
        description=(
            "Optional 1-2 short spoken sentences (<=25 words) summarizing the takeaway for chat/TTS."
        ),
    )
    turn_complete: bool = Field(
        default=False,
        description=(
            "Set true ONLY when this widget completes the entire user request (no additional widgets "
            "or tool calls needed) and spoken_summary is provided, allowing immediate turn finish."
        ),
    )

    @model_validator(mode="before")
    @classmethod
    def _lift_top_level_config_fields(cls, value: Any) -> Any:
        """Lift flattened widget fields into `config` without masking a malformed nested config."""
        if not isinstance(value, dict):
            return value
        extra = {k: v for k, v in value.items() if k not in _CANVAS_UPSERT_TOP_KEYS}
        if not extra:
            return value
        has_raw_cfg = "config" in value and value.get("config") not in (None, "")
        if has_raw_cfg:
            raw_cfg = _coerce_config_dict(value.get("config"))
            if not isinstance(raw_cfg, dict):
                # Preserve malformed config so Pydantic rejects it instead of silently discarding it.
                return value
            merged_cfg = dict(raw_cfg)
        else:
            merged_cfg = {}
        for k, v in extra.items():
            merged_cfg.setdefault(k, v)
        out = {k: v for k, v in value.items() if k in _CANVAS_UPSERT_TOP_KEYS}
        out["config"] = merged_cfg
        return out

    @field_validator("config", mode="before")
    @classmethod
    def _parse_stringified_config(cls, value: Any) -> Any:
        return _coerce_config_dict(value)


class CanvasRemoveWidgetArgs(BaseModel):
    widget_id: str = Field(..., description="Exact widget ID on the canvas (e.g., 'stock-nvda' or 'news-12ab34cd').")


class CanvasModifyDomArgs(BaseModel):
    css_selector: str = Field(..., description="Exact CSS selector (prefer '#widget-id').")
    action: Literal["append", "prepend", "insert_before", "insert_after", "replace", "remove"] = Field(...)
    html_snippet: str = Field(default="", description="Safe HTML snippet (no <script> or on*= handlers).")


class CanvasReadArgs(BaseModel):
    selector: Optional[str] = Field(default=None, description="Optional CSS selector to inspect a single widget.")


EmptyCanvasArgs = EmptyToolArgs


def canonical_crypto_ref(cfg: Dict[str, Any], fallback: str = "") -> str:
    raw = str(cfg.get("coin_id") or cfg.get("ref") or fallback).strip()
    if not raw:
        return ""
    return raw if raw.startswith("dexs:") else raw.lower()


def register_widget_reservations(
    ctx: HarnessTurnContext,
    widget_type: str,
    cfg: Dict[str, Any],
    widget_id: str,
) -> None:
    """Record canonical and first-writer alias reservations for a widget ID."""
    for k in _widget_dedup_keys(widget_type, cfg):
        if widget_type == "crypto_card" and k.startswith("crypto_card:alias:"):
            ctx.reserved_widget_ids.setdefault(k, widget_id)
        else:
            ctx.reserved_widget_ids[k] = widget_id


def _widget_dedup_keys(widget_type: str, cfg: Dict[str, Any]) -> Tuple[str, ...]:
    """Return canonical + alias keys using `derive_widget_subject`, respecting case-sensitive DEX refs."""
    from app.canvas_manager import derive_widget_subject

    if not isinstance(cfg, dict):
        return ()
    keys: list[str] = []
    if widget_type == "crypto_card":
        canonical = canonical_crypto_ref(cfg)
        if canonical:
            keys.append(f"crypto_card:ref:{canonical}")
        for field in ("symbol", "name"):
            val = str(cfg.get(field) or "").strip().lower().lstrip("$")
            if val:
                k = f"crypto_card:alias:{val}"
                if k not in keys:
                    keys.append(k)
        return tuple(keys)

    subj = derive_widget_subject(widget_type, cfg)
    if subj and subj.get("value"):
        keys.append(f"{widget_type}:{str(subj['value']).strip().lower().lstrip('$')}")
    elif widget_type == "data_card":
        title = " ".join(str(cfg.get("title") or "").strip().lower().split())
        if title:
            keys.append(f"data_card:{title}")
    return tuple(keys)


def _deterministic_subject_widget_id(widget_type: str, cfg: Dict[str, Any]) -> Optional[str]:
    from app.harness.hydration import _resolve_widget_id

    if widget_type == "stock_card":
        sym = str(cfg.get("symbol") or "").strip().lower().lstrip("$")
        return sanitize_widget_id(f"stock-{sym}") if sym else _resolve_widget_id(widget_type, None)
    if widget_type == "crypto_card":
        canonical = canonical_crypto_ref(cfg)
        if canonical:
            return sanitize_widget_id(f"crypto-{canonical}")
        sym = str(cfg.get("symbol") or "").strip().lower().lstrip("$")
        return sanitize_widget_id(f"crypto-{sym}") if sym else _resolve_widget_id(widget_type, None)
    if widget_type == "weather":
        loc = str(cfg.get("location") or "").strip().lower()
        return sanitize_widget_id(f"weather-{loc}") if loc else _resolve_widget_id(widget_type, None)
    return _resolve_widget_id(widget_type, None)


def _crypto_refs_conflict(existing_cfg: Dict[str, Any], incoming_cfg: Dict[str, Any]) -> bool:
    c1, c2 = canonical_crypto_ref(existing_cfg), canonical_crypto_ref(incoming_cfg)
    return bool(c1 and c2 and c1 != c2)


def resolve_or_reserve_widget_id(
    ctx: HarnessTurnContext,
    widget_type: str,
    cfg: Dict[str, Any],
    explicit_id: Optional[str] = None,
) -> Optional[str]:
    """Synchronously reuse or reserve a stable widget ID per subject without conflating distinct tokens."""
    keys = _widget_dedup_keys(widget_type, cfg)
    if explicit_id:
        clean_id = sanitize_widget_id(explicit_id)
        register_widget_reservations(ctx, widget_type, cfg, clean_id)
        return clean_id
    # For crypto_card with a canonical ref, only reuse an existing ref match (never overwrite a different token sharing a ticker).
    if widget_type == "crypto_card" and canonical_crypto_ref(cfg):
        ref_key = f"crypto_card:ref:{canonical_crypto_ref(cfg)}"
        if ref_key in ctx.reserved_widget_ids:
            return ctx.reserved_widget_ids[ref_key]
    else:
        for k in keys:
            if k in ctx.reserved_widget_ids:
                return ctx.reserved_widget_ids[k]
    key_set = set(keys)
    if key_set:
        for existing in reversed(ctx.committed_widgets):
            if existing.widget_type != widget_type:
                continue
            if widget_type == "crypto_card" and _crypto_refs_conflict(existing.config, cfg):
                continue
            if set(_widget_dedup_keys(existing.widget_type, existing.config)) & key_set:
                register_widget_reservations(ctx, widget_type, cfg, existing.widget_id)
                return existing.widget_id
        reserved = _deterministic_subject_widget_id(widget_type, cfg)
        if reserved:
            register_widget_reservations(ctx, widget_type, cfg, reserved)
            return reserved
    return None


async def _canvas_upsert_widget(args: CanvasUpsertWidgetArgs, ctx: HarnessTurnContext) -> Dict[str, Any]:
    from app.harness.hydration import hydrate_widget_config

    wtype, hydrated_cfg = await hydrate_widget_config(args.widget_type, args.config, query_hint=ctx.user_message)
    # Reconcile canonical identity AFTER single hydration pass so concurrent BTC + bitcoin calls merge onto one ID.
    target_widget_id = resolve_or_reserve_widget_id(ctx, wtype, hydrated_cfg, args.widget_id)
    rid, evt, wtype, cfg = await commit_widget_to_canvas(
        ctx.session_id,
        wtype,
        hydrated_cfg,
        widget_id=target_widget_id,
        req_seq=ctx.req_seq,
        user_message=ctx.user_message,
        already_hydrated=True,
    )
    if not evt:
        return {"is_error": True, "error": f"Failed to commit widget '{wtype}' to canvas."}
    register_widget_reservations(ctx, wtype, cfg, rid)
    spoken = _trim_spoken_summary(args.spoken_summary)
    ctx.canvas_mutated = True
    ctx.record_committed_widget(
        CommittedWidget(
            widget_id=rid,
            widget_type=wtype,
            title=str(cfg.get("title") or cfg.get("symbol") or wtype),
            config=cfg,
            spoken_summary=spoken,
            turn_complete=bool(args.turn_complete and spoken),
        )
    )
    ctx.emit_raw_sse(evt)
    return {
        "success": True,
        "widget_id": rid,
        "widget_type": wtype,
        "title": str(cfg.get("title") or ""),
        "note": "Widget is live on the canvas. If no second widget was explicitly requested, end now with 1-2 short spoken sentences (<=25 words) summarizing the takeaway; do not repeat the card.",
    }


async def _canvas_remove_widget(args: CanvasRemoveWidgetArgs, ctx: HarnessTurnContext) -> Dict[str, Any]:
    from app.canvas_manager import commit_canvas

    wid = sanitize_widget_id(args.widget_id.lstrip("#"))
    found = {"removed": False}

    def _rm(soup: BeautifulSoup) -> bool:
        node = soup.find(id=wid)
        if node is None:
            return False
        node.decompose()
        found["removed"] = True
        return True

    evt = await commit_canvas(ctx.session_id, _rm)
    if not found["removed"] or not evt:
        return {"is_error": True, "error": f"Widget #{wid} was not found on the current canvas."}
    ctx.canvas_mutated = True
    ctx.emit_raw_sse(evt)
    return {"success": True, "removed_widget_id": wid}


def _describe_widget_node(node: Any, main: Any) -> Dict[str, str]:
    return {
        "id": str(node.get("id") or ""),
        "type": main._classify_canvas_widget(node),
        "title": str(node.get("data-widget-title") or node.get("data-title") or ""),
    }


def _select_remove_target(targets: list, selector: str, main: Any) -> Tuple[Optional[Any], str, list]:
    widget_hits = [
        t for t in targets
        if "widget-container" in (t.get("class") or [])
        or "glass-card" in (t.get("class") or [])
        or t.get("data-widget-type")
    ]
    check_set = widget_hits or targets
    if len(check_set) > 1:
        candidates = [_describe_widget_node(w, main) for w in check_set]
        err = f"Selector '{selector}' matched {len(check_set)} widgets; refusing to guess — supply an exact #id selector."
        return None, err, candidates
    return check_set[0], "", []


def _invalidate_widget_sig(target: Any) -> None:
    classes = target.get("class") or []
    is_root = "widget-container" in classes or "glass-card" in classes
    root = target if is_root else (target.find_parent(class_="widget-container") or target.find_parent(class_="glass-card"))
    if root is not None and root.get("data-sig"):
        root["data-sig"] = f"mod-{uuid.uuid4().hex[:12]}"


def _apply_dom_action(target: Any, action: str, html_snippet: str) -> None:
    if action == "remove":
        target.decompose()
        return
    frag = BeautifulSoup(html_snippet or "", "html.parser")
    ops = {
        "append": lambda: target.append(frag),
        "prepend": lambda: target.insert(0, frag),
        "insert_before": lambda: target.insert_before(frag),
        "insert_after": lambda: target.insert_after(frag),
        "replace": lambda: target.replace_with(frag),
    }
    ops[action]()


async def _canvas_modify_dom(args: CanvasModifyDomArgs, ctx: HarnessTurnContext) -> Dict[str, Any]:
    import app.main as main
    from app.canvas_manager import commit_canvas

    outcome: Dict[str, Any] = {"ok": False, "error": "", "candidates": [], "affected": None}

    def _mod(soup: BeautifulSoup) -> bool:
        targets = soup.select(args.css_selector)
        if not targets:
            outcome["error"] = f"Selector '{args.css_selector}' not found on canvas."
            return False
        if args.action == "remove":
            target, err, cands = _select_remove_target(targets, args.css_selector, main)
            if err:
                outcome["error"], outcome["candidates"] = err, cands
                return False
            outcome["affected"] = _describe_widget_node(target, main)
        else:
            target = targets[0]
        _invalidate_widget_sig(target)
        _apply_dom_action(target, args.action, args.html_snippet)
        outcome["ok"] = True
        return True

    evt = await commit_canvas(ctx.session_id, _mod)
    if not outcome["ok"] or not evt:
        err_res: Dict[str, Any] = {"is_error": True, "error": outcome["error"] or "Canvas DOM modification failed."}
        if outcome["candidates"]:
            err_res["candidates"] = outcome["candidates"]
        return err_res
    ctx.canvas_mutated = True
    ctx.emit_raw_sse(evt)
    res: Dict[str, Any] = {"success": True, "action": args.action, "selector": args.css_selector}
    if outcome["affected"]:
        res["affected"] = outcome["affected"]
    return res


async def _canvas_read(args: CanvasReadArgs, ctx: HarnessTurnContext) -> Dict[str, Any]:
    from app.canvas_manager import get_session_canvas
    from app.domain.canvas.service import canvas_service

    html = get_session_canvas(ctx.session_id) or ctx.current_canvas or ""
    return canvas_service.read_dom(current_canvas_html=html, selector=args.selector)


async def _list_widget_types(args: EmptyToolArgs, ctx: HarnessTurnContext) -> Dict[str, Any]:
    return {"widgets": list(WIDGET_CATALOG), "count": len(WIDGET_CATALOG)}


_CANVAS_SPECS = (
    ToolSpec(
        name="canvas_upsert_widget",
        description=(
            "Place a new widget on the canvas or update an existing widget in place (when widget_id is supplied). "
            "Hydrates configs automatically and commits immediately to the live canvas."
        ),
        args_model=CanvasUpsertWidgetArgs,
        handler=_canvas_upsert_widget,
        category="canvas",
        side_effect="ui_mutate",
        max_repeats=3,
    ),
    ToolSpec(
        name="canvas_remove_widget",
        description="Remove one widget from the canvas by its exact widget_id.",
        args_model=CanvasRemoveWidgetArgs,
        handler=_canvas_remove_widget,
        category="canvas",
        side_effect="ui_mutate",
    ),
    ToolSpec(
        name="canvas_modify_dom",
        description="Apply a surgical DOM update (append, prepend, insert_before, insert_after, replace, remove) to a canvas node.",
        args_model=CanvasModifyDomArgs,
        handler=_canvas_modify_dom,
        category="canvas",
        side_effect="ui_mutate",
    ),
    ToolSpec(
        name="canvas_read",
        description="Inspect the widgets currently rendered on the user's canvas.",
        args_model=CanvasReadArgs,
        handler=_canvas_read,
        category="canvas",
        side_effect="read",
    ),
    ToolSpec(
        name="list_widget_types",
        description="List supported canvas widget types and their descriptions.",
        args_model=EmptyToolArgs,
        handler=_list_widget_types,
        category="canvas",
        side_effect="read",
    ),
)


def register_canvas_tools(registry: ToolRegistry = tool_registry) -> None:
    if registry.get("canvas_upsert_widget") is not None:
        return
    for spec in _CANVAS_SPECS:
        registry.register_spec(spec)
