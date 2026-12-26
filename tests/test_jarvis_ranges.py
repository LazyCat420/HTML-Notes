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

    async def fake_llm(instruction, max_tokens=1024, endpoint_timeout=None,
                       prefer=None, race=False, validator=None):
        calls.update(max_tokens=max_tokens, endpoint_timeout=endpoint_timeout,
                     prefer=prefer, race=race, validator=validator)
        return {"title": "Pizza", "format": "recipe", "answer": "## Ingredients\n- flour\n- water\n## Steps\n1. Mix.\n2. Bake."}

    monkeypatch.setattr(cb, "web_search", fake_search)
    monkeypatch.setattr(cb, "fast_llm_json", fake_llm)
    monkeypatch.setattr(cb, "_answer_request", fake_answer_request)
    cfg = await cb.build_answer_config("give me a pizza recipe", read_top=2)
    assert calls["max_tokens"] == 1800
    assert calls["endpoint_timeout"] == 35.0
    assert calls["prefer"] == "deepseek"
    assert calls["race"] is True
    assert callable(calls["validator"])
    assert cfg["answer"].startswith("## Ingredients")


def test_deepseek_preference_puts_configured_deepseek_first(monkeypatch):
    from app import llm as llm_module
    from app import main as m

    default = m._DEFAULT_VLLM_URL
    monkeypatch.setenv("VLLM_URL", default)
    monkeypatch.setattr(m, "VLLM_URL", default)
    monkeypatch.setattr(m, "VLLM_ENDPOINTS", [default, "http://10.0.0.37:8888",
                                              "http://10.0.0.131:8888", "http://10.0.0.30:8000"])
    monkeypatch.setattr(m, "_ENDPOINT_LAST_FAILURE", {})
    monkeypatch.setattr(llm_module, "_ENDPOINT_LAST_FAILURE", {})
    ordered = m._ordered_fast_llm_urls(prefer="deepseek")
    assert ordered[0] == "http://10.0.0.37:8888", ordered
    assert ordered.index("http://10.0.0.37:8888") < ordered.index("http://10.0.0.30:8000")


@pytest.fixture
def canonical_bitcoin_router(monkeypatch):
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
    return calls


async def _assert_crypto_route(phrase, calls, expected_range, check_range):
    from app.harness import jarvis_skills as js
    spec = js.classify(phrase)
    assert spec is not None and spec["spec_type"] == "crypto", (phrase, spec)
    router_spec = {"type": spec["spec_type"], "query": phrase}
    if check_range:
        assert spec["range"] == expected_range, (phrase, spec)
        router_spec["range"] = spec["range"]
    built = await cb.build_router_widget(router_spec, "sess", phrase)
    assert built is not None and built[0] == "crypto_card", phrase
    assert calls.get("coin_id") == "bitcoin", (phrase, calls)
    assert "search" not in calls, (phrase, calls)
    assert calls["snapshot"] == ("bitcoin", expected_range), (phrase, calls)


@pytest.mark.asyncio
async def test_real_router_cleans_crypto_query_for_canonical_range(
        canonical_bitcoin_router):
    cases = (
        ("chart of bitcoin over the last three months", "90d"),
        ("chart of bitcoin 3-month", "90d"),
        ("chart of bitcoin 3 mo", "90d"),
        ("chart of bitcoin 7-day", "7d"),
        ("chart of bitcoin 24-hour", "1d"),
        ("chart bitcoin over the last day", "1d"),
    )
    for phrase, expected_range in cases:
        canonical_bitcoin_router.clear()
        await _assert_crypto_route(
            phrase, canonical_bitcoin_router, expected_range, check_range=True)


@pytest.mark.asyncio
async def test_stock_chart_fast_path_resolves_explicit_ticker_without_news(monkeypatch):
    """Raw utterances extract a clean ticker and skip stock_news entirely."""
    from types import SimpleNamespace
    from app.harness import jarvis_skills as js
    from app.services import finance
    calls = []

    async def snapshot(symbol, range_="1mo"):
        calls.append((symbol, range_))
        return {"symbol": symbol, "name": symbol, "price": 1.0,
                "range": range_, "labels": ["Jan"], "values": [1.0]}

    async def forbidden_news(*args, **kwargs):
        raise AssertionError("stock_news must not be called for explicit tickers")

    monkeypatch.setattr(cb, "stock_snapshot", snapshot)
    monkeypatch.setattr(cb, "_resolve_ticker", finance._resolve_ticker)
    monkeypatch.setattr(finance, "stock_news", forbidden_news)
    for phrase, expected_range in (
            ("chart NVDA 3mo", "3mo"),
            ("show me a chart of AAPL stock", "1mo")):
        spec = js.classify(phrase)
        assert spec is not None and spec["spec_type"] == "stock", phrase
        prepared = await js._prepare_canvas_skill(
            spec, SimpleNamespace(message=phrase, session_id="sess"))
        assert prepared is not None and prepared[0] == "stock_card", phrase
        assert prepared[1]["range"] == expected_range
    assert calls == [("NVDA", "3mo"), ("AAPL", "1mo")]
    assert await finance._resolve_ticker("show me a chart of AAPL stock") == "AAPL"


@pytest.mark.asyncio
async def test_stock_chart_ambiguous_name_defers_to_harness(monkeypatch):
    from types import SimpleNamespace
    from app import main as main_mod
    from app.harness import jarvis_skills as js
    called = []

    async def router(*args, **kwargs):
        called.append(args)
        return ("stock_card", "stock", {"symbol": "AAPL", "values": [1.0]})

    monkeypatch.setattr(main_mod, "build_router_widget", router)
    phrase = "show me a chart of Apple stock"
    spec = js.classify(phrase)
    assert spec is not None and spec["spec_type"] == "stock"
    prepared = await js._prepare_canvas_skill(
        spec, SimpleNamespace(message=phrase, session_id="sess"))
    assert prepared is None and not called


@pytest.mark.asyncio
async def test_stock_chart_commit_uses_stable_widget_id(monkeypatch):
    from types import SimpleNamespace
    from app.harness import jarvis_skills as js
    seen = {}
    cfg = {"symbol": "NVDA", "range": "3mo", "labels": ["Jan"], "values": [1.0]}

    async def commit(session_id, widget_type, config, *, widget_id=None,
                     req_seq=0, user_message=""):
        seen["widget_id"] = widget_id
        return ("stock-nvda", 'data: {"type": "component", "widget_id": "stock-nvda"}\n\n',
                widget_type, config)

    monkeypatch.setattr(js, "commit_widget_to_canvas", commit)
    monkeypatch.setattr(js, "_persist_ui_reply", lambda *a, **k: None)
    monkeypatch.setattr(js, "record_turn", lambda *a, **k: None)
    skill = {"skill": "chart", "spec_type": "stock", "ticker": "NVDA",
             "widget_type": "stock_card"}
    req = SimpleNamespace(message="chart NVDA 3mo", session_id="sess")
    lines = [line async for line in
             js._stream_canvas_skill(skill, req, 1, "stock_card", cfg)]
    assert seen["widget_id"] == "stock-nvda"
    assert any('"component"' in line for line in lines)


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
async def test_real_router_chart_cashtag_btc_resolves_canonical(
        canonical_bitcoin_router):
    await _assert_crypto_route(
        "chart $BTC", canonical_bitcoin_router, "30d", check_range=False)


def test_year_to_date_and_unsupported_windows_defer():
    from app.harness import jarvis_skills as js
    from app.services.finance import _range_from_message
    for phrase in ("chart bitcoin year-to-date", "chart bitcoin ytd", "chart NVDA ytd"):
        assert js.classify(phrase) is None, phrase
        assert _range_from_message(phrase) is None, phrase
    for phrase in ("chart bitcoin all-time", "chart bitcoin for the past hour"):
        assert js.classify(phrase) is None, phrase


def test_requested_range_reuses_shared_finance_parser():
    from app.harness import jarvis_skills as js
    from app.services.finance import _range_from_message
    cases = (
        ("top stocks this last month", "1mo"),
        ("biggest gainers today", "1d"),
        ("trending stocks over 3mo", "3mo"),
        ("trending stocks 6mo", "6mo"),
        ("trending stocks", ""),
        ("chart bitcoin year-to-date", None),
        ("chart bitcoin for the past hour", None),
    )
    for phrase, expected in cases:
        assert js._requested_range(phrase) == expected, phrase
        assert _range_from_message(phrase, default="") == expected, phrase


def test_recipe_reply_speaks_overview_not_ingredients():
    from app.harness import jarvis_skills as js
    cfg = {
        "title": "Chicken Pot Pie",
        "subtitle": "Comforting chicken pot pie with a flaky crust and creamy filling.",
        "answer": "## Ingredients\n- 2 1/2 cups flour\n- 1 cup butter\n## Steps\n1. Mix.\n2. Bake.",
    }
    reply = js._canvas_reply({"skill": "recipe"}, "data_card", cfg,
                             "give me a chicken pot pie recipe")
    assert "Ingredients" not in reply
    assert "flaky crust" in reply
    assert len(reply.split()) <= 26


def test_restored_stock_ranges_parse_and_classify():
    from app.harness import jarvis_skills as js
    from app.services.finance import _range_from_message

    for phrase, expected in (
        ("NVDA 5d chart", "5d"),
        ("AAPL 5y chart", "5y"),
        ("MSFT 10 years", "10y"),
        ("MSFT 10y chart", "10y"),
        ("show me a chart of NVDA over the last five years", "5y"),
    ):
        assert _range_from_message(phrase, default="") == expected, phrase
        skill = js.classify(phrase)
        assert skill is not None and skill["spec_type"] == "stock", phrase
        assert skill["range"] == expected, (phrase, skill)


def test_recipe_reply_prefers_full_overview_over_truncated_subtitle():
    from app.harness import jarvis_skills as js

    cfg = {
        "title": "Homemade Pizza",
        "subtitle": "Crisp homemade pizza baked until golden, bu",
        "overview": (
            "Crisp homemade pizza baked until golden and bubbly. "
            "Topped with crushed San Marzano tomatoes, fresh mozzarella, and basil leaves."
        ),
    }
    reply = js._canvas_reply({"skill": "recipe"}, "data_card", cfg, "pizza recipe")
    assert "bu." not in reply
    assert not reply.endswith("….")
    assert reply == cfg["overview"]

    long_cfg = {
        "title": "Homemade Pizza",
        "subtitle": "Crisp homemade pizza baked until golden, bu",
        "overview": (
            "Crisp homemade pizza baked until golden and bubbly. "
            "Topped with crushed San Marzano tomatoes, fresh mozzarella, fragrant basil leaves, "
            "extra virgin olive oil, and flaky sea salt straight from the hot oven."
        ),
    }
    long_reply = js._canvas_reply({"skill": "recipe"}, "data_card", long_cfg, "pizza recipe")
    assert long_reply == "Crisp homemade pizza baked until golden and bubbly."
