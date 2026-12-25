"""Tests for the deterministic JARVIS skill fast path (no live network)."""
from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

# Import app.main before any sibling test module imports config_builders first
# (the legacy wildcard imports are order-sensitive).
import app.main  # noqa: F401 — preload before order-sensitive wildcard imports
import app.harness.jarvis_skills as js
from app.harness.hooks import CommittedWidget


def _frames(text: str) -> list:
    frames = []
    for block in text.split("\n\n"):
        line = block.strip()
        if line.startswith("data: "):
            frames.append(json.loads(line[6:]))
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


@pytest.mark.parametrize("prompt", [
    "news for the day please",
    "top news today",
    "latest news",
    "business news",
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
])
def test_classify_recipe_prompts(prompt):
    skill = js.classify(prompt)
    assert skill is not None
    assert skill["skill"] == "recipe"
    assert skill["widget_type"] == "data_card"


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


def test_classify_happened_in_news_phrase_is_general_news():
    skill = js.classify("what happened in the news today")
    assert skill is not None
    assert skill["skill"] == "news"
    assert skill["ask"].general is True
    assert skill["ask"].category == ""


@pytest.mark.parametrize("prompt", [
    "good morning",
    "find me a video",
    "play a video",
    "top movies of 2026",
    "what is the price of milk",
    "stock news for the day please",
])
def test_classify_negative_prompts_fall_back(prompt):
    assert js.classify(prompt) is None


@pytest.mark.asyncio
async def test_try_handle_music_play_some_jazz(monkeypatch):
    calls = {}

    async def fake_music_play(args, ctx):
        calls["args"] = args
        calls["ctx"] = ctx
        ctx.emit_raw_sse('data: {"type": "component", "widget_id": "music-player"}\n\n')
        ctx.canvas_mutated = True
        ctx.committed_widgets.append(
            CommittedWidget("music-player", "mini_music_player", "Jazz", {})
        )
        return {
            "success": True,
            "widget_id": "music-player",
            "label": "jazz",
            "first_track": {"title": "Blue in Green", "artist": "Miles Davis"},
        }

    persisted, turns = [], []
    monkeypatch.setattr(js, "_music_play", fake_music_play)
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


@pytest.mark.asyncio
async def test_try_handle_normal_query_returns_none():
    assert await js.try_handle_jarvis_skill(_req("good morning"), req_seq=1) is None


@pytest.mark.asyncio
async def test_try_handle_news_builds_commits_and_streams(monkeypatch):
    import app.main as main

    built = {}

    async def fake_news(message, **kwargs):
        built["message"] = message
        built["kwargs"] = kwargs
        return {
            "title": "Top News",
            "answer": "First sentence. Second sentence. Third sentence.",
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

    chunk = next(f for f in frames if f.get("type") == "chunk")
    assert chunk["content"] == "First sentence. Second sentence."
    assert chunk["widget_id"] == "news-1"
    assert frames[-1]["type"] == "done"
    assert persisted == ["First sentence. Second sentence."]
    assert turns[0][0][2] == "jarvis-skill:news"


@pytest.mark.asyncio
async def test_try_handle_chart_falls_back_to_harness_when_builder_empty(monkeypatch):
    import app.main as main

    async def fake_router(spec, session_id, message):
        assert spec == {"type": "crypto", "query": "show me a chart of bitcoin price"}
        return None

    async def fake_fallback(req, req_seq):
        assert req_seq == 2
        yield 'data: {"type": "chunk", "content": "agent fallback"}\n\n'
        yield 'data: {"type": "done"}\n\n'

    monkeypatch.setattr(main, "build_router_widget", fake_router)
    monkeypatch.setattr(js, "_fallback_to_harness", fake_fallback)
    resp = await js.try_handle_jarvis_skill(
        _req("show me a chart of bitcoin price"), req_seq=2
    )
    assert resp is not None
    frames = _frames(await _read_response(resp))
    assert frames[0]["type"] == "debug"
    assert any(f.get("type") == "chunk" and f.get("content") == "agent fallback" for f in frames)
    assert frames[-1]["type"] == "done"
