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
# Numbered list markers are line-start markers, so protect them before
# clean_for_speech collapses the line breaks. Inline markers after a sentence
# delimiter are protected after cleaning so "Stocks gained 5. Apple led" still
# splits at the numeric sentence ending.
_LINE_STEP_RE = re.compile(
    r"(?m)^([ \t]*(?:>\s*)?(?:[*_]+)?\d{1,2}\.)[ \t]+")
_INLINE_STEP_RE = re.compile(r"(^|[.!?:]\s+)(\d{1,2}\.)\s+")
_INITIAL_RE = re.compile(r"\b([A-Z]\.)\s+")
_PROTECTED_DOT_RE = re.compile(
    r"\b(U\.S\.|U\.K\.|E\.U\.|U\.N\.|e\.g\.|i\.e\.|etc\.|vs\.|Mr\.|Mrs\.|Ms\.|"
    r"Dr\.|Prof\.|St\.|Jr\.|Sr\.|Inc\.|Corp\.|Ltd\.|Jan\.|Feb\.|Mar\.|Apr\.|"
    r"Aug\.|Sept?\.|Oct\.|Nov\.|Dec\.)\s+",
    re.I,
)
_SENTINEL = "__OMP_SP__"
_PRE_SENTINEL = "\ue000"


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

    Protects ``U.S.`` / ``U.K.`` / ``e.g.`` / ``i.e.``, single-letter initials
    (``J. R. Smith``) and numbered list markers (``1.``, ``2.``) so a leading
    step number stays attached to its sentence.
    """
    raw = _LINE_STEP_RE.sub(
        lambda m: m.group(1) + _PRE_SENTINEL, str(text or ""))
    clean = clean_for_speech(raw)
    if not clean:
        return []
    protected = _PROTECTED_DOT_RE.sub(lambda m: m.group(1) + _SENTINEL, clean)
    protected = _INITIAL_RE.sub(lambda m: m.group(1) + _SENTINEL, protected)
    protected = _INLINE_STEP_RE.sub(
        lambda m: m.group(1) + m.group(2) + _SENTINEL, protected)
    parts = []
    for part in _SENTENCE_SPLIT_RE.split(protected):
        part = part.replace(_SENTINEL, " ").replace(_PRE_SENTINEL, " ").strip()
        if part:
            parts.append(part)
    return parts


_DANGLING_TAIL_WORDS = frozenset({
    "and", "or", "but", "a", "an", "the", "to", "of", "for", "with", "in",
    "on", "at", "by", "as", "is", "are", "was", "were", "your", "its",
    "their", "this", "that", "from", "into",
})


def trim_spoken_summary(
        text: Any, max_sentences: int = 2, max_words: int = 25) -> str:
    """Clamp spoken text to sentence and word limits on word boundaries."""
    if max_sentences <= 0 or max_words <= 0:
        return ""
    sentences = split_sentences(text)[:max_sentences]
    clipped = " ".join(sentences).strip()
    if not clipped:
        return ""
    words = clipped.split()
    if len(words) <= max_words:
        return clipped
    if len(sentences) > 1:
        first_words = sentences[0].split()
        if 6 <= len(first_words) <= max_words:
            return sentences[0]
    clamped = words[:max_words]
    while len(clamped) > 1 and clamped[-1].rstrip(",;:-").lower() in _DANGLING_TAIL_WORDS:
        clamped.pop()
    short = " ".join(clamped).rstrip(",;:-")
    return short if short.endswith((".", "!", "?")) else f"{short}…"


def first_sentences(text: Any, count: int = 2, limit: int = 280) -> str:
    """Return up to ``count`` cleaned sentences, capped cleanly at ``limit`` characters."""
    if count <= 0:
        return ""
    sentences = split_sentences(text)[:count]
    joined = " ".join(sentences).strip()
    if len(joined) <= limit:
        return joined
    if len(sentences) > 1 and 40 <= len(sentences[0]) <= limit:
        return sentences[0]
    trimmed = joined[:limit].rsplit(" ", 1)[0]
    words = trimmed.split()
    while len(words) > 1 and words[-1].rstrip(".,;:-").lower() in _DANGLING_TAIL_WORDS:
        words.pop()
    short = " ".join(words).rstrip(".,;:-")
    return short if short.endswith((".", "!", "?")) else f"{short}…"
