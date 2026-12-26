"""The model picker in the UI — what it offers, and what it selects by default.

/models filters non-chat models (e.g. embeddinggemma) and orders providers by
PREFERRED_AGENT_PROVIDERS (vllm-2, vllm-4, vllm-5, vllm). The browser trusts
that server-ranked order instead of hardcoding a legacy Jetson override.
"""
import pathlib

import pytest

from app import main as m

JS = (pathlib.Path(__file__).resolve().parent.parent
      / "app" / "static" / "index.js").read_text()


def test_client_default_provider_lets_server_choose():
    """When the dropdown has no selection, client delegates provider selection to server."""
    assert 'let provider = "vllm-2"' not in JS
    assert 'let provider = "vllm"' not in JS
    assert 'let provider = "";' in JS
    assert 'provider: provider || null,' in JS


def test_model_dropdown_trusts_server_provider_order():
    """fetchModels defaults to option 0 (Auto) instead of overriding with a legacy 'vllm' pin."""
    start = JS.index("async function fetchModels()")
    body = JS[start:start + 2600]
    assert 'value: ""' in body and "Auto (Fastest Local)" in body
    assert 'elements.modelSelect.options[0].selected = true;' in body
    assert 'val.provider === "vllm"' not in body


def test_model_picker_defaults_to_auto_fastest_local():
    """Default browser turn omits explicit model pin so server hedging runs automatically."""
    start = JS.index("async function fetchModels()")
    body = JS[start:start + 2600]
    assert 'value: ""' in body and "Auto (Fastest Local)" in body
    assert "elements.modelSelect.options[0].value" not in JS[JS.index("let provider ="):JS.index("let provider =") + 500]


def test_models_endpoint_hides_models_that_cannot_chat():
    """A model the user cannot successfully pick must not be in the list."""
    from tests._sources import HARNESS_GATEWAY_SRC
    start = HARNESS_GATEWAY_SRC.index("def _parse_config_models(")
    body = HARNESS_GATEWAY_SRC[start:start + 1200]
    assert "is_chat_capable_model" in body, (
        "/models still offers embedding models as selectable chat models")


@pytest.mark.asyncio
async def test_models_endpoint_filters_embeddinggemma(monkeypatch):
    """Drive the endpoint against the catalog shape the gateway returns."""
    import json
    import respx
    import app.routes.message as msg
    from app.config import LAZY_AGENT_URL

    catalog = {"textToText": {"models": {
        "vllm": [{"name": "nemotron35", "label": "nemotron35"}],
        "vllm-2": [{"name": "GLM-5.3-Flash-EXL3", "label": "GLM-5.3-Flash-EXL3"}],
        "vllm-3": [{"name": "embeddinggemma", "label": "embeddinggemma"}],
    }}}

    with respx.mock(assert_all_mocked=False) as mock:
        mock.get(f"{LAZY_AGENT_URL}/config?includeLocal=true").respond(200, json=catalog)
        resp = await msg.get_models()

    names = [m_["model"] for m_ in json.loads(resp.body)["models"]]
    assert "embeddinggemma" not in names, f"embedding model still offered: {names}"
    assert "nemotron35" in names
    assert names == ["GLM-5.3-Flash-EXL3", "nemotron35"], names
