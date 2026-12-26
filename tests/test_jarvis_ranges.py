"""Real-builder range forwarding tests for the JARVIS chart fast path."""
import app.main  # noqa: F401 — prime circular import before config_builders

import pytest

from app import config_builders as cb


@pytest.mark.asyncio
async def test_real_router_forwards_stock_compare_range(monkeypatch):
    calls = {}

    async def resolve_ticker(text):
        calls.setdefault("resolve", []).append(text)
        return "NVDA"

    async def compare(tickers, range_="6mo"):
        calls["range"] = (tuple(tickers), range_)
        return {"title": f"{' vs '.join(tickers)} — {range_}", "range": range_,
                "labels": ["Jan", "Feb"], "series": [{"label": tickers[0], "values": [1, 2]}]}

    monkeypatch.setattr(cb, "_extract_compare_tickers", lambda q: ["NVDA", "SPY"])
    monkeypatch.setattr(cb, "build_stock_compare_config", compare)
    built = await cb.build_router_widget(
        {"type": "stock", "query": "chart NVDA vs SPY", "range": "1y"},
        "sess", "chart NVDA vs SPY over the last year")
    assert built is not None and built[0] == "chart"
    assert calls["range"] == (("NVDA", "SPY"), "1y")
    assert built[2]["range"] == "1y"


@pytest.mark.asyncio
async def test_real_router_forwards_stock_snapshot_range(monkeypatch):
    calls = {}

    async def resolve_ticker(text):
        return "NVDA"

    async def snapshot(symbol, range_="1mo"):
        calls["snapshot"] = (symbol, range_)
        return {"symbol": symbol, "range": range_, "labels": ["Jan"], "values": [1.0]}

    monkeypatch.setattr(cb, "_resolve_ticker", resolve_ticker)
    monkeypatch.setattr(cb, "stock_snapshot", snapshot)
    built = await cb.build_router_widget(
        {"type": "stock", "query": "NVDA", "range": "1y"}, "sess", "NVDA chart 1y")
    assert built is not None and built[0] == "stock_card"
    assert calls["snapshot"] == ("NVDA", "1y")
    assert built[2]["range"] == "1y"


@pytest.mark.asyncio
async def test_real_router_maps_crypto_range_to_snapshot(monkeypatch):
    calls = {}

    async def resolve_crypto(message):
        return {"coin_id": "bitcoin"}

    async def snapshot(ref, range_="30d"):
        calls["snapshot"] = (ref, range_)
        return {"coin_id": ref, "range": range_, "labels": ["Jan"], "values": [1.0]}

    monkeypatch.setattr(cb.cryptolib, "resolve_crypto", resolve_crypto)
    monkeypatch.setattr(cb, "_crypto_snapshot", snapshot)
    built = await cb.build_router_widget(
        {"type": "crypto", "query": "bitcoin", "range": "90d"}, "sess", "bitcoin chart 3mo")
    assert built is not None and built[0] == "crypto_card"
    assert calls["snapshot"] == ("bitcoin", "90d")
    assert built[2]["range"] == "90d"


@pytest.mark.asyncio
async def test_explicit_default_vllm_url_does_not_inject_shim(monkeypatch):
    from app import main as m

    default = m._DEFAULT_VLLM_URL
    monkeypatch.setenv("VLLM_URL", default)
    monkeypatch.setattr(m, "VLLM_URL", default)
    monkeypatch.setattr(m, "VLLM_ENDPOINTS", [default, "http://10.0.0.30:8000"])
    monkeypatch.setattr(m, "LAZY_AGENT_URL", "http://10.0.0.16:5591")
    monkeypatch.setattr(m, "VLLM_SHIM_PATH", "/vllm-shim/qwen")
    monkeypatch.delenv("FAST_LLM_PREFER", raising=False)
    ordered = m._ordered_fast_llm_urls()
    configured = m._configured_vllm_urls()
    assert all("vllm-shim" not in url for url in ordered), ordered
    assert set(ordered) <= set(configured), (ordered, configured)
