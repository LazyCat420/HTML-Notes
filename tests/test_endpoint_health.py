"""Unit tests for adaptive local LLM endpoint health, load ranking, and cooldowns."""
from __future__ import annotations

import pytest

from app.harness import endpoint_health, hedging


@pytest.fixture(autouse=True)
def _clean_health():
    endpoint_health.reset()
    yield
    endpoint_health.reset()


def test_rank_preserves_order_when_neutral():
    bases = [
        "http://10.0.0.16:5591/vllm-shim/qwen",
        "http://10.0.0.37:8888",
        "http://10.0.0.30:8000",
    ]
    assert endpoint_health.rank_bases(bases) == bases


def test_rank_promotes_faster_ewma_box():
    shim = "http://10.0.0.16:5591/vllm-shim/qwen"
    jetson = "http://10.0.0.30:8000"
    endpoint_health.record_success(shim, 9500.0)
    endpoint_health.record_success(jetson, 1800.0)
    ranked = endpoint_health.rank_bases([shim, jetson])
    assert ranked == [jetson, shim]


def test_rank_demotes_busy_box_and_shim_behind_idle_box():
    shim = "http://10.0.0.16:5591/vllm-shim/qwen"
    dell = "http://10.0.0.37:8888"
    jetson = "http://10.0.0.30:8000"
    endpoint_health.set_canary_upstreams([
        {"name": "jetson", "ip": "10.0.0.30", "up": True, "running": None, "in_flight": 0, "max_concurrent": 0},
        {"name": "dell2", "ip": "10.0.0.37", "up": True, "running": 16, "in_flight": 1, "max_concurrent": 4},
    ])
    ranked = endpoint_health.rank_bases([shim, dell, jetson])
    assert ranked[0] == jetson
    assert ranked[-1] == dell


def test_hard_failure_keeps_dead_box_demoted_past_soft_window():
    dead = "http://10.0.0.131:8888"
    live = "http://10.0.0.30:8000"
    endpoint_health.record_failure(dead, hard=True)
    assert endpoint_health.is_cooling(dead)
    ranked = endpoint_health.rank_bases([dead, live])
    assert ranked == [live, dead]


def test_explicit_model_match_still_leads():
    shim = "http://10.0.0.16:5591/vllm-shim/qwen"
    dell = "http://10.0.0.37:8888"
    jetson = "http://10.0.0.30:8000"
    endpoint_health.record_success(jetson, 1200.0)
    model_cache = {
        dell: (9999999999.0, ["DeepSeek-V4.1-Flash-1214"]),
        jetson: (9999999999.0, ["Qwen4-35B-A3B-NVFP4"]),
    }
    ranked = endpoint_health.rank_bases(
        [shim, jetson, dell],
        explicit_model="DeepSeek-V4.1-Flash-1214",
        model_cache=model_cache,
    )
    assert ranked[0] == dell


def test_default_hedge_delay_is_reduced():
    assert hedging.DEFAULT_HEDGE_DELAY_S <= 1.5


def test_expired_canary_snapshot_is_ignored():
    shim = "http://10.0.0.16:5591/vllm-shim/qwen"
    dell = "http://10.0.0.37:8888"
    jetson = "http://10.0.0.30:8000"
    endpoint_health.set_canary_upstreams(
        [
            {"name": "jetson", "ip": "10.0.0.30", "up": True, "running": 0, "in_flight": 0, "max_concurrent": 0},
            {"name": "dell2", "ip": "10.0.0.37", "up": True, "running": 16, "in_flight": 1, "max_concurrent": 4},
        ],
        ts=1.0,
    )
    # Expired canary (>45s old) must not keep demoting dell indefinitely.
    assert endpoint_health.rank_bases([shim, dell, jetson]) == [shim, dell, jetson]


def test_soft_failure_does_not_shorten_active_hard_cooldown():
    dead = "http://10.0.0.131:8888"
    endpoint_health.record_failure(dead, hard=True)
    hard_until = endpoint_health._COOLDOWN_UNTIL[dead]
    endpoint_health.record_failure(dead, hard=False)
    assert endpoint_health._COOLDOWN_UNTIL[dead] >= hard_until


@pytest.mark.asyncio
async def test_hedged_backup_records_own_duration_not_hedge_delay():
    import asyncio

    async def runner(base: str, model: str):
        if base == "http://primary:8000":
            await asyncio.sleep(0.5)
        await asyncio.sleep(0.02)
        return ["ok"]

    outcome = await hedging.run_hedged_attempts(
        [("http://primary:8000", "m1"), ("http://backup:8000", "m2")],
        runner,
        RuntimeError,
        hedge_delay_s=0.15,
    )
    assert outcome.winning_base == "http://backup:8000"
    assert outcome.hedged is True
    # Backup EWMA reflects its own ~20ms call (clamped to 50ms floor), not the 150ms hedge delay.
    assert endpoint_health._EWMA_MS["http://backup:8000"] < 120.0


@pytest.mark.asyncio
async def test_discover_models_passes_short_timeout_on_pooled_client():
    from app.harness.llm_gateway import LLMGateway

    seen_timeouts = []

    class FakeResp:
        status_code = 200

        def json(self):
            return {"data": [{"id": "Qwen4-35B-A3B-NVFP4"}]}

    class FakeClient:
        async def get(self, url, headers=None, timeout=None):
            seen_timeouts.append(timeout)
            return FakeResp()

    gw = LLMGateway(connect_timeout=3.0, read_timeout=30.0)
    ids = await gw.discover_models("http://10.0.0.30:8000", client=FakeClient())
    assert ids == ["Qwen4-35B-A3B-NVFP4"]
    assert seen_timeouts and seen_timeouts[0] is not None
    assert seen_timeouts[0].connect <= 1.2
    assert seen_timeouts[0].read <= 3.0


@pytest.mark.asyncio
async def test_fast_llm_json_does_not_record_success_when_validator_rejects(monkeypatch):
    import app.llm as llm_mod

    class FakeResp:
        status_code = 200

        def __init__(self, payload):
            self._payload = payload

        def json(self):
            return self._payload

    class FakeAsyncClient:
        def __init__(self, *a, **k):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def get(self, url, **k):
            return FakeResp({"data": [{"id": "Qwen4-35B-A3B-NVFP4"}]})

        async def post(self, url, **k):
            return FakeResp({"choices": [{"message": {"content": '{"answer": "too short"}'}}]})

    monkeypatch.setattr(llm_mod.httpx, "AsyncClient", FakeAsyncClient)
    monkeypatch.setattr(llm_mod, "_ordered_fast_llm_urls", lambda prefer=None: ["http://10.0.0.30:8000"])
    res = await llm_mod.fast_llm_json(
        "recipe",
        max_tokens=512,
        endpoint_timeout=5.0,
        validator=lambda d: False,
    )
    assert res is None
    assert "http://10.0.0.30:8000" not in endpoint_health._EWMA_MS
    assert endpoint_health.is_cooling("http://10.0.0.30:8000")


@pytest.mark.asyncio
async def test_ordered_attempts_does_not_promote_cooling_model_into_hedge_slot(monkeypatch):
    from app.harness.llm_gateway import LLMGateway

    gw = LLMGateway(
        las_url="http://las",
        fallback_endpoints=["http://a", "http://b", "http://down"],
    )
    models = {
        "http://a": ["Qwen4-35B-A3B-NVFP4"],
        "http://b": ["Qwen4-35B-A3B-NVFP4"],
        "http://down": ["DeepSeek-V4.1-Flash-1214"],
    }

    async def fake_discover(base, client=None):
        return models.get(base, [])

    monkeypatch.setattr(gw, "discover_models", fake_discover)
    endpoint_health.record_failure("http://down", hard=True)

    attempts = await gw._ordered_attempts(["http://a", "http://b", "http://down"], None, None)
    assert [base for base, _ in attempts[:2]] == ["http://a", "http://b"]
    assert attempts[-1][0] == "http://down"


@pytest.mark.asyncio
async def test_midstream_disconnect_records_hard_cooldown():
    import httpx
    from app.harness.llm_gateway import LLMGateway, LLMGatewayError

    class BrokenStreamResp:
        status_code = 200

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def aiter_lines(self):
            yield 'data: {"choices": [{"delta": {"content": "hello"}}]}'
            raise httpx.ReadError("connection dropped mid-stream")

    class FakeClient:
        def stream(self, *a, **k):
            return BrokenStreamResp()

    gw = LLMGateway(las_url="http://las", fallback_endpoints=["http://10.0.0.30:8000"])
    with pytest.raises(LLMGatewayError):
        async for _ in gw._stream_single_base(FakeClient(), "http://10.0.0.30:8000", "Qwen4-35B-A3B-NVFP4", {}):
            pass
    assert endpoint_health.is_cooling("http://10.0.0.30:8000", now=endpoint_health._COOLDOWN_UNTIL["http://10.0.0.30:8000"] - 1.0)
    assert endpoint_health._COOLDOWN_UNTIL["http://10.0.0.30:8000"] - endpoint_health.time.monotonic() > 100.0
