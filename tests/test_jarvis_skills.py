"""Tests for the deterministic JARVIS skill fast path (no live network)."""
from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

# Import app.main before any sibling test module imports config_builders first
# (the legacy wildcard imports are order-sensitive).
import app.main  # noqa: F401 — preload before order-sensitive wildcard imports
import app.jarvis_intent as ji
import app.harness.jarvis_skills as js
from app.harness.hooks import CommittedWidget
from app.harness.llm_gateway import _parse_sse_chunk
from app.presentation import speech

_RECIPE_ANSWER = (
    "## Ingredients\n"
    "- 1 lb chicken thighs, diced\n"
    "- 2 cans white beans, drained\n"
    "- 6 cups chicken broth\n\n"
    "## Steps\n"
    "1. Brown the chicken in a large pot.\n"
    "2. Add the beans and broth, then simmer 25 minutes.\n"
    "3. Season to taste and serve hot.\n"
)
_NEWS_ITEMS = [
    {"title": "Story one", "description": "Detail about story one.", "url": "https://a.example/1"},
    {"title": "Story two", "description": "Detail about story two.", "url": "https://a.example/2"},
]


def _frames(text: str) -> list:
    frames = []
    for line in text.splitlines():
        frame = _parse_sse_chunk(line)
        if frame is not None:
            frames.append(frame)
    return frames


async def _read_response(resp) -> str:
    parts = []
    async for chunk in resp.body_iterator:
        parts.append(chunk.decode() if isinstance(chunk, bytes) else str(chunk))
    return "".join(parts)


def _req(message: str, session_id: str = "sess-skill"):
    return SimpleNamespace(
        session_id=session_id,
        message=message,
        current_canvas="",
        canvas_version=0,
        focus_widget_id=None,
    )


async def _fake_harness(req, req_seq, **kwargs):
    yield 'data: {"type": "chunk", "content": "agent fallback"}\n\n'
    yield 'data: {"type": "done"}\n\n'


@pytest.mark.parametrize("prompt", [
    "news for the day please",
    "top news today",
    "latest news",
    "business news",
    "top stories",
])
def test_classify_standard_news_prompts(prompt):
    skill = js.classify(prompt)
    assert skill is not None
    assert skill["skill"] == "news"
    assert skill["widget_type"] == "data_card"


@pytest.mark.parametrize("prompt", [
    "give me a pizza recipe",
    "give me a chicken pot pie recipe",
    "how to make chicken pot pie",
    "make me a pizza recipe",
])
def test_classify_recipe_prompts(prompt):
    skill = js.classify(prompt)
    assert skill is not None
    assert skill["skill"] == "recipe"
    assert skill["widget_type"] == "data_card"


@pytest.mark.parametrize("prompt,mode,query", [
    ("play some jazz", "auto", "jazz"),
    ("play jazz radio", "radio", "jazz"),
    ("play liked songs", "favorites", ""),
    ("play my workout playlist", "playlist", "workout"),
    ("play playlist workout", "playlist", "workout"),
    ("play flow-state", "smart_mix", "flow-state"),
    ("play local jazz", "local", "jazz"),
])
def test_classify_music_modes(prompt, mode, query):
    skill = js.classify(prompt)
    assert skill is not None
    assert skill["skill"] == "music"
    assert skill["widget_type"] == "mini_music_player"
    assert skill["mode"] == mode
    assert skill["query"] == query


def test_classify_music_jazz_uses_genre_and_player():
    skill = js.classify("play some jazz")
    assert skill is not None
    assert skill["skill"] == "music"
    assert skill["widget_type"] == "mini_music_player"
    assert skill["query"] == "jazz"
    assert skill["kind"] == "genre"


def test_classify_chart_crypto_and_stock():
    crypto = js.classify("show me a chart of bitcoin price")
    assert crypto is not None
    assert crypto["skill"] == "chart"
    assert crypto["spec_type"] == "crypto"
    assert crypto["widget_type"] == "crypto_card"

    stock = js.classify("show me a chart of NVDA price")
    assert stock is not None
    assert stock["skill"] == "chart"
    assert stock["spec_type"] == "stock"

    price_crypto = js.classify("what is the price of bitcoin")
    assert price_crypto is not None
    assert price_crypto["spec_type"] == "crypto"


def test_classify_chart_canonical_crypto_and_stock_precedence():
    assert js.classify("show me a chart of ethereum")["spec_type"] == "crypto"
    assert js.classify("chart of chainlink")["spec_type"] == "crypto"
    assert js.classify("chart of SOL")["spec_type"] == "crypto"
    assert js.classify("chart of LINK")["spec_type"] == "crypto"
    # Bare coin/token and ambiguous lowercase symbols defer.
    assert js.classify("chart of coin") is None
    assert js.classify("chart of link") is None
    assert js.classify("chart of sol") is None
    # Explicit stock wording beats the crypto-looking COIN ticker.
    assert js.classify("COIN stock price")["spec_type"] == "stock"


def test_classify_chart_requested_range():
    skill = js.classify("show me a chart of NVDA vs SPY over the last year")
    assert skill is not None
    assert skill["skill"] == "chart"
    assert skill["spec_type"] == "stock"
    assert skill["range"] == "1y"
    # Last week maps to the 7d crypto_card tab via the shared alias table.
    assert js.classify("show me a chart of bitcoin over the last week")["range"] == "7d"
    # Stock months map onto supported crypto_card tabs.
    assert js.classify("chart of bitcoin over the last month")["range"] == "30d"
    assert js.classify("chart of bitcoin over the last 3 months")["range"] == "90d"
    assert js.classify("chart NVDA 3mo")["range"] == "3mo"
    assert js.classify("chart NVDA 6mo")["range"] == "6mo"
    # 6mo has no crypto_card tab, so explicit unsupported ranges still defer.
    assert js.classify("chart of bitcoin 6mo") is None
    # Explicit windows we do not recognize must defer, not fetch a wrong default.
    assert js.classify("show me a chart of NVDA over the last two years") is None
    assert js.classify("show me a chart of bitcoin over the last 5 years") is None


def test_classify_chart_cashtag_identities():
    assert js.classify("chart $NVDA")["spec_type"] == "stock"
    assert js.classify("chart $AAPL")["spec_type"] == "stock"
    assert js.classify("chart $BTC")["spec_type"] == "crypto"
    assert js.classify("chart $FOO") is None
    assert js.classify("chart $NVDA $BTC") is None


def test_shared_intent_predicates_and_buckets():
    assert ji.classify_prompt_bucket("make me a pizza recipe") == "recipe"
    assert ji.classify_prompt_bucket("top stories") == "news"
    assert ji.is_recipe_prompt("make me a pizza recipe")
    assert not ji.is_recipe_prompt("make this recipe gluten-free")
    assert not ji.is_news_prompt("stock news for the day please")
    assert ji.is_music_prompt("play some jazz")
    for prompt in ("start a timer for ten minutes", "set a reminder to call mom",
                   "start a game of chess", "play a game", "play chess"):
        assert not ji.is_music_prompt(prompt)
    for prompt in ("play jazz and show me the weather",
                   "show me the weather and play jazz",
                   "give me a chicken curry recipe and check the weather in Tokyo",
                   "chart bitcoin and play jazz",
                   "play jazz and set a timer for ten minutes",
                   "top stories and weather"):
        assert ji.is_compound_request(prompt)
        assert ji.classify_prompt_bucket(prompt) == "other"
    for prompt in ("give me a chicken pot pie recipe",
                   "show me a chart of NVDA vs SPY over the last year",
                   "play jazz and blues",
                   "chart of NVDA and SPY price"):
        assert not ji.is_compound_request(prompt)
    for prompt, bucket in (
            ("make me a pizza recipe", "recipe"),
            ("top stories", "news"),
            ("play some jazz", "music"),
            ("show me a chart of bitcoin price", "chart"),
            ("good morning", "other"),
            ("play jazz and show me the weather", "other"),
            ("give me a chicken curry recipe and check the weather in Tokyo", "other"),
            ("chart $NVDA", "chart"),
            ("chart $FOO", "other")):
        assert ji.classify_prompt_bucket(prompt) == bucket
        skill = js.classify(prompt)
        assert (skill["skill"] if skill else "other") == bucket


def test_shared_smart_mix_keys_match_music_hub():
    from app.services.hub.music_hub import VALID_SMART_MIXES
    assert ji.SMART_MIX_KEYS == tuple(VALID_SMART_MIXES)


def test_classify_happened_in_news_phrase_is_general_news():
    skill = js.classify("what happened in the news today")
    assert skill is not None
    assert skill["skill"] == "news"
    assert skill["ask"].general is True
    assert skill["ask"].category == ""


def test_classify_happened_news_preserves_subject_and_category():
    assert js.classify("what happened in the news about climate change") is None
    tech = js.classify("what happened in the news about technology")
    assert tech is not None
    assert tech["skill"] == "news"
    assert tech["ask"].general is True
    assert tech["ask"].category == "technology"
    business = js.classify("what happened in the news about business")
    assert business is not None
    assert business["ask"].category == "business"


@pytest.mark.parametrize("prompt", [
    "good morning",
    "find me a video",
    "play a video",
    "top movies of 2026",
    "what is the price of milk",
    "stock news for the day please",
    "make this recipe gluten-free",
    "use less salt in that",
    "edit the bitcoin chart colors",
    "restyle this chart",
    "chart bitcoin and play jazz",
    "chart of my expenses",
    "chart of GDP",
    "play playlist",
    "play radio",
    "play music",
    "play smart mix",
    "start a timer for ten minutes",
    "start a reminder to call mom",
    "start a game of chess",
    "play a game",
    "play chess",
    "play jazz and show me the weather",
    "show me the weather and play jazz",
    "give me a chicken curry recipe and check the weather in Tokyo",
])
def test_classify_negative_prompts_fall_back(prompt):
    assert js.classify(prompt) is None


def test_speech_shared_cleaning_and_sentence_selection():
    assert speech.first_sentences(
        "The U.S. economy grew. Next sentence here. Third one."
    ) == "The U.S. economy grew. Next sentence here."
    assert speech.split_sentences("1. Boil water. 2. Add pasta.") == [
        "1. Boil water.", "2. Add pasta.",
    ]
    assert speech.first_sentences(
        "**Hello** [link](https://x.example) https://y.example → there. Next."
    ) == "Hello link to there. Next."
    assert js._first_sentences("One. Two. Three.", count=1) == "One."


def test_chart_reply_uses_cfg_currency():
    assert js._chart_reply({"title": "SAP", "price": 123.4, "currency": "EUR"}) == "SAP: €123.40."
    assert js._chart_reply({"symbol": "VOD.L", "price": 99, "currency": "GBP"}) == "VOD.L: £99.00."
    assert js._chart_reply({"symbol": "VOD.L", "price": 117.2, "currency": "GBp"}) == "VOD.L: 117.20p."
    assert js._chart_reply({"symbol": "VOD.L", "price": 117.2, "currency": "GBP"}) == "VOD.L: £117.20."
    assert js._chart_reply({"title": "Apple", "price": 10}) == "Apple: $10.00."


def test_canvas_reply_uses_shared_prose_alias_selection():
    cfg = {"answer": "   ", "summary": "Summary first. Second sentence."}
    assert js._canvas_reply({"skill": "news"}, "data_card", cfg, "q") == (
        "Summary first. Second sentence.")


def test_valid_cfg_rejects_degraded_results():
    assert js._valid_cfg({"is_error": True}) is False
    assert js._valid_cfg({"items": []}) is False
    assert js._valid_cfg({"title": "Top News", "answer": "No headlines", "items": []},
                         "news") is False
    assert js._valid_cfg({"title": "Recipe", "answer": "I couldn't find anything."},
                         "recipe") is False
    assert js._valid_cfg({"title": "Recipe", "answer": _RECIPE_ANSWER}, "recipe") is False
    assert js._valid_cfg({"title": "Recipe", "answer": _RECIPE_ANSWER, "items": _NEWS_ITEMS[:1]}, "recipe") is False
    assert js._valid_cfg({"title": "Recipe", "answer": _RECIPE_ANSWER, "items": _NEWS_ITEMS}, "recipe") is True
    assert js._valid_cfg({"title": "Recipe", "answer": "   ", "summary": _RECIPE_ANSWER, "items": _NEWS_ITEMS}, "recipe") is True
    assert js._valid_cfg({"title": "Recipe", "answer": "   ", "summary": "No"},
                         "recipe") is False
    assert js._valid_cfg({"title": "Top News", "answer": "   ",
                          "summary": "Summary prose.", "items": _NEWS_ITEMS},
                         "news") is True
    assert js._valid_cfg({"title": "Top News", "answer": "   ",
                          "summary": "Summary prose.", "sources": _NEWS_ITEMS},
                         "news") is True
    assert js._valid_cfg({"title": "Top News", "answer": "   ", "items": _NEWS_ITEMS},
                         "news") is False
    assert js._valid_cfg({"title": "Chart"}, "chart") is False
    assert js._valid_cfg({"values": [1, 2]}, "chart") is True


@pytest.mark.asyncio
async def test_try_handle_music_play_some_jazz(monkeypatch):
    import app.main as main

    calls = {}
    captured = []

    async def fake_music_play(args, ctx):
        calls["args"] = args
        calls["ctx"] = ctx
        ctx.emit_raw_sse('data: {"type": "component", "widget_id": "music-player"}\n\n')
        ctx.canvas_mutated = True
        ctx.committed_widgets.append(
            CommittedWidget("music-player", "mini_music_player", "Jazz",
                            {"title": "Jazz", "answer": "Miles Davis plays jazz."})
        )
        return {
            "success": True,
            "widget_id": "music-player",
            "label": "jazz",
            "first_track": {"title": "Blue in Green", "artist": "Miles Davis"},
        }

    persisted, turns = [], []
    monkeypatch.setattr(js, "_music_play", fake_music_play)
    monkeypatch.setattr(main, "capture_user_facts", lambda msg: captured.append(msg))
    monkeypatch.setattr(
        js, "_persist_ui_reply",
        lambda session_id, reply, include_canvas=True: persisted.append(reply),
    )
    monkeypatch.setattr(
        js, "record_turn",
        lambda *args, **kwargs: turns.append((args, kwargs)),
    )

    resp = await js.try_handle_jarvis_skill(_req("play some jazz"), req_seq=7)
    assert resp is not None
    frames = _frames(await _read_response(resp))

    assert calls["args"].query == "jazz"
    assert calls["args"].mode == "auto"
    assert calls["args"].kind == "genre"
    assert calls["ctx"].session_id == "sess-skill"
    assert calls["ctx"].req_seq == 7
    assert captured == ["play some jazz"]

    types = [f.get("type") for f in frames]
    assert types[:2] == ["debug", "status"]
    assert frames[0]["path"] == "jarvis-skill"
    assert "component" in types
    chunk = next(f for f in frames if f.get("type") == "chunk")
    assert "jazz" in chunk["content"].lower()
    assert chunk["widget_id"] == "music-player"
    assert types[-1] == "done"
    assert persisted and turns
    assert turns[0][0][2] == "jarvis-skill:music"
    assert turns[0][0][3][0][3] == main._widget_detail(
        {"title": "Jazz", "answer": "Miles Davis plays jazz."})


@pytest.mark.asyncio
@pytest.mark.parametrize("prompt,mode,query", [
    ("play jazz radio", "radio", "jazz"),
    ("play liked songs", "favorites", ""),
    ("play my workout playlist", "playlist", "workout"),
])
async def test_try_handle_music_modes_pass_args(monkeypatch, prompt, mode, query):
    calls = {}

    async def fake_music_play(args, ctx):
        calls["args"] = args
        ctx.committed_widgets.append(
            CommittedWidget("music-player", "mini_music_player", "Music",
                            {"title": "Music", "answer": "Playing."})
        )
        return {"success": True, "widget_id": "music-player", "label": "music"}

    monkeypatch.setattr(js, "_music_play", fake_music_play)
    monkeypatch.setattr(js, "_persist_ui_reply", lambda *a, **k: None)
    monkeypatch.setattr(js, "record_turn", lambda *a, **k: None)
    resp = await js.try_handle_jarvis_skill(_req(prompt), req_seq=8)
    assert resp is not None
    frames = _frames(await _read_response(resp))
    assert calls["args"].mode == mode
    assert calls["args"].query == query
    assert frames[-1]["type"] == "done"


@pytest.mark.asyncio
async def test_try_handle_music_failure_falls_back_to_harness(monkeypatch):
    async def fake_music_play(args, ctx):
        return {"is_error": True, "error": "No tracks"}

    monkeypatch.setattr(js, "_music_play", fake_music_play)
    monkeypatch.setattr(js, "_fallback_to_harness", _fake_harness)
    resp = await js.try_handle_jarvis_skill(_req("play jazz radio"), req_seq=9)
    assert resp is not None
    frames = _frames(await _read_response(resp))
    assert not any(f.get("type") == "error" for f in frames)
    assert any(f.get("type") == "chunk" and f.get("content") == "agent fallback" for f in frames)
    assert frames[-1]["type"] == "done"


@pytest.mark.asyncio
async def test_try_handle_normal_query_returns_none():
    assert await js.try_handle_jarvis_skill(_req("good morning"), req_seq=1) is None


@pytest.mark.asyncio
async def test_try_handle_news_builds_commits_and_streams(monkeypatch):
    import app.main as main

    built = {}
    captured = []

    async def fake_news(message, **kwargs):
        built["message"] = message
        built["kwargs"] = kwargs
        return {
            "title": "Top News",
            "answer": "First sentence. Second sentence. Third sentence.",
            "items": _NEWS_ITEMS,
        }

    async def fake_commit(session_id, widget_type, config, *, req_seq=0, user_message=""):
        built["commit"] = (session_id, widget_type, req_seq, user_message)
        return (
            "news-1",
            'data: {"type": "component", "widget_id": "news-1"}\n\n',
            widget_type,
            config,
        )

    persisted, turns = [], []
    monkeypatch.setattr(main, "build_news_card", fake_news)
    monkeypatch.setattr(main, "capture_user_facts", lambda msg: captured.append(msg))
    monkeypatch.setattr(js, "commit_widget_to_canvas", fake_commit)
    monkeypatch.setattr(
        js, "_persist_ui_reply",
        lambda session_id, reply, include_canvas=True: persisted.append(reply),
    )
    monkeypatch.setattr(
        js, "record_turn",
        lambda *args, **kwargs: turns.append((args, kwargs)),
    )

    req = _req("top news today")
    resp = await js.try_handle_jarvis_skill(req, req_seq=3)
    assert resp is not None
    frames = _frames(await _read_response(resp))

    assert built["message"] == "top news today"
    assert built["kwargs"]["general"] is True
    assert built["kwargs"]["finance"] is False
    assert built["commit"] == ("sess-skill", "data_card", 3, "top news today")
    assert captured == ["top news today"]

    chunk = next(f for f in frames if f.get("type") == "chunk")
    assert chunk["content"] == "First sentence. Second sentence."
    assert chunk["widget_id"] == "news-1"
    assert frames[-1]["type"] == "done"
    assert persisted == ["First sentence. Second sentence."]
    assert turns[0][0][2] == "jarvis-skill:news"
    assert turns[0][0][3][0][3] == main._widget_detail(
        {"title": "Top News", "answer": "First sentence. Second sentence. Third sentence.",
         "items": _NEWS_ITEMS})


@pytest.mark.asyncio
async def test_try_handle_degraded_news_falls_back_without_commit(monkeypatch):
    import app.main as main

    async def fake_news(message, **kwargs):
        return {"title": "Top News", "answer": "No headlines came back.", "items": []}

    called = []
    monkeypatch.setattr(main, "build_news_card", fake_news)
    monkeypatch.setattr(js, "commit_widget_to_canvas",
                        lambda *a, **k: called.append(True))
    monkeypatch.setattr(js, "_fallback_to_harness", _fake_harness)
    resp = await js.try_handle_jarvis_skill(_req("top news today"), req_seq=4)
    assert resp is not None
    frames = _frames(await _read_response(resp))
    assert not called
    assert any(f.get("type") == "chunk" and f.get("content") == "agent fallback" for f in frames)
    assert frames[-1]["type"] == "done"


@pytest.mark.asyncio
async def test_try_handle_degraded_recipe_falls_back_without_commit(monkeypatch):
    async def fake_answer(message, **kwargs):
        return {"title": "Pizza", "answer": "I couldn't find anything for pizza."}

    called = []
    monkeypatch.setattr(js, "build_recipe_card", fake_answer)
    monkeypatch.setattr(js, "commit_widget_to_canvas",
                        lambda *a, **k: called.append(True))
    monkeypatch.setattr(js, "_fallback_to_harness", _fake_harness)
    resp = await js.try_handle_jarvis_skill(_req("give me a pizza recipe"), req_seq=5)
    assert resp is not None
    frames = _frames(await _read_response(resp))
    assert not called
    assert any(f.get("type") == "chunk" and f.get("content") == "agent fallback" for f in frames)
    assert frames[-1]["type"] == "done"


@pytest.mark.asyncio
async def test_try_handle_valid_recipe_commits(monkeypatch):
    async def fake_answer(message, **kwargs):
        return {"title": "Pizza", "answer": _RECIPE_ANSWER, "items": _NEWS_ITEMS}

    async def fake_commit(session_id, widget_type, config, *, req_seq=0, user_message=""):
        return ("recipe-1", 'data: {"type": "component", "widget_id": "recipe-1"}\n\n',
                widget_type, config)

    monkeypatch.setattr(js, "build_recipe_card", fake_answer)
    monkeypatch.setattr(js, "commit_widget_to_canvas", fake_commit)
    monkeypatch.setattr(js, "_persist_ui_reply", lambda *a, **k: None)
    monkeypatch.setattr(js, "record_turn", lambda *a, **k: None)
    resp = await js.try_handle_jarvis_skill(_req("give me a pizza recipe"), req_seq=6)
    assert resp is not None
    frames = _frames(await _read_response(resp))
    assert any(f.get("type") == "component" and f.get("widget_id") == "recipe-1" for f in frames)
    assert frames[-1]["type"] == "done"


@pytest.mark.asyncio
async def test_try_handle_commit_failure_falls_back_not_error(monkeypatch):
    import app.main as main

    async def fake_news(message, **kwargs):
        return {"title": "Top News", "answer": "Sentence one. Sentence two.",
                "items": _NEWS_ITEMS}

    async def bad_commit(*args, **kwargs):
        raise RuntimeError("hydration failed")

    monkeypatch.setattr(main, "build_news_card", fake_news)
    monkeypatch.setattr(js, "commit_widget_to_canvas", bad_commit)
    monkeypatch.setattr(js, "_fallback_to_harness", _fake_harness)
    resp = await js.try_handle_jarvis_skill(_req("top news today"), req_seq=10)
    assert resp is not None
    frames = _frames(await _read_response(resp))
    assert not any(f.get("type") == "error" for f in frames)
    assert any(f.get("type") == "chunk" and f.get("content") == "agent fallback" for f in frames)
    assert frames[-1]["type"] == "done"


@pytest.mark.asyncio
async def test_try_handle_chart_falls_back_to_harness_when_builder_empty(monkeypatch):
    import app.main as main

    seen = {}

    async def fake_router(spec, session_id, message):
        seen["spec"] = spec
        seen["session_id"] = session_id
        seen["message"] = message
        return None

    monkeypatch.setattr(main, "build_router_widget", fake_router)
    monkeypatch.setattr(js, "_fallback_to_harness", _fake_harness)
    req_message = "show me a chart of bitcoin price"
    resp = await js.try_handle_jarvis_skill(_req(req_message), req_seq=2)
    assert resp is not None
    frames = _frames(await _read_response(resp))
    assert seen["spec"] == {"type": "crypto", "query": req_message}
    assert seen["session_id"] == "sess-skill"
    assert seen["message"] == req_message
    assert frames[0]["type"] == "debug"
    assert any(f.get("type") == "chunk" and f.get("content") == "agent fallback" for f in frames)
    assert frames[-1]["type"] == "done"


@pytest.mark.asyncio
async def test_try_handle_chart_range_supported_passes_spec_and_commits(monkeypatch):
    import app.main as main

    seen = {}
    cfg = {
        "title": "NVDA vs SPY — 1y % change",
        "range": "1y",
        "chart": {"type": "line", "data": {"labels": ["Jan", "Feb"], "datasets": [
            {"label": "NVDA", "data": [0.0, 4.2]}, {"label": "SPY", "data": [0.0, 1.1]},
        ]}},
    }

    async def fake_router(spec, session_id, message):
        seen["spec"] = spec
        return ("chart", "stock-compare", cfg)

    async def fake_commit(session_id, widget_type, config, *, req_seq=0, user_message=""):
        seen["commit"] = (widget_type, config)
        return ("chart-1", 'data: {"type": "component", "widget_id": "chart-1"}\n\n',
                widget_type, config)

    monkeypatch.setattr(main, "build_router_widget", fake_router)
    monkeypatch.setattr(js, "commit_widget_to_canvas", fake_commit)
    monkeypatch.setattr(js, "_persist_ui_reply", lambda *a, **k: None)
    monkeypatch.setattr(js, "record_turn", lambda *a, **k: None)
    message = "show me a chart of NVDA vs SPY over the last year"
    resp = await js.try_handle_jarvis_skill(_req(message), req_seq=11)
    assert resp is not None
    frames = _frames(await _read_response(resp))
    assert seen["spec"] == {"type": "stock", "query": message, "range": "1y"}
    assert seen["commit"] == ("chart", cfg)
    chunk = next(f for f in frames if f.get("type") == "chunk")
    assert chunk["widget_id"] == "chart-1"
    assert frames[-1]["type"] == "done"


@pytest.mark.asyncio
async def test_try_handle_chart_range_unsupported_falls_back(monkeypatch):
    import app.main as main

    seen = {}

    async def fake_router(spec, session_id, message):
        seen["spec"] = spec
        return ("stock_card", "stock", {"symbol": "NVDA", "range": "1mo",
                                        "labels": ["Jan"], "values": [100.0]})

    monkeypatch.setattr(main, "build_router_widget", fake_router)
    monkeypatch.setattr(js, "_fallback_to_harness", _fake_harness)
    resp = await js.try_handle_jarvis_skill(
        _req("show me a chart of NVDA vs SPY over the last year"), req_seq=12)
    assert resp is not None
    frames = _frames(await _read_response(resp))
    assert seen["spec"]["range"] == "1y"
    assert any(f.get("type") == "chunk" and f.get("content") == "agent fallback" for f in frames)
    assert frames[-1]["type"] == "done"


@pytest.mark.asyncio
async def test_try_handle_chart_crypto_range_normalized_passes_spec(monkeypatch):
    import app.main as main

    seen = {}
    cfg = {
        "title": "Bitcoin — 30d",
        "range": "30d",
        "chart": {"type": "line", "data": {"labels": ["Jan", "Feb"], "datasets": [
            {"label": "BTC", "data": [1.0, 2.0]},
        ]}},
    }

    async def fake_router(spec, session_id, message):
        seen["spec"] = spec
        return ("crypto_card", "crypto", cfg)

    async def fake_commit(session_id, widget_type, config, *, req_seq=0, user_message=""):
        seen["commit"] = (widget_type, config)
        return ("crypto-1", 'data: {"type": "component", "widget_id": "crypto-1"}\n\n',
                widget_type, config)

    monkeypatch.setattr(main, "build_router_widget", fake_router)
    monkeypatch.setattr(js, "commit_widget_to_canvas", fake_commit)
    monkeypatch.setattr(js, "_persist_ui_reply", lambda *a, **k: None)
    monkeypatch.setattr(js, "record_turn", lambda *a, **k: None)
    message = "show me a chart of bitcoin over the last month"
    resp = await js.try_handle_jarvis_skill(_req(message), req_seq=13)
    assert resp is not None
    frames = _frames(await _read_response(resp))
    assert seen["spec"] == {"type": "crypto", "query": message, "range": "30d"}
    assert seen["commit"] == ("crypto_card", cfg)
    assert frames[-1]["type"] == "done"


@pytest.mark.asyncio
async def test_try_handle_unrecognized_explicit_range_defers_without_fetch(monkeypatch):
    import app.main as main

    called = []

    async def fail_router(*args, **kwargs):
        called.append(True)
        return None

    monkeypatch.setattr(main, "build_router_widget", fail_router)
    resp = await js.try_handle_jarvis_skill(
        _req("show me a chart of NVDA over the last two years"), req_seq=14)
    assert resp is None
    assert called == []


@pytest.mark.asyncio
async def test_mixed_ticker_comparison_defers_and_lowercase_ticker_resolves(monkeypatch):
    import app.main as main

    seen = []

    async def fake_router(spec, session_id, message):
        seen.append(spec)
        return ("stock_card", "stock", {"symbol": "NVDA", "labels": ["Jan"], "values": [100.0]})

    monkeypatch.setattr(main, "build_router_widget", fake_router)
    monkeypatch.setattr(js, "_fallback_to_harness", _fake_harness)
    for mixed in ("chart NVDA vs Apple", "chart nvda and Apple", "chart nvda, Apple"):
        resp = await js.try_handle_jarvis_skill(_req(mixed), req_seq=15)
        assert resp is not None
        frames = _frames(await _read_response(resp))
        assert seen == [], mixed
        assert any(f.get("content") == "agent fallback" for f in frames), mixed

    async def fake_commit(session_id, widget_type, config, *, req_seq=0, user_message=""):
        return ("s-1", 'data: {"type": "component", "widget_id": "s-1"}\n\n', widget_type, config)

    monkeypatch.setattr(js, "commit_widget_to_canvas", fake_commit)
    monkeypatch.setattr(js, "_persist_ui_reply", lambda *a, **k: None)
    monkeypatch.setattr(js, "record_turn", lambda *a, **k: None)
    resp2 = await js.try_handle_jarvis_skill(_req("chart nvda"), req_seq=16)
    assert resp2 is not None
    _frames(await _read_response(resp2))
    assert seen == [{"type": "stock", "query": "NVDA"}]


def test_recipe_reply_without_overview_never_reads_ingredient_list():
    cfg = {
        "title": "Homemade Pizza",
        "answer": "## Ingredients\n- 2 cups flour\n- 1 cup water\n## Steps\n1. Mix.\n2. Bake.",
    }
    reply = js._canvas_reply({"skill": "recipe"}, "data_card", cfg, "pizza recipe")
    assert "cups flour" not in reply.lower()
    assert "pizza" in reply.lower()
