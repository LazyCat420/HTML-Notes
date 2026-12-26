"""Widget-scoped news story-link selection for the JARVIS benchmark."""
from __future__ import annotations

import re
from typing import Any, Dict, List

NEWS_WIDGET_TYPES = ("data_card", "data_feed", "news", "news_card")
_EXPLICIT_NEWS_RE = re.compile(r"\bnews\b", re.I)
_NEWS_LABEL_RE = re.compile(
    r"(?:\bnews\b|\btop[\s_-]+stories\b|\bheadlines?\b|\bfront[\s_-]+page\b|\bbreaking[\s_-]+stories\b)",
    re.I,
)


def _explicit_news(widget: Dict[str, Any], wtype: str) -> bool:
    if wtype in ("news", "news_card") or "news" in wtype:
        return True
    text = f"{widget.get('id') or ''} {widget.get('title') or ''}"
    return bool(_EXPLICIT_NEWS_RE.search(text))


def _news_label(widget: Dict[str, Any]) -> bool:
    text = f"{widget.get('id') or ''} {widget.get('title') or ''}"
    return bool(_NEWS_LABEL_RE.search(text))


def news_widget_indices(widgets: List[Dict[str, Any]]) -> List[int]:
    """Indices of the widget(s) carrying the scored news response."""
    types = [str(w.get("type") or "").lower() for w in widgets]
    eligible = [i for i, t in enumerate(types) if t in NEWS_WIDGET_TYPES or "news" in t]
    explicit = [i for i in eligible if _explicit_news(widgets[i], types[i])]
    if explicit:
        return explicit
    selected = [i for i in eligible if types[i] == "data_feed" or _news_label(widgets[i])]
    if not selected and len(eligible) == 1:
        selected = eligible
    return selected


def news_story_links(widgets: List[Dict[str, Any]],
                     widget_story_links: List[List[str]]) -> List[str]:
    """Story links from selected news widget(s), never pooled across unrelated cards."""
    selected = news_widget_indices(widgets)
    return list(dict.fromkeys(
        u for i in selected if i < len(widget_story_links) for u in widget_story_links[i]))
