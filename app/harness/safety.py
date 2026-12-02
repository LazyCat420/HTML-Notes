"""Single unified HTML safety & content quality guardrail for html-notes.

Resolves the previous three-way contradiction where `app/agents/auditor.py`
forbade `<button>`/`onclick` while invoking `app/lib/html_auditor.py` (which
required `onclick` on `<button>`), while `app/tooling/policy.py` banned all
inline `on*=` attributes — and consolidates the two separate PR-spam filters
(`app/content_quality.py` vs. `app/main.py:_drop_pr_spam`) into one pass.
"""
from __future__ import annotations

import logging
import re
from html.parser import HTMLParser
from typing import Any, Dict, List, Optional, Tuple

logger = logging.getLogger("html_notes.harness.safety")

NOTE_ALLOWED_TAGS = frozenset({
    "article", "section", "header", "p", "ul", "ol", "li", "blockquote", "hr",
    "strong", "em", "code", "pre", "a", "mark", "small", "time", "data", "span",
    "div", "aside", "table", "thead", "tbody", "tr", "th", "td",
    "h1", "h2", "h3", "h4", "h5", "h6",
})

NOTE_ALLOWED_ATTRIBUTES = frozenset({
    "data-note-id", "data-tag", "data-source", "data-timestamp", "href",
    "class", "style",
})

_WIDGET_FORBIDDEN_TAGS = frozenset({"script", "iframe", "object", "embed", "applet", "meta"})
_DANGEROUS_URI_RE = re.compile(r"^\s*(?:javascript|vbscript)\s*:|^\s*data\s*:\s*text/html", re.IGNORECASE)

# Consolidated PR-spam / paid-promo / stock-listicle detector (unites main.py + content_quality.py)
_PR_SPAM_SIGNATURES = (
    "globenewswire", "prnewswire", "pr newswire", "accesswire", "business wire",
    "businesswire", "newsfile", "ein presswire", "send2press", "24-7 press release",
    "sponsored content", "promoted story", "advertorial", "brand spotlight",
    "paid partnership", "partner content", "paid press release", "press release distributor",
    "stocks we like better", "motley fool", "zacks", "benzinga", "insider monkey",
    "simply wall st", "24/7 wall st", "invezz", "stocktwits", "marketbeat",
    "tipranks", "investorplace",
)
_PR_SPAM_TITLE_RE = re.compile(
    r"\b(?:announces?\s+(?:launch|partnership|expansion|closing|pricing|completion|appointment)|"
    r"to\s+present\s+at|participate\s+in\s+upcoming\s+investor|"
    r"schedules?\s+(?:first|second|third|fourth|q[1-4])\s+quarter|"
    r"reports?\s+inducement\s+grants?|shareholder\s+alert|class\s+action|"
    r"law\s+offices?\s+of|reminds\s+investors\s+of\s+deadline|"
    r"sponsored\s+content|promoted\s+story|advertorial)\b"
    r"|\b\d+\s+(?:best|top|stocks?|things|reasons|ways)\b.*\b(?:to\s+buy|you\s+should|right\s+now)\b"
    r"|\b\d{2,3}%\s+(?:upside|downside)\b"
    r"|\bprice\s+target\b.*\b(?:raised|lifted|cut|lowered|to\s+\$\d)"
    r"|\b(?:strong\s+)?buy\s+rating\b|\bshould\s+you\s+buy\b",
    re.IGNORECASE,
)


class _NoteHTMLParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.errors: List[str] = []
        self.found_tags: List[str] = []

    def handle_starttag(self, tag: str, attrs: List[Tuple[str, Optional[str]]]) -> None:
        low_tag = tag.lower()
        self.found_tags.append(low_tag)
        if low_tag not in NOTE_ALLOWED_TAGS:
            self.errors.append(f"Forbidden HTML tag: <{tag}>")
            return
        for attr, value in attrs:
            self._check_attr(tag, attr, value)

    def _check_attr(self, tag: str, attr: Optional[str], value: Optional[str]) -> None:
        low_attr = (attr or "").lower()
        val = value or ""
        if low_attr.startswith("on"):
            self.errors.append(f"Forbidden attribute (inline event handler) on <{tag}>: {attr}")
            return
        if low_attr not in NOTE_ALLOWED_ATTRIBUTES:
            self.errors.append(f"Forbidden attribute on <{tag}>: {attr}")
            return
        if low_attr == "href" and not (val.startswith("#note_") or val.startswith("note_")):
            self.errors.append(
                f"Invalid link href target: {val}. Must start with '#note_' or 'note_'"
            )
        if low_attr == "style" and re.search(r"expression\s*\(|javascript\s*:", val, re.I):
            self.errors.append(f"Forbidden CSS expression in style attribute on <{tag}>")


class _WidgetSafetyParser(HTMLParser):
    """AST-free HTML parser that inspects real tags/attributes without false positives on prose."""

    def __init__(self) -> None:
        super().__init__()
        self.errors: List[str] = []

    def handle_starttag(self, tag: str, attrs: List[Tuple[str, Optional[str]]]) -> None:
        low_tag = tag.lower()
        if low_tag == "script":
            self.errors.append("Forbidden <script> tag")
        elif low_tag in _WIDGET_FORBIDDEN_TAGS:
            self.errors.append(f"Forbidden active/embedded tag <{low_tag}>")
        for attr, value in attrs:
            low_attr = (attr or "").lower()
            val = value or ""
            if low_attr.startswith("on") and len(low_attr) > 2:
                self.errors.append(f"Forbidden inline event handler attribute ({low_attr}=)")
            if _DANGEROUS_URI_RE.search(val):
                self.errors.append(f"Forbidden javascript:/vbscript:/data:text/html URI in {low_attr}")


def audit_note_html(html_content: str) -> Dict[str, Any]:
    """Validate note HTML against the single non-contradicting allowlist."""
    if not html_content or not html_content.strip():
        return {"is_valid": False, "errors": ["empty content"], "tags": []}

    parser = _NoteHTMLParser()
    try:
        parser.feed(html_content)
        parser.close()
    except Exception as e:
        return {"is_valid": False, "errors": [f"HTML parsing failed: {e}"], "tags": []}

    return {
        "is_valid": len(parser.errors) == 0,
        "errors": list(parser.errors),
        "tags": sorted(set(parser.found_tags)),
    }


def validate_widget_html_safety(html_snippet: str) -> Tuple[bool, List[str]]:
    """Reject dangerous HTML patterns on model-authored DOM snippets using HTMLParser."""
    if not html_snippet:
        return True, []
    parser = _WidgetSafetyParser()
    try:
        parser.feed(html_snippet)
        parser.close()
    except Exception as e:
        return False, [f"Malformed HTML snippet: {e}"]
    # Deduplicate errors while preserving order
    unique = list(dict.fromkeys(parser.errors))
    return len(unique) == 0, unique


def is_pr_spam_item(item: Dict[str, Any]) -> bool:
    """Single canonical PR-spam / paid-promo / clickbait-listicle detector."""
    if not isinstance(item, dict):
        return False
    title = str(item.get("title") or "")
    source = str(item.get("publisher") or item.get("source") or item.get("meta") or item.get("domain") or "")
    url = str(item.get("url") or "")
    blob = f"{title} {source} {url}".lower()
    if any(sig in blob for sig in _PR_SPAM_SIGNATURES):
        return True
    return bool(_PR_SPAM_TITLE_RE.search(title))


def _fallback_dedupe_items(items: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    seen: set[str] = set()
    out: List[Dict[str, Any]] = []
    for item in items:
        key = str(item.get("url") or item.get("title") or "").strip().lower()
        if key and key in seen:
            continue
        if key:
            seen.add(key)
        out.append(item)
    return out


def filter_and_rank_news_items(items: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Apply the unified PR-spam filter followed by content_quality domain ranking."""
    cleaned = [it for it in (items or []) if isinstance(it, dict) and not is_pr_spam_item(it)]
    if not cleaned:
        return []
    try:
        from app.content_quality import rank_and_filter_content_items

        raw = rank_and_filter_content_items(cleaned)
        ranked = raw[0] if isinstance(raw, tuple) else raw
        return list(ranked) if isinstance(ranked, list) else cleaned
    except Exception as e:
        logger.warning("content_quality ranking failed (%s); applying deterministic fallback dedupe", e)
        return _fallback_dedupe_items(cleaned)
