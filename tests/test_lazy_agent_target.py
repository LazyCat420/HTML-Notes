"""All agent traffic must target lazy-agent-service, never prism (2026-10-15).

These tests exercise the real code paths (the health check and the /models
route) over respx, so they fail if anything points back at :7777.
"""
import os

import httpx
import pytest
import respx

os.environ.setdefault("DATABASE_URL", "data/test_lazy_agent_target.db")

import app.main as m
from app import main as main_mod
from app.config import LAZY_AGENT_URL
from app.routes import message as message_route


def test_no_prism_url_remains():
    from app import config
    assert not hasattr(config, "PRISM_URL"), "PRISM_URL must be gone from config"


@respx.mock
@pytest.mark.asyncio
async def test_agent_dependency_status_targets_lazy_agent():
    route = respx.get(f"{LAZY_AGENT_URL}/vllm-shim/canary").respond(
        200, json={"ok": True, "healthy_generation_boxes": 2}
    )
    status = await m._agent_dependency_status()
    assert status["ok"] is True
    assert status["gateway"] == LAZY_AGENT_URL
    assert status["shim"].startswith(f"{LAZY_AGENT_URL}/vllm-shim/")
    assert route.called
    # Attribution: the gateway must see html-notes-client/admin, not default/anonymous.
    headers = route.calls.last.request.headers
    assert headers["x-project"] == m.AGENT_PROJECT
    assert headers["x-username"] == m.AGENT_USERNAME


@respx.mock
@pytest.mark.asyncio
async def test_agent_dependency_status_reports_unreachable_gateway(patch_server):
    patch_server("VLLM_ENDPOINTS", [])
    respx.get(f"{LAZY_AGENT_URL}/vllm-shim/canary").respond(status_code=503)
    status = await m._agent_dependency_status()
    assert status["ok"] is False
    assert "error" in status


@respx.mock
@pytest.mark.asyncio
async def test_models_route_fetches_config_from_lazy_agent():
    route = respx.get(f"{LAZY_AGENT_URL}/config?includeLocal=true").respond(
        200, json={"textToText": {"models": {"vllm-2": [{"name": "DeepSeek-V4.1-Flash-1017"}]}}}
    )
    await message_route.get_models()
    assert route.called
    headers = route.calls.last.request.headers
    assert headers["x-project"] == m.AGENT_PROJECT
    assert headers["x-username"] == m.AGENT_USERNAME


def test_agent_turn_targets_lazy_agent_only():
    """The turn handler and LLM gateway must never reference Prism."""
    from tests._sources import HARNESS_GATEWAY_SRC, MESSAGE_SRC
    assert "PRISM_URL" not in MESSAGE_SRC
    assert "PRISM_URL" not in HARNESS_GATEWAY_SRC
    assert "LAZY_AGENT_URL" in HARNESS_GATEWAY_SRC
    assert "use_lazy_agent" not in MESSAGE_SRC
