"""Widget-scoped news story-link selection for the JARVIS benchmark."""
from __future__ import annotations

import re
from typing import Any, Dict, List

NEWS_WIDGET_TYPES = ("data_card", "data_feed", "news", "news_card")
_NEWS_LABEL_RE = re.compile(
    r"(?:\bnews\b|\btop\s+stories\b|\bheadlines?\b|\bfront\s+page\b|\bbreaking\s+stories\b)",
    re.I,
)


def _normalized_label(widget: Dict[str, Any]) -> str:
    raw = f"{widget.get('id') or ''} {widget.get('title') or ''}"
    return re.sub(r"[_-]+", " ", raw)


def _news_label(widget: Dict[str, Any]) -> bool:
    return bool(_NEWS_LABEL_RE.search(_normalized_label(widget)))


def news_widget_indices(widgets: List[Dict[str, Any]]) -> List[int]:
    """Indices of the widget(s) carrying the scored news response."""
    types = [str(w.get("type") or "").lower() for w in widgets]
    eligible = [i for i, t in enumerate(types) if t in NEWS_WIDGET_TYPES or "news" in t]
    selected = [
        i for i in eligible
        if types[i] in ("news", "news_card")
        or "news" in types[i]
        or _news_label(widgets[i])
    ]
    if selected:
        return selected
    feeds = [i for i in eligible if types[i] == "data_feed"]
    if feeds:
        return feeds
    if len(eligible) == 1:
        return eligible
    return []


def news_story_links(widgets: List[Dict[str, Any]],
                     widget_story_links: List[List[str]]) -> List[str]:
    """Story links from selected news widget(s), never pooled across unrelated cards."""
    selected = news_widget_indices(widgets)
    return list(dict.fromkeys(
        u for i in selected if i < len(widget_story_links) for u in widget_story_links[i]))
