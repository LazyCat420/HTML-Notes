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


@pytest.mark.asyncio
async def test_recipe_answer_synthesis_prefers_deepseek(monkeypatch):
    from app import main as m

    calls = {}

    async def fake_search(query, limit=6):
        return [{"title": "Allrecipes", "url": "https://example.com/recipe",
                 "snippet": "Ingredients and steps", "body": "Ingredients: flour, water. Steps: mix, bake."}]

    async def fake_answer_request(q, results, read_top, hooks):
        return "recipe prompt", 1800

    async def fake_llm(instruction, max_tokens=1024, endpoint_timeout=None, prefer=None, race=False):
        calls.update(max_tokens=max_tokens, endpoint_timeout=endpoint_timeout, prefer=prefer, race=race)
        return {"title": "Pizza", "format": "recipe", "answer": "## Ingredients\n- flour\n- water\n## Steps\n1. Mix.\n2. Bake."}

    monkeypatch.setattr(cb, "web_search", fake_search)
    monkeypatch.setattr(cb, "fast_llm_json", fake_llm)
    monkeypatch.setattr(cb, "_answer_request", fake_answer_request)
    cfg = await cb.build_answer_config("give me a pizza recipe", read_top=2)
    assert calls == {"max_tokens": 1800, "endpoint_timeout": 35.0, "prefer": "deepseek", "race": True}
    assert cfg["answer"].startswith("## Ingredients")


def test_deepseek_preference_puts_configured_deepseek_first(monkeypatch):
    from app import main as m

    default = m._DEFAULT_VLLM_URL
    monkeypatch.setenv("VLLM_URL", default)
    monkeypatch.setattr(m, "VLLM_URL", default)
    monkeypatch.setattr(m, "VLLM_ENDPOINTS", [default, "http://10.0.0.37:8888",
                                              "http://10.0.0.131:8888", "http://10.0.0.30:8000"])
    monkeypatch.setattr(m, "_ENDPOINT_LAST_FAILURE", {})
    ordered = m._ordered_fast_llm_urls(prefer="deepseek")
    assert ordered[0] == "http://10.0.0.37:8888", ordered
    assert ordered.index("http://10.0.0.37:8888") < ordered.index("http://10.0.0.30:8000")


@pytest.mark.asyncio
async def test_real_router_cleans_crypto_query_for_canonical_range(monkeypatch):
    calls = {}

    async def cg_coin(coin_id):
        calls["coin_id"] = coin_id
        return {"id": "bitcoin", "name": "Bitcoin", "symbol": "btc", "market_cap_rank": 1}

    async def cg_search(query):
        calls["search"] = query
        return []

    async def snapshot(ref, range_="30d"):
        calls["snapshot"] = (ref, range_)
        return {"coin_id": ref, "range": range_, "labels": ["Jan"], "values": [1.0]}

    monkeypatch.setattr(cb.cryptolib, "cg_coin", cg_coin)
    monkeypatch.setattr(cb.cryptolib, "cg_search", cg_search)
    monkeypatch.setattr(cb, "_crypto_snapshot", snapshot)
    from app.harness import jarvis_skills as js
    cases = (
        ("chart of bitcoin over the last three months", "90d"),
        ("chart of bitcoin 3-month", "90d"),
        ("chart of bitcoin 3 mo", "90d"),
        ("chart of bitcoin 7-day", "7d"),
        ("chart of bitcoin 24-hour", "1d"),
        ("chart of bitcoin year-to-date", "1y"),
    )
    for phrase, expected_range in cases:
        calls.clear()
        spec = js.classify(phrase)
        assert spec is not None and spec["range"] == expected_range, (phrase, spec)
        router_spec = {"type": spec["spec_type"], "query": phrase, "range": spec["range"]}
        built = await cb.build_router_widget(router_spec, "sess", phrase)
        assert built is not None and built[0] == "crypto_card", phrase
        assert calls.get("coin_id") == "bitcoin", (phrase, calls)
        assert "search" not in calls, (phrase, calls)
        assert calls["snapshot"] == ("bitcoin", expected_range), (phrase, calls)


@pytest.mark.asyncio
async def test_real_router_forwards_compact_month_ranges(monkeypatch):
    """Classifier-to-builder integration: compact months survive parsing."""
    from app.harness import jarvis_skills as js
    calls = []

    async def resolve_ticker(text):
        return "NVDA"

    async def snapshot(symbol, range_="1mo"):
        calls.append((symbol, range_))
        return {"symbol": symbol, "range": range_, "labels": ["Jan"], "values": [1.0]}

    monkeypatch.setattr(cb, "_resolve_ticker", resolve_ticker)
    monkeypatch.setattr(cb, "stock_snapshot", snapshot)
    for compact in ("3mo", "6mo"):
        spec = js.classify(f"chart NVDA {compact}")
        assert spec is not None and spec["range"] == compact
        router_spec = {"type": spec["spec_type"], "query": "NVDA",
                       "range": spec["range"]}
        built = await cb.build_router_widget(router_spec, "sess", f"chart NVDA {compact}")
        assert built is not None and built[0] == "stock_card"
        assert built[2]["range"] == compact
    assert calls == [("NVDA", "3mo"), ("NVDA", "6mo")]


def test_clean_crypto_query_strips_hyphenated_and_spaced_windows():
    from app.crypto import _clean_crypto_query
    for phrase in (
        "chart bitcoin 3 mo",
        "chart bitcoin over the last 3mo",
        "one-week bitcoin chart",
        "chart bitcoin year-to-date",
        "chart of bitcoin 3-month",
        "7-day bitcoin chart",
        "bitcoin 24-hour chart",
        "chart of bitcoin 24 h",
    ):
        assert _clean_crypto_query(phrase) == "bitcoin", phrase


def test_clean_crypto_query_strips_articles_and_unquantified_windows():
    from app.crypto import _clean_crypto_query
    from app.harness import jarvis_skills as js
    for phrase in (
        "chart bitcoin over the last day",
        "chart bitcoin for the past hour",
        "chart of bitcoin over the year",
        "chart of bitcoin over the week",
        "chart of bitcoin during the quarter",
    ):
        assert _clean_crypto_query(phrase) == "bitcoin", phrase
    assert js._requested_range("chart bitcoin over the last day") == "1d"
    assert js._requested_range("chart bitcoin for the past hour") is None
    day_spec = js.classify("chart bitcoin over the last day")
    assert day_spec is not None and day_spec["range"] == "1d"
    assert js.classify("chart bitcoin for the past hour") is None


@pytest.mark.asyncio
async def test_real_router_canonical_bitcoin_last_day_fast_path(monkeypatch):
    calls = {}

    async def cg_coin(coin_id):
        calls["coin_id"] = coin_id
        return {"id": "bitcoin", "name": "Bitcoin", "symbol": "btc", "market_cap_rank": 1}

    async def cg_search(query):
        calls["search"] = query
        return []

    async def snapshot(ref, range_="30d"):
        calls["snapshot"] = (ref, range_)
        return {"coin_id": ref, "range": range_, "labels": ["Jan"], "values": [1.0]}

    monkeypatch.setattr(cb.cryptolib, "cg_coin", cg_coin)
    monkeypatch.setattr(cb.cryptolib, "cg_search", cg_search)
    monkeypatch.setattr(cb, "_crypto_snapshot", snapshot)
    from app.harness import jarvis_skills as js
    phrase = "chart bitcoin over the last day"
    spec = js.classify(phrase)
    assert spec is not None and spec["range"] == "1d"
    router_spec = {"type": spec["spec_type"], "query": phrase, "range": spec["range"]}
    built = await cb.build_router_widget(router_spec, "sess", phrase)
    assert built is not None and built[0] == "crypto_card"
    assert calls.get("coin_id") == "bitcoin", calls
    assert "search" not in calls, calls
    assert calls["snapshot"] == ("bitcoin", "1d"), calls
