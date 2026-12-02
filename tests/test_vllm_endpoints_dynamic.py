"""Regression tests for TCK-1032: dynamic local endpoints and /v1/models resolution."""
import json
import httpx
import pytest
import respx
from fastapi.testclient import TestClient

from app import main as m
from app.harness import llm_gateway as gw


@pytest.mark.asyncio
async def test_fast_llm_json_uses_only_configured_endpoints_never_30(patch_server):
    seen_urls: list[str] = []
    patch_server("VLLM_ENDPOINTS", ["http://10.0.0.37:8888", "http://10.0.0.131:8888"])
    patch_server("VLLM_URL", "http://10.0.0.37:8888")
    patch_server("_ENDPOINT_LAST_FAILURE", {})
    patch_server("_fast_model", {})

    class _Resp:
        def __init__(self, code, data):
            self.status_code = code
            self._data = data

        def json(self):
            return self._data

    class _Client:
        def __init__(self, *a, **kw):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def get(self, url, **kw):
            seen_urls.append(url)
            if "5591" in url or "10.0.0.37" in url:
                return _Resp(503, {})
            return _Resp(200, {"data": [{"id": "deepseek-local-v3"}]})

        async def post(self, url, json=None, **kw):
            seen_urls.append(url)
            assert json["model"] == "deepseek-local-v3"
            return _Resp(200, {"choices": [{"message": {"content": '{"answer":"ok"}'}}]})

    patch_server("httpx", type("_H", (), {
        "AsyncClient": _Client,
        "Timeout": httpx.Timeout,
        "HTTPError": httpx.HTTPError,
    })())

    out = await m.fast_llm_json("return json", max_tokens=100)
    assert out == {"answer": "ok"}
    assert all("10.0.0.30" not in u for u in seen_urls), seen_urls
    assert any("10.0.0.131:8888/v1/models" in u for u in seen_urls), seen_urls


def test_send_message_resolves_dynamic_v1_models_via_shim_and_fallback(patch_server):
    gw._MODEL_CACHE.clear()
    gw._ENDPOINT_LAST_FAILURE.clear()
    patch_server("VLLM_ENDPOINTS", ["http://10.0.0.131:8888"])

    sse_chunk = json.dumps({
        "choices": [{"delta": {"content": "Push-up tracker ready."}, "finish_reason": None}]
    })
    sse_stop = json.dumps({
        "choices": [{"delta": {}, "finish_reason": "stop"}]
    })
    with respx.mock(assert_all_mocked=False) as mock:
        mock.get(f"{m.LAZY_AGENT_URL}/vllm-shim/qwen/v1/models").respond(503, json={})
        mock.get("http://10.0.0.131:8888/v1/models").respond(
            200, json={"data": [{"id": "qwen3-coder-32b"}]}
        )
        chat_route = mock.post("http://10.0.0.131:8888/v1/chat/completions").respond(
            200,
            headers={"content-type": "text/event-stream"},
            text=f"data: {sse_chunk}\n\ndata: {sse_stop}\n\ndata: [DONE]\n\n",
        )
        res = TestClient(m.app).post(
            "/session/message",
            json={"session_id": "sess-dyn-v1", "message": "build me a custom widget that counts pushups"},
        )
    assert res.status_code == 200
    assert chat_route.called
    sent_payload = json.loads(chat_route.calls[0].request.content.decode("utf-8"))
    assert sent_payload["model"] == "qwen3-coder-32b"


def test_send_message_returns_error_sse_when_no_local_vllm_model_available(patch_server):
    gw._MODEL_CACHE.clear()
    gw._ENDPOINT_LAST_FAILURE.clear()
    patch_server("VLLM_ENDPOINTS", ["http://10.0.0.131:8888"])

    with respx.mock(assert_all_mocked=False) as mock:
        mock.get(f"{m.LAZY_AGENT_URL}/vllm-shim/qwen/v1/models").respond(503, json={})
        mock.get("http://10.0.0.131:8888/v1/models").respond(503, json={})

        res = TestClient(m.app).post(
            "/session/message",
            json={"session_id": "sess-dyn-down", "message": "build me a custom widget that counts pushups"},
        )
    assert res.status_code == 200
    assert '"type": "error"' in res.text
    assert "nemotron35" not in res.text


def test_malformed_vllm_endpoint_providers_falls_back_to_defaults():
    from app.config import _DEFAULT_VLLM_ENDPOINT_PROVIDERS, _parse_vllm_endpoint_providers

    assert _parse_vllm_endpoint_providers("{bad json") == _DEFAULT_VLLM_ENDPOINT_PROVIDERS
    assert _parse_vllm_endpoint_providers('["not", "a", "dict"]') == _DEFAULT_VLLM_ENDPOINT_PROVIDERS
    assert _parse_vllm_endpoint_providers('{"http://10.0.0.88:8000": "vllm-8"}')["http://10.0.0.88:8000"] == "vllm-8"
