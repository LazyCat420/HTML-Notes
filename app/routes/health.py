from fastapi import APIRouter, Response
import sys
import app.main as main

sys.modules[__name__].__dict__.update(main.__dict__)

router = APIRouter()


@router.get("/health/model")
async def health_model():
    """Check local vLLM availability via the consolidated LAS `/vllm-shim` gateway."""
    from app.harness.llm_gateway import get_llm_gateway

    status = await get_llm_gateway().canary_status()
    if status.get("ok"):
        return {"status": "ok", "vllm": "healthy", **status}
    return {"status": "offline", **status}


async def _search_health(force: bool = False) -> dict:
    """Report web search status without firing unsolicited live queries on health polls."""
    engines = [n for n, _ in _SEARCH_ENGINES]
    if force:
        try:
            hits, engines_down = await web_search_ex("test", 3)
            result = {"ok": not engines_down, "hits": len(hits), "engines": engines, "probe": "live"}
            if engines_down:
                result["error"] = "every search backend unreachable"
        except Exception as e:
            result = {"ok": False, "error": f"probe raised: {e}", "engines": engines, "probe": "live"}
        return result
    return {
        "ok": LAST_SEARCH["ok"],
        "engines": engines,
        "probe": "none",
        "last_search_at": LAST_SEARCH["at"],
        "last_engine": LAST_SEARCH["engine"],
    }


@router.get("/health/app")
async def health_app(fresh: bool = False):
    """LIVENESS — always 200 while this process is serving (Docker healthcheck)."""
    from app.harness.tools import register_all_tools

    llm_status = await _agent_dependency_status()
    search = await _search_health(force=fresh)
    registry = register_all_tools()
    return {
        "status": "ok",
        "service": "html-notes",
        "harness": {"mode": "in-repo", "tools": len(registry.names())},
        "agent": llm_status,
        "search": search,
    }


@router.get("/health/agent")
async def health_agent(response: Response):
    """READINESS — 503 if no local vLLM gateway/endpoint is reachable."""
    from app.harness.tools import register_all_tools

    llm_status = await _agent_dependency_status()
    registry = register_all_tools()
    if not llm_status.get("ok"):
        response.status_code = 503
    return {
        "status": "ok" if llm_status.get("ok") else "unavailable",
        "harness": {"mode": "in-repo", "tools": sorted(registry.names())},
        "agent": llm_status,
    }
