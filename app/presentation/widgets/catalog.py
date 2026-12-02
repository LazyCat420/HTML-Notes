from typing import Any, Dict, List, Optional

from app.harness.hydration import WIDGET_CATALOG, is_singleton_widget


class WidgetCatalogService:
    """Presentation helper backed by the single canonical in-repo widget catalog."""

    def get_all_widgets(self) -> List[Dict[str, Any]]:
        return list(WIDGET_CATALOG)

    def get_widget_spec(self, widget_type: str) -> Optional[Dict[str, Any]]:
        for w in WIDGET_CATALOG:
            if w.get("type") == widget_type:
                return w
        return None

    def is_singleton(self, widget_type: str) -> bool:
        return is_singleton_widget(widget_type)


widget_catalog = WidgetCatalogService()
