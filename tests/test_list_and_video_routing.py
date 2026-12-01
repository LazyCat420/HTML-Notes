"""List/video routing guards + no-blank-list contract.

Measured live on 2026-12-01: "list of jackie chan movies worth watching" hit the
deterministic list lane and committed a blank checklist. Three causes:
  * VIDEO_ASK_RE lacked plural "movies", so the ask never read as a video ask;
  * LIST_INTENT_RE's bare `\\blists?\\b` matched any "list of X";
  * build_list_config failed open to {"title": "Checklist", "items": []} when
    fast_llm_json could not reach a model.

These pin the fixed behaviour: the ask goes to the video lane, list asks keep
their lane, and a list that cannot be written is an error frame — never a blank
checklist committed to the canvas.
"""
import json
import os

import pytest
from fastapi.testclient import TestClient

os.environ.setdefault("DATABASE_URL", "data/test_list_routing.db")

from app import main as m
from app import config
from app import config_builders as cb
from app import database
from app.main import app
from app.config_builders import ListBuildUnavailable, build_list_config

client = TestClient(app)
EMPTY = '<div id="dashboard-grid" class="dashboard-grid"></div>'


def _events(sse, kind):
    out = []
    for line in sse.split("\n"):
        line = line.strip()
        if line.startswith("data: "):
            try:
                ev = json.loads(line[6:])
            except Exception:
                continue
            if ev.get("type") == kind:
                out.append(ev)
    return out


def _seed(session_id):
    database.init_db()
    conn = database.get_connection()
    cur = conn.cursor()
    cur.execute("DELETE FROM chat_messages WHERE session_id = ?", (session_id,))
    cur.execute("DELETE FROM chat_sessions WHERE id = ?", (session_id,))
    cur.execute("INSERT INTO chat_sessions (id, title, created_at) VALUES (?, ?, ?)",
                (session_id, "List routing", "2026-12-01T00:00:00Z"))
    conn.commit()
    conn.close()


# ── VIDEO_ASK_RE: plural movies ─────────────────────────────────────────────

@pytest.mark.parametrize("text", [
    "list of jackie chan movies worth watching",
    "jackie chan movies worth watching",
    "play a video of a clock",
])
def test_video_ask_matches_movies(text):
    assert m.VIDEO_ASK_RE.search(text), text


def test_video_ask_ignores_plain_clock():
    assert not m.VIDEO_ASK_RE.search("add a clock widget")


# ── LIST_INTENT_RE: no bare "list of X" ─────────────────────────────────────

def test_list_intent_does_not_match_bare_list_of():
    assert not m.LIST_INTENT_RE.search("list of jackie chan movies worth watching")


@pytest.mark.parametrize("text", [
    "give me a grocery list",
    "make a shopping list for tacos",
    "add a checklist",
    "to-do list",
    "watchlist",
])
def test_real_list_asks_still_match(text):
    assert m.LIST_INTENT_RE.search(text), text


# ── build_list_config: raise instead of a blank checklist ───────────────────

@pytest.mark.asyncio
async def test_build_list_raises_on_none(monkeypatch):
    async def fake(_prompt):
        return None
    monkeypatch.setattr(cb, "fast_llm_json", fake)
    with pytest.raises(ListBuildUnavailable):
        await build_list_config("give me a grocery list")


@pytest.mark.asyncio
async def test_build_list_raises_on_empty_items(monkeypatch):
    async def fake(_prompt):
        return {"title": "x", "items": []}
    monkeypatch.setattr(cb, "fast_llm_json", fake)
    with pytest.raises(ListBuildUnavailable):
        await build_list_config("give me a grocery list")


@pytest.mark.asyncio
async def test_build_list_returns_title_and_items(monkeypatch):
    async def fake(_prompt):
        return {"title": "T", "items": ["a", "b"]}
    monkeypatch.setattr(cb, "fast_llm_json", fake)
    result = await build_list_config("give me a grocery list")
    assert result["title"] == "T"
    assert result["items"] == ["a", "b"]


# ── route: unavailable builder emits an error, commits nothing ──────────────

def test_unavailable_list_builder_never_commits_a_blank_widget(monkeypatch):
    session = "test-session-list-routing"
    _seed(session)

    async def fake(_prompt):
        return None
    monkeypatch.setattr(cb, "fast_llm_json", fake)

    res = client.post("/session/message", json={
        "session_id": session, "message": "give me a grocery list for tacos",
        "provider": "vllm", "model": "nemotron35", "current_canvas": EMPTY})

    errors = _events(res.text, "error")
    assert any(e.get("code") == "LIST_BUILD_UNAVAILABLE" for e in errors), res.text
    assert not _events(res.text, "component"), res.text


# ── Jetson endpoint is in the default pool ──────────────────────────────────

def test_jetson_endpoint_in_default_cluster():
    assert "http://10.0.0.30:8000" in config._DEFAULT_CLUSTER_ENDPOINTS
