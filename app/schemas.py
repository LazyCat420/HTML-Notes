"""Consolidated FastAPI Pydantic request schemas for html-notes."""
from __future__ import annotations

from typing import Any, Dict, List, Optional

from pydantic import BaseModel


class MessageRequest(BaseModel):
    session_id: str
    message: str
    target_note_id: Optional[str] = None
    provider: Optional[str] = None
    model: Optional[str] = None
    current_canvas: Optional[str] = None
    # The widget the question came FROM, when the client knows it (the last one
    # the user interacted with, or an explicit "ask about this"). Everything else
    # in follow-up targeting is inference from the message text; this is a fact,
    # so it outranks the model's guess AND the topical score. Optional — the
    # server still infers when it's absent.
    focus_widget_id: Optional[str] = None
    # Version of the canvas the client's current_canvas snapshot is based on
    # (the last `component` version it painted, or the seed from history load).
    # Lets _run_turn refuse a snapshot taken before another turn's commit.
    canvas_version: Optional[int] = None
    # Set when send_message re-enters itself with a rewritten message ("same
    # for tokyo" → "weather in tokyo"); the anaphora lane skips a request that
    # carries it, so a rewrite can never loop.
    rewritten_from: Optional[str] = None


class CreateNoteRequest(BaseModel):
    title: str
    tags: List[str] = []
    links: List[str] = []
    canonical_blocks: List[Dict[str, Any]] = []
    rendered_html: str
    session_id: Optional[str] = None


class UpdateNoteRequest(BaseModel):
    note_id: str
    title: Optional[str] = None
    tags: Optional[List[str]] = None
    links: Optional[List[str]] = None
    canonical_blocks: Optional[List[Dict[str, Any]]] = None
    rendered_html: Optional[str] = None
    session_id: Optional[str] = None


class LinkNotesRequest(BaseModel):
    source_note_id: str
    target_note_id: str
    session_id: Optional[str] = None


class ClaimNoteRequest(BaseModel):
    note_id: str
    session_id: str
    owner_id: Optional[str] = None


class TranscribeRequest(BaseModel):
    audio: str  # Base64 audio payload


class TTSSynthesizeRequest(BaseModel):
    text: str


class SaveNoteRequest(BaseModel):
    title: str = "Untitled"
    content: str = ""
    tags: List[str] = []
    slug: str = ""  # set when re-saving an existing note (keeps the same file)


__all__ = [
    "MessageRequest",
    "CreateNoteRequest",
    "UpdateNoteRequest",
    "LinkNotesRequest",
    "ClaimNoteRequest",
    "TranscribeRequest",
    "TTSSynthesizeRequest",
    "SaveNoteRequest",
]
