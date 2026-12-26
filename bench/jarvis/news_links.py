"""Widget-scoped news story-link selection for the JARVIS benchmark."""
from __future__ import annotations

from typing import Any, Dict, List

NEWS_WIDGET_TYPES = ("data_card", "data_feed", "news", "news_card")


def news_story_links(widgets: List[Dict[str, Any]],
                     widget_story_links: List[List[str]]) -> List[str]:
    """Story links from selected news widget(s), never pooled across unrelated cards."""
    types = [str(w.get("type") or "").lower() for w in widgets]
    eligible = [i for i, t in enumerate(types) if t in NEWS_WIDGET_TYPES or "news" in t]
    selected = [i for i in eligible if types[i] in ("data_feed", "news", "news_card")
                or "news" in types[i]
                or "news" in f"{widgets[i].get('id') or ''} {widgets[i].get('title') or ''}".lower()]
    if not selected and len(eligible) == 1:
        selected = eligible
    return list(dict.fromkeys(
        u for i in selected if i < len(widget_story_links) for u in widget_story_links[i]))
