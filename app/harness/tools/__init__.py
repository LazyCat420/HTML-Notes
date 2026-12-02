"""Tool registration entrypoint for html-notes's in-repo harness."""
from __future__ import annotations

from app.harness.registry import ToolRegistry, tool_registry


def register_all_tools(registry: ToolRegistry = tool_registry) -> ToolRegistry:
    """Register all core and central-hub tools on `registry` (idempotent)."""
    from app.harness.tools.core_tools import register_core_tools

    register_core_tools(registry)

    # Phase 2 central-hub tool modules (imported when present)
    for mod_name, fn_name in (
        ("app.harness.tools.trading_tools", "register_trading_tools"),
        ("app.harness.tools.wallgarden_tools", "register_wallgarden_tools"),
        ("app.harness.tools.music_tools", "register_music_tools"),
    ):
        try:
            mod = __import__(mod_name, fromlist=[fn_name])
            getattr(mod, fn_name)(registry)
        except ImportError:
            pass
    return registry
