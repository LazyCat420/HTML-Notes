"""The shared LLM seam: reasoning control, token budget, endpoint pool.

Every server-side widget builder, the tier-2 router and the grounding pass all
funnel through `fast_llm_json`, so its per-call cost is multiplied across the
whole app. Measured against the live Jetson on 2026-09-05, on the REAL router
prompt:

    thinking ON   20.2s / 17.6s / 25.6s   -> the SAME routing decision
    thinking OFF   1.2s /  1.3s /  1.7s

and with reasoning on, a sane token budget yields NO CONTENT AT ALL — the
reasoning trace consumes the whole allowance and `content` comes back empty:

    max_tokens=550  -> completion_tokens=550,  content_len=0, finish=length
    max_tokens=4096 -> completion_tokens=4096, content_len=3498, 61.2s

That empty-content failure is why a `max(max_tokens, 4096)` floor was added,
which then made every call on every path pay for a 4096-token generation. These
guards pin the fix so neither half can quietly come back.
"""
import inspect

import pytest

from app import main as m


@pytest.fixture(autouse=True)
def _reset_endpoint_health(patch_server):
    # A model discovered against another catalog must not bypass this test's mock.
    patch_server("_fast_model", {})
    patch_server("_ENDPOINT_LAST_FAILURE", {})
    from app.harness import endpoint_health

    endpoint_health.reset()
    yield
    endpoint_health.reset()
from app import config as cfg


# ── reasoning must be off for structured-JSON calls ──────────────────────────

@pytest.mark.asyncio
async def test_fast_llm_json_disables_reasoning(patch_server):
    """The one parameter worth 15x. `enable_thinking` is the spelling this box
    honours: measured, `thinking:false`, `reasoning_effort:"low"`, `/no_think`
    and 'detailed thinking off' all left the trace ON."""
    sent = {}

    class _Client:
        def __init__(self, *a, **kw): pass
        async def __aenter__(self): return self
        async def __aexit__(self, *a): return False
        async def get(self, url, **kw):
            return _Resp(200, {"data": [{"id": "nemotron35"}]})
        async def post(self, url, json=None, **kw):
            sent.update(json or {})
            return _Resp(200, {"choices": [{"message": {"content": '{"ok": 1}'}}]})

    class _Resp:
        def __init__(self, code, body): self.status_code, self._b = code, body
        def json(self): return self._b

    patch_server("httpx", _fake_httpx(_Client))
    out = await m.fast_llm_json("give me json", max_tokens=200)
    assert out == {"ok": 1}
    kwargs = sent.get("chat_template_kwargs") or {}
    assert kwargs.get("enable_thinking") is False, (
        f"fast_llm_json must disable reasoning; payload carried {sent!r}")


@pytest.mark.asyncio
async def test_caller_token_budget_is_honoured(patch_server):
    """A `max(max_tokens, 4096)` floor silently overrode every caller — the
    router asks for 550, the vision gate for 120. With reasoning off, the small
    budget is enough, and the floor only buys a slower generation."""
    sent = {}

    class _Client:
        def __init__(self, *a, **kw): pass
        async def __aenter__(self): return self
        async def __aexit__(self, *a): return False
        async def get(self, url, **kw):
            return _R(200, {"data": [{"id": "nemotron35"}]})
        async def post(self, url, json=None, **kw):
            sent.update(json or {})
            return _R(200, {"choices": [{"message": {"content": '{"ok": 1}'}}]})

    class _R:
        def __init__(self, code, body): self.status_code, self._b = code, body
        def json(self): return self._b

    patch_server("httpx", _fake_httpx(_Client))
    await m.fast_llm_json("x", max_tokens=550)
    assert sent.get("max_tokens") == 550, (
        f"caller asked for 550, payload sent {sent.get('max_tokens')!r}")


# ── the endpoint pool must not contain a box that cannot chat ────────────────

def test_chat_pool_excludes_the_embedding_port(monkeypatch):
    """8001 serves embeddinggemma and has NO chat endpoint —
    /v1/chat/completions returns 404. HTML-Notes uses no embeddings at all."""
    pool = " ".join(cfg.VLLM_ENDPOINTS)
    assert "8001" not in pool, (
        f"the embeddings port is still in the CHAT pool: {cfg.VLLM_ENDPOINTS}")
    resolved = m._configured_vllm_urls()
    assert resolved, "configured vLLM pool must not be empty"
    assert not any("8001" in u for u in resolved), (
        f"_configured_vllm_urls still includes embeddings port: {resolved}")
    assert any("10.0.0.30" in u for u in resolved), (
        f"the healthy Jetson chat box must be in the pool: {resolved}")

    monkeypatch.setattr(m, "VLLM_URL", "http://10.0.0.37:8000")
    overridden = m._configured_vllm_urls()
    assert overridden[0] == "http://10.0.0.37:8000", (
        f"overridden VLLM_URL should lead _configured_vllm_urls(): {overridden}")

    monkeypatch.setenv("VLLM_URL", m._DEFAULT_VLLM_URL)
    monkeypatch.setattr(m, "VLLM_URL", m._DEFAULT_VLLM_URL)
    monkeypatch.setattr(m, "VLLM_ENDPOINTS", ["http://10.0.0.37:8000", m._DEFAULT_VLLM_URL])
    explicit_default = m._configured_vllm_urls()
    assert explicit_default[0] == m._DEFAULT_VLLM_URL, explicit_default


def test_vllm_endpoints_default_to_internal_cluster_boxes():
    """VLLM_URL and VLLM_ENDPOINTS default to internal local instances, including
    the Jetson .30 chat box (nemotron35) as a fallback when the cluster boxes time out."""
    assert "10.0.0.30" not in cfg.VLLM_URL, cfg.VLLM_URL
    assert cfg.VLLM_ENDPOINTS, "VLLM_ENDPOINTS must not be empty"
    assert cfg.VLLM_ENDPOINTS[0] == cfg.VLLM_URL
    assert any("10.0.0.30" in u for u in cfg.VLLM_ENDPOINTS), cfg.VLLM_ENDPOINTS
    assert any("10.0.0.141" in u for u in cfg.VLLM_ENDPOINTS)


def test_read_timeout_is_bounded():
    """A 90s read timeout across a 3-endpoint rotation is 270s of dead air. With
    reasoning off the p95 is under 2s; 90s only gives a hung box more rope. This
    is exactly how one measured turn reached 201s. The timeout is now the
    caller's budget, defaulting to 20s — no literal 90 anywhere."""
    src = inspect.getsource(m.fast_llm_json)
    attempt_src = inspect.getsource(m._fast_llm_json_one)
    import re
    assert "httpx.Timeout(" in attempt_src, "no httpx.Timeout(...) found in fast_llm_json helper"
    assert "endpoint_timeout" in attempt_src, "the caller budget must feed httpx.Timeout"
    literals = [float(x) for x in re.findall(r"httpx\.Timeout\(\s*([0-9.]+)", attempt_src)]
    assert all(v <= 30.0 for v in literals), f"hardcoded read timeout {literals}"
    # The default when no caller budget is given must also stay sane.
    assert re.search(r"endpoint_timeout = 20\.0", src), src


def _fake_httpx(client_cls):
    """A stand-in httpx module exposing just what fast_llm_json touches."""
    import httpx as real

    class Client(client_cls):
        async def aclose(self):
            pass

    class _M:
        AsyncClient = Client
        Timeout = real.Timeout
        HTTPError = real.HTTPError
    return _M()


# ── agent model selection: a DECLARED capability is not a measured one ───────

def test_agent_model_selection_rejects_embedding_models():
    """LLMGateway must filter non-chat embedding models from both /models and discovery."""
    from tests._sources import HARNESS_GATEWAY_SRC
    assert "is_chat_capable_model" in HARNESS_GATEWAY_SRC
    assert "embedding" in HARNESS_GATEWAY_SRC


def test_agent_model_selection_does_not_block_the_event_loop():
    """The in-repo LLM gateway must use async httpx.AsyncClient, never sync httpx.Client."""
    from tests._sources import HARNESS_GATEWAY_SRC
    import re
    assert not re.search(r"httpx\.Client\(", HARNESS_GATEWAY_SRC), (
        "blocking httpx.Client appeared in LLMGateway")


def test_embeddinggemma_is_not_chat_capable():
    """The predicate itself, not just its call site."""
    assert m._is_chat_capable_model("embeddinggemma") is False
    assert m._is_chat_capable_model("embeddinggemma-300m") is False
    assert m._is_chat_capable_model("text-embedding-3-small") is False
    assert m._is_chat_capable_model("nemotron35") is True
    assert m._is_chat_capable_model("GLM-5.3-Flash-EXL3") is True


# ── the healthcheck must not search at all ───────────────────────────────────

@pytest.mark.asyncio
async def test_health_reports_search_without_searching():
    """docker-compose curls /health/app every 30 s. The probe used to be a REAL
    DuckDuckGo query (cached 5 min): about 288 automated searches a day from an
    IP the engines were already bot-blocking. Health now reports the last real
    search and never queries an engine of its own."""
    import app.routes.health as h
    from app.services import search as s

    calls = {"n": 0}

    async def fake_search_ex(q, n):
        calls["n"] += 1
        return ([{"title": "t", "url": "http://x", "snippet": "s"}], False)

    real = h.web_search_ex
    h.web_search_ex = fake_search_ex
    saved = dict(s.LAST_SEARCH)
    try:
        s.LAST_SEARCH.update({"at": None, "ok": None, "engine": None})
        for _ in range(6):
            status = await h._search_health()
        assert calls["n"] == 0, f"health searched {calls['n']}x"
        assert status["ok"] is None and status["probe"] == "none"
        # After a real search, health reports its outcome, still without searching.
        s._record_search(True, "shared-web")
        status = await h._search_health()
        assert calls["n"] == 0
        assert status["ok"] is True and status["last_engine"] == "shared-web"
        # A human asking explicitly still gets one live probe.
        status = await h._search_health(force=True)
        assert calls["n"] == 1 and status["probe"] == "live"
    finally:
        h.web_search_ex = real
        s.LAST_SEARCH.update(saved)


# ── per-endpoint routing budget: a dead box must cost seconds, not a minute ──

@pytest.mark.asyncio
async def test_caller_endpoint_budget_is_honoured(patch_server):
    """fast_llm_json used a blanket 20s read across a 3-endpoint rotation, so a
    dead trio cost 60s BEFORE the agent fallback started. The caller's budget
    must reach httpx.Timeout."""
    seen = {}

    class _Client:
        def __init__(self, *a, **kw):
            seen["timeout"] = kw.get("timeout")
        async def __aenter__(self): return self
        async def __aexit__(self, *a): return False
        async def get(self, url, **kw):
            return _R(200, {"data": [{"id": "nemotron35"}]})
        async def post(self, url, json=None, **kw):
            return _R(200, {"choices": [{"message": {"content": '{"ok": 1}'}}]})

    class _R:
        def __init__(self, code, body): self.status_code, self._b = code, body
        def json(self): return self._b

    patch_server("httpx", _fake_httpx(_Client))
    await m.fast_llm_json("x", max_tokens=64, endpoint_timeout=5.0)
    t = seen.get("timeout")
    assert t is not None, "fast_llm_json must build httpx.Timeout from the caller budget"
    assert t.read == 5.0, f"read budget {t.read!r} ignored endpoint_timeout=5.0"


# ── /v1/models discovery must not pick a non-chat entry ──────────────────────

@pytest.mark.asyncio
async def test_model_discovery_skips_non_chat_entries(patch_server):
    """The catalog listed embeddinggemma FIRST on one box; data[0] then went to
    /v1/chat/completions and 404'd on every routing call."""
    posted = {}

    class _Client:
        def __init__(self, *a, **kw): pass
        async def __aenter__(self): return self
        async def __aexit__(self, *a): return False
        async def get(self, url, **kw):
            return _R(200, {"data": [{"id": "embeddinggemma"},
                                    {"id": "nemotron35"}]})
        async def post(self, url, json=None, **kw):
            posted["model"] = (json or {}).get("model")
            return _R(200, {"choices": [{"message": {"content": '{"ok": 1}'}}]})

    class _R:
        def __init__(self, code, body): self.status_code, self._b = code, body
        def json(self): return self._b

    patch_server("httpx", _fake_httpx(_Client))
    out = await m.fast_llm_json("x", max_tokens=64, endpoint_timeout=5.0)
    assert out == {"ok": 1}
    assert posted["model"] == "nemotron35", posted


# ── fast_llm_json candidate ordering: Qwen4 default, A/B, override, 503 ──────

def _recording_client(attempts, fail_tag=None):
    class _Resp:
        def __init__(self, code, body): self.status_code, self._b = code, body
        def json(self): return self._b

    class _Client:
        def __init__(self, *a, **kw): pass
        async def __aenter__(self): return self
        async def __aexit__(self, *a): return False
        async def get(self, url, **kw):
            attempts.append(url)
            if fail_tag and fail_tag in url:
                return _Resp(503, {})
            return _Resp(200, {"data": [{"id": "nemotron35"}]})
        async def post(self, url, json=None, **kw):
            attempts.append(url)
            if fail_tag and fail_tag in url:
                return _Resp(503, {})
            return _Resp(200, {"choices": [{"message": {"content": '{"ok": 1}'}}]})

    return _Client


@pytest.mark.asyncio
async def test_default_env_tries_qwen4_before_shim(patch_server, monkeypatch):
    attempts = []
    monkeypatch.delenv("VLLM_URL", raising=False)
    monkeypatch.setattr(m, "VLLM_URL", m._DEFAULT_VLLM_URL)
    monkeypatch.setattr(m, "LAZY_AGENT_URL", "http://10.0.0.16:5591")
    monkeypatch.setattr(m, "VLLM_SHIM_PATH", "/vllm-shim/qwen")
    monkeypatch.delenv("FAST_LLM_PREFER", raising=False)
    patch_server("VLLM_ENDPOINTS", [m._DEFAULT_VLLM_URL, "http://10.0.0.37:8888",
                                    "http://10.0.0.131:8888", "http://10.0.0.30:8000"])
    patch_server("_ENDPOINT_LAST_FAILURE", {})
    patch_server("_fast_model", {})
    patch_server("httpx", _fake_httpx(_recording_client(attempts)))

    ordered = m._ordered_fast_llm_urls()
    assert ordered[0] == "http://10.0.0.30:8000", ordered
    assert ordered[1].endswith("/vllm-shim/qwen"), ordered
    assert m._DEFAULT_VLLM_URL in ordered, ordered
    assert ordered.index(m._DEFAULT_VLLM_URL) < ordered.index("http://10.0.0.37:8888"), ordered
    out = await m.fast_llm_json("x", max_tokens=64, endpoint_timeout=5.0)
    assert out == {"ok": 1}
    assert attempts[0].startswith("http://10.0.0.30:8000"), attempts


@pytest.mark.asyncio
async def test_qwen_absent_from_configured_pool_is_never_called(patch_server, monkeypatch):
    attempts = []
    qwen = "http://10.0.0.30:8000"
    monkeypatch.setenv("VLLM_URL", m._DEFAULT_VLLM_URL)
    monkeypatch.setattr(m, "VLLM_URL", m._DEFAULT_VLLM_URL)
    monkeypatch.setattr(m, "LAZY_AGENT_URL", "http://10.0.0.16:5591")
    monkeypatch.setattr(m, "VLLM_SHIM_PATH", "/vllm-shim/qwen")
    monkeypatch.delenv("FAST_LLM_PREFER", raising=False)
    patch_server("VLLM_ENDPOINTS", [m._DEFAULT_VLLM_URL, "http://10.0.0.37:8888",
                                    "http://10.0.0.131:8888"])
    patch_server("_ENDPOINT_LAST_FAILURE", {})
    patch_server("_fast_model", {})
    patch_server("httpx", _fake_httpx(_recording_client(attempts)))

    ordered = m._ordered_fast_llm_urls()
    assert qwen not in ordered, ordered
    assert m._DEFAULT_VLLM_URL in ordered, ordered
    assert "http://10.0.0.37:8888" in ordered, ordered
    assert "http://10.0.0.131:8888" in ordered, ordered
    out = await m.fast_llm_json("x", max_tokens=64, endpoint_timeout=5.0)
    assert out == {"ok": 1}
    assert all("10.0.0.30" not in a for a in attempts), attempts


@pytest.mark.asyncio
async def test_fast_llm_prefer_deepseek_keeps_configured_fallbacks(patch_server, monkeypatch):
    attempts = []
    monkeypatch.delenv("VLLM_URL", raising=False)
    monkeypatch.setattr(m, "VLLM_URL", m._DEFAULT_VLLM_URL)
    monkeypatch.setenv("FAST_LLM_PREFER", "deepseek")
    monkeypatch.setattr(m, "LAZY_AGENT_URL", "http://10.0.0.16:5591")
    monkeypatch.setattr(m, "VLLM_SHIM_PATH", "/vllm-shim/qwen")
    patch_server("VLLM_ENDPOINTS", [m._DEFAULT_VLLM_URL, "http://10.0.0.37:8888",
                                    "http://10.0.0.131:8888", "http://10.0.0.30:8000"])
    patch_server("_ENDPOINT_LAST_FAILURE", {})
    patch_server("_fast_model", {})
    patch_server("httpx", _fake_httpx(_recording_client(attempts)))

    ordered = m._ordered_fast_llm_urls()
    assert ordered[:2] == ["http://10.0.0.37:8888", "http://10.0.0.131:8888"], ordered
    assert ordered[2].endswith("/vllm-shim/qwen"), ordered
    assert ordered[3] == "http://10.0.0.30:8000", ordered
    assert ordered[4] == m._DEFAULT_VLLM_URL, ordered
    out = await m.fast_llm_json("x", max_tokens=64, endpoint_timeout=5.0)
    assert out == {"ok": 1}
    assert attempts[0].startswith("http://10.0.0.37:8888"), attempts


@pytest.mark.asyncio
async def test_custom_vllm_pool_keeps_only_configured_fallbacks(patch_server, monkeypatch):
    attempts = []
    custom = "http://10.0.0.99:8000"
    other = "http://10.0.0.37:8888"
    monkeypatch.setenv("VLLM_URL", custom)
    monkeypatch.setattr(m, "VLLM_URL", custom)
    monkeypatch.setattr(m, "LAZY_AGENT_URL", "http://10.0.0.16:5591")
    monkeypatch.delenv("FAST_LLM_PREFER", raising=False)
    patch_server("VLLM_URL", custom)
    patch_server("VLLM_ENDPOINTS", [custom, other])
    patch_server("_ENDPOINT_LAST_FAILURE", {})
    patch_server("_fast_model", {})
    patch_server("httpx", _fake_httpx(_recording_client(attempts)))

    ordered = m._ordered_fast_llm_urls()
    assert ordered == [custom, other], ordered
    out = await m.fast_llm_json("x", max_tokens=64, endpoint_timeout=5.0)
    assert out == {"ok": 1}
    assert attempts[0].startswith(custom), attempts


@pytest.mark.asyncio
async def test_custom_vllm_url_still_leads_candidates(patch_server, monkeypatch):
    attempts = []
    custom = "http://10.0.0.99:8000"
    monkeypatch.setenv("VLLM_URL", custom)
    monkeypatch.setattr(m, "VLLM_URL", custom)
    monkeypatch.setattr(m, "LAZY_AGENT_URL", "http://10.0.0.16:5591")
    monkeypatch.delenv("FAST_LLM_PREFER", raising=False)
    patch_server("VLLM_ENDPOINTS", [custom, m._DEFAULT_VLLM_URL, "http://10.0.0.30:8000"])
    patch_server("_ENDPOINT_LAST_FAILURE", {})
    patch_server("_fast_model", {})
    patch_server("httpx", _fake_httpx(_recording_client(attempts)))

    out = await m.fast_llm_json("x", max_tokens=64, endpoint_timeout=5.0)
    assert out == {"ok": 1}
    assert attempts[0].startswith(custom), attempts


@pytest.mark.asyncio
async def test_http_503_marks_endpoint_failed_for_demotion(patch_server, monkeypatch):
    import time
    attempts = []
    qwen = "http://10.0.0.30:8000"
    monkeypatch.setenv("VLLM_URL", m._DEFAULT_VLLM_URL)
    monkeypatch.setattr(m, "VLLM_URL", m._DEFAULT_VLLM_URL)
    monkeypatch.setattr(m, "LAZY_AGENT_URL", "http://10.0.0.16:5591")
    monkeypatch.setattr(m, "VLLM_SHIM_PATH", "/vllm-shim/qwen")
    monkeypatch.delenv("FAST_LLM_PREFER", raising=False)
    patch_server("VLLM_ENDPOINTS", [m._DEFAULT_VLLM_URL, "http://10.0.0.37:8888", qwen])
    failures = {}
    patch_server("_ENDPOINT_LAST_FAILURE", failures)
    patch_server("_fast_model", {})
    patch_server("httpx", _fake_httpx(_recording_client(attempts, fail_tag="10.0.0.30")))

    out = await m.fast_llm_json("x", max_tokens=64, endpoint_timeout=5.0)
    assert out == {"ok": 1}
    assert qwen in failures and time.time() - failures[qwen] < 5, failures
    ordered = m._ordered_fast_llm_urls()
    assert ordered[-1] == qwen, ordered


@pytest.mark.asyncio
async def test_fast_llm_prefer_shim_puts_shim_first(patch_server, monkeypatch):
    attempts = []
    monkeypatch.delenv("VLLM_URL", raising=False)
    monkeypatch.setattr(m, "VLLM_URL", m._DEFAULT_VLLM_URL)
    monkeypatch.setenv("FAST_LLM_PREFER", "shim")
    monkeypatch.setattr(m, "LAZY_AGENT_URL", "http://10.0.0.16:5591")
    monkeypatch.setattr(m, "VLLM_SHIM_PATH", "/vllm-shim/qwen")
    patch_server("VLLM_ENDPOINTS", [m._DEFAULT_VLLM_URL, "http://10.0.0.30:8000"])
    patch_server("_ENDPOINT_LAST_FAILURE", {})
    patch_server("_fast_model", {})
    patch_server("httpx", _fake_httpx(_recording_client(attempts)))

    out = await m.fast_llm_json("x", max_tokens=64, endpoint_timeout=5.0)
    assert out == {"ok": 1}
    assert attempts[0].startswith("http://10.0.0.16:5591/vllm-shim/qwen"), attempts


_COMPLETE_RECIPE = (
    "## Ingredients\n- 2 cups flour\n- 1 cup water\n\n"
    "## Steps\n1. Mix the flour and water in a bowl.\n"
    "2. Bake at 425°F for 20 minutes."
)


@pytest.mark.asyncio
async def test_race_respects_explicit_primary_and_falls_back_sequentially(
        patch_server, monkeypatch):
    import asyncio
    custom = "http://10.0.0.99:8000"
    other = "http://10.0.0.37:8888"
    monkeypatch.setenv("VLLM_URL", custom)
    monkeypatch.setattr(m, "VLLM_URL", custom)
    monkeypatch.delenv("FAST_LLM_PREFER", raising=False)
    patch_server("VLLM_ENDPOINTS", [custom, other])
    patch_server("_ENDPOINT_LAST_FAILURE", {})
    calls = []
    active = max_active = 0

    async def fake(instruction, url, token_budget, endpoint_timeout):
        nonlocal active, max_active
        active += 1
        max_active = max(max_active, active)
        calls.append(url)
        await asyncio.sleep(0.01)
        active -= 1
        return None if url == custom else {"ok": 1}

    patch_server("_fast_llm_json_one", fake)
    out = await m.fast_llm_json("x", max_tokens=64, endpoint_timeout=5.0, race=True)
    assert out == {"ok": 1}
    assert calls == [custom, other], calls
    assert max_active == 1, "fallbacks must not race an explicit primary"


@pytest.mark.asyncio
async def test_race_excludes_cooling_endpoints_and_bounds_healthy_candidates(
        patch_server, monkeypatch):
    import asyncio
    import types
    monkeypatch.delenv("VLLM_URL", raising=False)
    monkeypatch.setattr(m, "VLLM_URL", m._DEFAULT_VLLM_URL)
    monkeypatch.setattr(m, "LAZY_AGENT_URL", "")
    monkeypatch.delenv("FAST_LLM_PREFER", raising=False)
    a, b, c = "http://10.0.0.51:8000", "http://10.0.0.52:8000", "http://10.0.0.53:8000"
    cooling = "http://10.0.0.54:8000"
    patch_server("VLLM_ENDPOINTS",
                 [a, b, c, cooling, m._DEFAULT_VLLM_URL])
    patch_server("_ENDPOINT_LAST_FAILURE", {cooling: 100.0})
    patch_server("time", types.SimpleNamespace(time=lambda: 110.0))
    calls = []
    active = max_active = 0

    async def fake(instruction, url, token_budget, endpoint_timeout):
        nonlocal active, max_active
        active += 1
        max_active = max(max_active, active)
        calls.append(url)
        await asyncio.sleep(0.01)
        active -= 1
        return {"answer": "ok"} if url == c else None

    patch_server("_fast_llm_json_one", fake)
    out = await m.fast_llm_json("x", max_tokens=64, endpoint_timeout=5.0, race=True)
    assert out == {"answer": "ok"}
    assert calls == [a, b, c], calls
    assert cooling not in calls
    assert m._DEFAULT_VLLM_URL not in calls
    assert max_active == 2, "initial race must stay bounded to two healthy endpoints"


@pytest.mark.asyncio
async def test_race_bounded_initial_winner_skips_extra_fallbacks(
        patch_server, monkeypatch):
    import asyncio
    import types
    monkeypatch.delenv("VLLM_URL", raising=False)
    monkeypatch.setattr(m, "VLLM_URL", m._DEFAULT_VLLM_URL)
    monkeypatch.setattr(m, "LAZY_AGENT_URL", "")
    monkeypatch.delenv("FAST_LLM_PREFER", raising=False)
    a, b, c = "http://10.0.0.61:8000", "http://10.0.0.62:8000", "http://10.0.0.63:8000"
    patch_server("VLLM_ENDPOINTS", [a, b, c, m._DEFAULT_VLLM_URL])
    patch_server("_ENDPOINT_LAST_FAILURE", {})
    patch_server("time", types.SimpleNamespace(time=lambda: 110.0))
    calls = []

    async def fake(instruction, url, token_budget, endpoint_timeout):
        calls.append(url)
        await asyncio.sleep(0.01)
        return {"ok": 1} if url == a else None

    patch_server("_fast_llm_json_one", fake)
    out = await m.fast_llm_json("x", max_tokens=64, endpoint_timeout=5.0, race=True)
    assert out == {"ok": 1}
    assert set(calls) == {a, b}, calls
    assert c not in calls and m._DEFAULT_VLLM_URL not in calls


@pytest.mark.asyncio
async def test_recipe_race_ignores_incomplete_result_until_valid_winner(
        patch_server, monkeypatch):
    import asyncio
    from app.recipe_text import _recipe_json_is_usable
    fast = "http://10.0.0.71:8000"
    slow = "http://10.0.0.72:8000"
    monkeypatch.delenv("VLLM_URL", raising=False)
    monkeypatch.setattr(m, "VLLM_URL", m._DEFAULT_VLLM_URL)
    monkeypatch.setattr(m, "LAZY_AGENT_URL", "")
    monkeypatch.delenv("FAST_LLM_PREFER", raising=False)
    patch_server("VLLM_ENDPOINTS", [fast, slow])
    patch_server("_ENDPOINT_LAST_FAILURE", {})
    cancelled = []

    async def fake(instruction, url, token_budget, endpoint_timeout):
        if url == fast:
            return {"answer": ""}
        try:
            await asyncio.sleep(0.02)
        except asyncio.CancelledError:
            cancelled.append(url)
            raise
        return {"answer": _COMPLETE_RECIPE}

    patch_server("_fast_llm_json_one", fake)
    out = await m.fast_llm_json(
        "x", max_tokens=64, endpoint_timeout=5.0, race=True,
        validator=_recipe_json_is_usable)
    assert out == {"answer": _COMPLETE_RECIPE}
    assert cancelled == [], "invalid early result must not cancel a valid candidate"


@pytest.mark.asyncio
async def test_race_validator_rejects_non_dict_and_all_invalid_returns_none(
        patch_server, monkeypatch):
    from app.recipe_text import _recipe_json_is_usable
    first = "http://10.0.0.73:8000"
    second = "http://10.0.0.74:8000"
    monkeypatch.delenv("VLLM_URL", raising=False)
    monkeypatch.setattr(m, "VLLM_URL", m._DEFAULT_VLLM_URL)
    monkeypatch.setattr(m, "LAZY_AGENT_URL", "")
    monkeypatch.delenv("FAST_LLM_PREFER", raising=False)
    patch_server("VLLM_ENDPOINTS", [first, second])
    patch_server("_ENDPOINT_LAST_FAILURE", {})
    calls = []

    async def fake(instruction, url, token_budget, endpoint_timeout):
        calls.append(url)
        if url == first:
            return ["not", "a", "dict"]
        return {"answer": "## Ingredients\n- flour"}

    patch_server("_fast_llm_json_one", fake)
    out = await m.fast_llm_json(
        "x", max_tokens=64, endpoint_timeout=5.0, race=True,
        validator=_recipe_json_is_usable)
    assert out is None
    assert first in calls and second in calls


def test_main_failure_cache_rebinding_resets_llm_ordering(monkeypatch):
    import time
    import app.llm as llm
    failed = "http://10.0.0.37:8888"
    monkeypatch.delenv("VLLM_URL", raising=False)
    monkeypatch.setattr(m, "VLLM_URL", m._DEFAULT_VLLM_URL)
    monkeypatch.setenv("FAST_LLM_PREFER", "deepseek")
    monkeypatch.setattr(m, "LAZY_AGENT_URL", "http://10.0.0.16:5591")
    monkeypatch.setattr(m, "VLLM_SHIM_PATH", "/vllm-shim/qwen")
    monkeypatch.setattr(m, "VLLM_ENDPOINTS", [
        m._DEFAULT_VLLM_URL, failed, "http://10.0.0.131:8888",
        "http://10.0.0.30:8000"])
    monkeypatch.setattr(llm, "_ENDPOINT_LAST_FAILURE", {failed: time.time()})
    monkeypatch.setattr(m, "_ENDPOINT_LAST_FAILURE", {})
    ordered = llm._ordered_fast_llm_urls()
    assert ordered[:2] == [failed, "http://10.0.0.131:8888"], ordered


@pytest.mark.asyncio
async def test_failure_cache_writes_use_rebound_main_cache(
        monkeypatch, patch_server):
    import app.llm as llm
    endpoint = "http://10.0.0.99:8000"
    main_cache = {}
    llm_cache = {}
    monkeypatch.setattr(m, "_ENDPOINT_LAST_FAILURE", main_cache)
    monkeypatch.setattr(llm, "_ENDPOINT_LAST_FAILURE", llm_cache)
    patch_server("_fast_model", {})
    patch_server("httpx", _fake_httpx(_recording_client([], fail_tag="10.0.0.99")))
    out = await llm._fast_llm_json_one("x", endpoint, 64, 5.0)
    assert out is None
    assert endpoint in main_cache, main_cache
    assert llm_cache == {}


@pytest.mark.asyncio
async def test_explicit_primary_decision_shared_by_ordering_and_race(
        patch_server, monkeypatch):
    """Ordering and race selection must agree on the same explicit-primary predicate.

    A configured non-default VLLM_URL with no env override counts as explicit:
    ordering leads with it and race stays sequential. Env VLLM_URL equal to the
    default is not an override.
    """
    custom = "http://10.0.0.99:8000"
    other = "http://10.0.0.37:8888"
    monkeypatch.delenv("VLLM_URL", raising=False)
    monkeypatch.setattr(m, "VLLM_URL", custom)
    monkeypatch.delenv("FAST_LLM_PREFER", raising=False)
    patch_server("VLLM_ENDPOINTS", [custom, other])
    patch_server("_ENDPOINT_LAST_FAILURE", {})
    assert m._has_explicit_primary_url() is True
    assert m._ordered_fast_llm_urls() == [custom, other]

    calls = []

    async def fake(instruction, url, token_budget, endpoint_timeout):
        calls.append(url)
        return {"ok": 1} if url != custom else None

    patch_server("_fast_llm_json_one", fake)
    out = await m.fast_llm_json("x", max_tokens=64, endpoint_timeout=5.0, race=True)
    assert out == {"ok": 1}
    assert calls == [custom, other], calls

    monkeypatch.setattr(m, "VLLM_URL", m._DEFAULT_VLLM_URL)
    monkeypatch.setenv("VLLM_URL", m._DEFAULT_VLLM_URL)
    assert m._has_explicit_primary_url() is False
