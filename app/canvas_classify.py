"""Stdlib-only canvas widget type classification shared by server and bench.

Precedence is authoritative: stamped ``data-widget-type`` first, then container
class tokens, then legacy Alpine ``x-data`` component markers. Unknown nodes
classify as ``custom``.
"""
from __future__ import annotations

from typing import Dict, Iterable, List, Optional, Union

CANVAS_CLASS_TYPE: Dict[str, str] = {
    "map-widget": "map", "weather-widget": "weather", "data-card": "data_card",
    "image-widget": "image", "products-widget": "products", "chart-widget": "chart",
    "scoreboard": "scoreboard",
    "crypto-card": "crypto_card", "wallet-graph-widget": "wallet_graph",
    "app-grid-widget": "app_grid",
    "action-confirm-widget": "action_confirm",
}

CANVAS_XDATA_TYPE: Dict[str, str] = {
    "checklistWidget": "checklist", "clockWidget": "clock", "notesWidget": "notes",
    "musicPlayerWidget": "mini_music_player", "youtubePlayerWidget": "youtube_player",
    "stockCardWidget": "stock_card", "converterWidget": "converter",
    "cryptoCardWidget": "crypto_card",
    "reminderWidget": "reminder", "settingsWidget": "settings",
    "appGridWidget": "app_grid",
    "actionConfirmWidget": "action_confirm",
}


def normalize_canvas_classes(classes: Optional[Union[str, Iterable[str]]]) -> List[str]:
    """Normalize a class attribute string or token iterable into lowercase names."""
    if not classes:
        return []
    raw = classes.split() if isinstance(classes, str) else list(classes)
    return [token for token in (str(item).strip().lower() for item in raw) if token]


def classify_canvas_widget(
    stamped_type: Optional[str] = None,
    classes: Optional[Union[str, Iterable[str]]] = None,
    xdata: Optional[str] = None,
) -> str:
    """Classify one canvas node as stamped type, class token, x-data marker or custom."""
    stamped = str(stamped_type or "").strip()
    if stamped:
        return stamped
    for cls in normalize_canvas_classes(classes):
        mapped = CANVAS_CLASS_TYPE.get(cls)
        if mapped:
            return mapped
    xdata_text = str(xdata or "").lower()
    for marker, widget_type in CANVAS_XDATA_TYPE.items():
        if marker.lower() in xdata_text:
            return widget_type
    return "custom"
