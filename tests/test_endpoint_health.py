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
