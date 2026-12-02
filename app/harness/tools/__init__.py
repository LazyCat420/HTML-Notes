"""Tool registration entrypoint for html-notes's in-repo harness."""
from __future__ import annotations

from app.harness.registry import ToolRegistry, tool_registry


def register_all_tools(registry: ToolRegistry = tool_registry) -> ToolRegistry:
    """Register all core and central-hub tools on `registry` (idempotent)."""
    from app.harness.tools.core_tools import register_core_tools
    from app.harness.tools.music_tools import register_music_tools
    from app.harness.tools.trading_tools import register_trading_tools
    from app.harness.tools.wallgarden_tools import register_wallgarden_tools

    register_core_tools(registry)
    register_trading_tools(registry)
    register_wallgarden_tools(registry)
    register_music_tools(registry)
    return registry
