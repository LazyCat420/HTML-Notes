"""Single-policy Note HTML Auditor (delegates to app.harness.safety)."""
from typing import Any, Dict

from app.harness.safety import (
    NOTE_ALLOWED_ATTRIBUTES as ALLOWED_ATTRIBUTES,
    NOTE_ALLOWED_TAGS as ALLOWED_TAGS,
    audit_note_html,
)


def audit_html_fragment(html_content: str) -> Dict[str, Any]:
    """Audit a note HTML fragment using html-notes's unified HTML safety policy."""
    return audit_note_html(html_content)


__all__ = ["ALLOWED_TAGS", "ALLOWED_ATTRIBUTES", "audit_html_fragment"]
