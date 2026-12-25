"""Shared text cleaning and sentence selection for spoken replies.

Both the canvas ``_spoken_summary`` path (TTS) and the JARVIS fast path's
answer preview need the same markdown/URL cleanup and the same abbreviation-
aware sentence splitter. Keeping that in one place stops the two copies from
drifting apart.
"""
from __future__ import annotations

import re
from typing import Any, List

_MD_LINK_RE = re.compile(r"\[([^\]]+)\]\([^)]*\)")
_URL_RE = re.compile(r"https?://\S+")
_MD_MARK_RE = re.compile(r"[*_`#>\[\]()]")
_SPACE_PUNCT_RE = re.compile(r"\s+([.,!?;:])")
_WS_RE = re.compile(r"\s+")
_SENTENCE_SPLIT_RE = re.compile(r"(?<=[.!?])\s+")
_NUMBERED_STEP_RE = re.compile(r"(?<!\d)(\d{1,2}\.)\s+")
_PROTECTED_DOT_RE = re.compile(
    r"\b(U\.S\.|U\.K\.|E\.U\.|U\.N\.|e\.g\.|i\.e\.|etc\.|vs\.|Mr\.|Mrs\.|Ms\.|"
    r"Dr\.|Prof\.|St\.|Jr\.|Sr\.|Inc\.|Corp\.|Ltd\.|Jan\.|Feb\.|Mar\.|Apr\.|"
    r"Aug\.|Sept?\.|Oct\.|Nov\.|Dec\.)\s+",
    re.I,
)
_SENTINEL = "__OMP_SP__"


def clean_for_speech(text: Any) -> str:
    """Normalise prose for reading aloud: no markdown/URLs/arrows, tidy spacing."""
    out = str(text or "")
    out = out.replace("→", " to ").replace("->", " to ").replace("&", " and ")
    out = _MD_LINK_RE.sub(r"\1", out)
    out = _URL_RE.sub("", out)
    out = _MD_MARK_RE.sub("", out)
    out = _SPACE_PUNCT_RE.sub(r"\1", out)
    return _WS_RE.sub(" ", out).strip()


def split_sentences(text: Any) -> List[str]:
    """Split cleaned prose into sentences without breaking abbreviations or steps.

    Protects ``U.S.`` / ``U.K.`` / ``e.g.`` / ``i.e.`` and numbered list markers
    (``1.``, ``2.``) so a leading step number stays attached to its sentence.
    """
    clean = clean_for_speech(text)
    if not clean:
        return []
    protected = _PROTECTED_DOT_RE.sub(lambda m: m.group(1) + _SENTINEL, clean)
    protected = _NUMBERED_STEP_RE.sub(lambda m: m.group(1) + _SENTINEL, protected)
    parts = []
    for part in _SENTENCE_SPLIT_RE.split(protected):
        part = part.replace(_SENTINEL, " ").strip()
        if part:
            parts.append(part)
    return parts


def first_sentences(text: Any, count: int = 2, limit: int = 280) -> str:
    """Return up to ``count`` cleaned sentences, capped at ``limit`` characters."""
    if count <= 0:
        return ""
    joined = " ".join(split_sentences(text)[:count]).strip()
    if len(joined) > limit:
        joined = joined[:limit].rsplit(" ", 1)[0].rstrip(".,;:") + "…"
    return joined
