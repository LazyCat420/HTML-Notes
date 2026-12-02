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
    import re
    assert "httpx.Timeout(" in src, "no httpx.Timeout(...) found in fast_llm_json"
    assert "endpoint_timeout" in src, "the caller budget must feed httpx.Timeout"
    literals = [float(x) for x in re.findall(r"httpx\.Timeout\(\s*([0-9.]+)", src)]
    assert all(v <= 30.0 for v in literals), f"hardcoded read timeout {literals}"
    # The default when no caller budget is given must also stay sane.
    assert re.search(r"endpoint_timeout = 20\.0", src), src


def _fake_httpx(client_cls):
    """A stand-in httpx module exposing just what fast_llm_json touches."""
    import httpx as real

    class _M:
        AsyncClient = client_cls
        Timeout = real.Timeout
        HTTPError = real.HTTPError
    return _M()


# ── agent model selection: a DECLARED capability is not a measured one ───────

def test_agent_model_selection_rejects_embedding_models():
    """The gateway's /config-local advertises, verbatim on 2026-09-05:

        vllm    | nemotron35          | conversation | ['Tool Calling']
        vllm-2  | GLM-5.3-Flash-EXL3  | conversation | ['Thinking','Tool Calling']
        vllm-3  | embeddinggemma      | conversation | ['Tool Calling']

    embeddinggemma has no chat endpoint at all, so one of the three entries
    declares a capability it provably does not have. The selection loop took the
    FIRST match in dict order — it lands on nemotron today by luck, not policy.
    """
    from tests._sources import MESSAGE_SRC
    assert "_is_chat_capable_model" in MESSAGE_SRC, (
        "model selection must reject known-non-chat models rather than trusting "
        "the catalog's 'Tool Calling' claim")
    assert "PREFERRED_AGENT_PROVIDERS" in MESSAGE_SRC, (
        "the Jetson must be a declared preference, not dict-iteration order")


def test_agent_model_selection_does_not_block_the_event_loop():
    """`httpx.Client` (sync) inside the async handler stalled the whole event
    loop for up to 10s per agent turn — /config-local takes ~3s by its own
    comment, and that is serialised across every concurrent user."""
    from tests._sources import MESSAGE_SRC
    import re
    start = MESSAGE_SRC.index("target_url = LAZY_AGENT_URL")
    end = MESSAGE_SRC.index("payload = {", start)
    region = MESSAGE_SRC[start:end]
    assert not re.search(r"with httpx\.Client\(", region), (
        "blocking httpx.Client is back in the agent payload build")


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


@pytest.mark.asyncio
async def test_router_uses_the_short_budget(patch_server):
    """route_with_llm is the tier-2 classify call; it must not inherit 20s."""
    assert cfg.ROUTER_ENDPOINT_TIMEOUT_S <= 8.0
    seen = {}

    class _Client:
        def __init__(self, *a, **kw):
            seen["timeout"] = kw.get("timeout")
        async def __aenter__(self): return self
        async def __aexit__(self, *a): return False
        async def get(self, url, **kw):
            return _R(200, {"data": [{"id": "nemotron35"}]})
        async def post(self, url, json=None, **kw):
            return _R(200, {"choices": [{"message": {"content": '{"defer": true}'}}]})

    class _R:
        def __init__(self, code, body): self.status_code, self._b = code, body
        def json(self): return self._b

    patch_server("httpx", _fake_httpx(_Client))
    await m.route_with_llm("what time is it in tokyo", "")
    assert seen["timeout"].read == cfg.ROUTER_ENDPOINT_TIMEOUT_S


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
