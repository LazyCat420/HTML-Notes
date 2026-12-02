"""Core tools aggregator (canvas, notes, apps, watches, web research, utilities)."""
from __future__ import annotations

from app.harness.registry import ToolRegistry, tool_registry
from app.harness.tools.canvas_tools import register_canvas_tools
from app.harness.tools.notes_apps_tools import register_notes_apps_tools
from app.harness.tools.research_tools import register_research_tools


def register_core_tools(registry: ToolRegistry = tool_registry) -> None:
    """Register all built-in non-hub tools on `registry` (idempotent)."""
    register_canvas_tools(registry)
    register_notes_apps_tools(registry)
    register_research_tools(registry)
