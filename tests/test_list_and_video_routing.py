"""List/video routing guards + no-blank-list contract.

Measured live on 2026-12-01: "list of jackie chan movies worth watching" hit the
deterministic list lane and committed a blank checklist. Three causes:
  * VIDEO_ASK_RE lacked plural "movies", so the ask never read as a video ask;
  * the list lane was reachable for a media ask, because nothing kept a bare
    "list of X movies" out of it;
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
from app import database
from app.main import app
from app.list_config import ListBuildUnavailable, build_list_config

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

def test_override_does_not_fire_for_a_bare_list_of_movies():
    # LIST_INTENT_RE accepts the generic "list of X"; the override does not, so a
    # media "list of X movies" ask stays in the video lane.
    from app.routes.fast_path import list_overrides_video
    assert not list_overrides_video("list of jackie chan movies worth watching")


@pytest.mark.parametrize("text", [
    "give me a grocery list",
    "make a shopping list for tacos",
    "add a checklist",
    "to-do list",
    "to do list for moving",
    "make me a list of chores",
    "the guest list",
    "gift list ideas",
    "watchlist",
    "make me a list of baby names",
    "start a new list",
    "christmas list",
    "list of baby names",
    "i need a list for my camping trip",
    "add a list",
    "build me a list for costco",
    "camping list",
    "draft a list for the party",
])
def test_real_list_asks_still_match(text):
    assert m.LIST_INTENT_RE.search(text), text


# ── build_list_config: raise instead of a blank checklist ───────────────────

@pytest.mark.asyncio
async def test_build_list_raises_on_none(monkeypatch):
    async def fake(_prompt):
        return None
    monkeypatch.setattr(m, "fast_llm_json", fake)
    with pytest.raises(ListBuildUnavailable):
        await build_list_config("give me a grocery list")


@pytest.mark.asyncio
async def test_build_list_raises_on_empty_items(monkeypatch):
    async def fake(_prompt):
        return {"title": "x", "items": []}
    monkeypatch.setattr(m, "fast_llm_json", fake)
    with pytest.raises(ListBuildUnavailable):
        await build_list_config("give me a grocery list")


@pytest.mark.asyncio
async def test_build_list_returns_title_and_items(monkeypatch):
    async def fake(_prompt):
        return {"title": "T", "items": ["a", "b"]}
    monkeypatch.setattr(m, "fast_llm_json", fake)
    result = await build_list_config("give me a grocery list")
    assert result["title"] == "T"
    assert result["items"] == ["a", "b"]


# ── route: unavailable builder emits an error, commits nothing ──────────────

def test_unavailable_list_builder_never_commits_a_blank_widget(monkeypatch):
    session = "test-session-list-routing"
    _seed(session)

    async def fake(_prompt):
        return None
    monkeypatch.setattr(m, "fast_llm_json", fake)

    res = client.post("/session/message", json={
        "session_id": session, "message": "give me a grocery list for tacos",
        "provider": "vllm", "model": "nemotron35", "current_canvas": EMPTY})

    errors = _events(res.text, "error")
    assert any(e.get("code") == "LIST_BUILD_UNAVAILABLE" for e in errors), res.text
    assert not _events(res.text, "component"), res.text


# ── Jetson endpoint is in the default pool ──────────────────────────────────

def test_jetson_endpoint_in_default_cluster():
    assert "http://10.0.0.30:8000" in config.VLLM_ENDPOINTS, config.VLLM_ENDPOINTS
    assert any("10.0.0.30" in u for u in m._configured_vllm_urls()), \
        m._configured_vllm_urls()


# ── route: the headline ask reaches the video lane, never a checklist ───────

def test_movies_list_ask_goes_to_video_lane(patch_server):
    session = "test-session-movies-video"
    _seed(session)

    async def search(query, limit=10, order="relevance", **kw):
        return [{"video_id": "abc123", "title": "Jackie Chan",
                 "channel": "Movies", "duration": "10:00"}]
    patch_server("search_youtube_videos", search)
    patch_server("filter_blocked_videos", lambda hits: hits)

    res = client.post("/session/message", json={
        "session_id": session,
        "message": "list of jackie chan movies worth watching",
        "provider": "vllm", "model": "nemotron35", "current_canvas": EMPTY})

    debug = _events(res.text, "debug")
    assert any(d.get("widget_type") == "youtube_player" for d in debug), res.text
    components = _events(res.text, "component")
    assert components, res.text
    assert not any("checklistWidget" in (c.get("content") or "")
                   or 'data-widget-type="checklist"' in (c.get("content") or "")
                   for c in components), res.text


def test_movies_list_ask_with_no_hits_never_commits_checklist(patch_server):
    session = "test-session-movies-empty"
    _seed(session)

    async def empty(query, limit=10, order="relevance", **kw):
        return []

    async def reply(*a, **k):
        return {"reply": "Here are some picks."}

    patch_server("search_youtube_videos", empty)
    patch_server("filter_blocked_videos", lambda hits: hits)
    patch_server("route_with_llm", reply)

    res = client.post("/session/message", json={
        "session_id": session,
        "message": "list of jackie chan movies worth watching",
        "provider": "vllm", "model": "nemotron35", "current_canvas": EMPTY})

    # An empty search may fall through to the router and render an "answer"
    # card, but it must never become a blank checklist.
    components = _events(res.text, "component")
    assert components, res.text
    assert not any("checklistWidget" in (c.get("content") or "")
                   or 'data-widget-type="checklist"' in (c.get("content") or "")
                   for c in components), res.text


# ── route: an explicit list signal beats the bare "movies" noun ─────────────

def test_watchlist_of_movies_is_a_checklist(patch_server):
    session = "test-session-movies-watchlist"
    _seed(session)

    async def fake_items(_prompt):
        return {"title": "Horror Watchlist", "items": ["The Thing", "Alien"]}
    patch_server("fast_llm_json", fake_items)

    res = client.post("/session/message", json={
        "session_id": session, "message": "make a watchlist of horror movies",
        "provider": "vllm", "model": "nemotron35", "current_canvas": EMPTY})

    debug = _events(res.text, "debug")
    assert any(d.get("widget_type") == "checklist" for d in debug), res.text
    assert any('data-widget-type="checklist"' in (c.get("content") or "")
               for c in _events(res.text, "component")), res.text


# ── the override is narrow: only the bare "movies" noun loses to a list ─────

@pytest.mark.parametrize("text,expected", [
    ("make a watchlist of horror movies", True),
    ("make a watch list of horror movies", True),
    ("add rush hour to my movies list", True),
    ("trailer for the bucket list", False),
    ("youtube video about grocery shopping on a budget", False),
    ("packing video for a europe trip", False),
    ("add a youtube video of cats to my dashboard", False),
    ("list of jackie chan movies worth watching", False),
    ("watch a jackie chan movie", False),
    ("make a list of movies to watch", True),
    ("list of movies to watch", True),
    ("add the truman show to my movies list", True),
    ("add child's play to my movies list", True),
    ("remove alien from my movies list", True),
    ("cross the marvel movies off my watchlist", True),
])
def test_list_override_is_narrow(text, expected):
    from app.routes.fast_path import list_overrides_video
    assert list_overrides_video(text) is expected, text


@pytest.mark.parametrize("text", [
    "how to do a kickflip",
    "things to do in tokyo",
    "what is there to do tonight",
    "how do i split chores with my roommate",
    "how to list files in linux",
    "can you list the files",
    "i list files",
])
def test_incidental_phrases_are_not_list_asks(text):
    assert not m.LIST_INTENT_RE.search(text), text


def test_trailer_for_a_bucket_list_stays_video(patch_server):
    session = "test-session-trailer"
    _seed(session)

    async def search(query, limit=10, order="relevance", **kw):
        return [{"video_id": "tr1", "title": "The Bucket List Trailer",
                 "channel": "Movies"}]
    patch_server("search_youtube_videos", search)
    patch_server("filter_blocked_videos", lambda hits: hits)

    res = client.post("/session/message", json={
        "session_id": session, "message": "trailer for the bucket list",
        "provider": "vllm", "model": "nemotron35", "current_canvas": EMPTY})

    assert any(d.get("widget_type") == "youtube_player"
               for d in _events(res.text, "debug")), res.text
    assert not any('data-widget-type="checklist"' in (c.get("content") or "")
                   for c in _events(res.text, "component")), res.text


def test_watch_list_two_words_is_a_checklist(patch_server):
    session = "test-session-watch-list-spaced"
    _seed(session)

    async def fake_items(_prompt):
        return {"title": "Horror Watch List", "items": ["The Thing"]}
    patch_server("fast_llm_json", fake_items)

    res = client.post("/session/message", json={
        "session_id": session, "message": "make a watch list of horror movies",
        "provider": "vllm", "model": "nemotron35", "current_canvas": EMPTY})

    assert any(d.get("widget_type") == "checklist"
               for d in _events(res.text, "debug")), res.text


def test_add_to_movies_list_with_no_checklist_creates_a_list(patch_server):
    session = "test-session-movies-list-edit-empty"
    _seed(session)

    async def fake_items(_prompt):
        return {"title": "Movies List", "items": ["Rush Hour"]}
    patch_server("fast_llm_json", fake_items)

    res = client.post("/session/message", json={
        "session_id": session, "message": "add rush hour to my movies list",
        "provider": "vllm", "model": "nemotron35", "current_canvas": EMPTY})

    assert any(d.get("widget_type") == "checklist"
               for d in _events(res.text, "debug")), res.text
    assert not any(d.get("widget_type") == "youtube_player"
                   for d in _events(res.text, "debug")), res.text
    assert any('data-widget-type="checklist"' in (c.get("content") or "")
               and "Rush Hour" in (c.get("content") or "")
               for c in _events(res.text, "component")), res.text


def test_item_removal_on_a_movies_list_edits_in_place(patch_server):
    session = "test-session-movies-item-remove"
    _seed(session)

    async def fake_items(_prompt):
        return {"title": "Movies List", "items": ["Alien", "Rush Hour"]}
    patch_server("fast_llm_json", fake_items)

    first = client.post("/session/message", json={
        "session_id": session, "message": "make a movies list",
        "provider": "vllm", "model": "nemotron35", "current_canvas": EMPTY})
    assert any(d.get("widget_type") == "checklist"
               for d in _events(first.text, "debug")), first.text
    canvas = next((c.get("content") for c in _events(first.text, "component")), "")

    async def fake_remove(_prompt, _title, _items):
        return {"title": "Movies List", "items": ["Rush Hour"]}
    patch_server("build_list_remove_config", fake_remove)

    second = client.post("/session/message", json={
        "session_id": session, "message": "remove alien from my movies list",
        "provider": "vllm", "model": "nemotron35", "current_canvas": canvas})
    assert any(d.get("widget_type") == "checklist"
               for d in _events(second.text, "debug")), second.text
    content = next((c.get("content") for c in _events(second.text, "component")), None)
    assert content and 'data-widget-type="checklist"' in content, second.text
    assert "Rush Hour" in content and "Alien" not in content, second.text


def test_list_of_movies_to_watch_is_a_checklist(patch_server):
    session = "test-session-movies-to-watch"
    _seed(session)

    async def fake_items(_prompt):
        return {"title": "Movies To Watch", "items": ["Heat", "Alien"]}
    patch_server("fast_llm_json", fake_items)

    res = client.post("/session/message", json={
        "session_id": session, "message": "list of movies to watch",
        "provider": "vllm", "model": "nemotron35", "current_canvas": EMPTY})

    assert any(d.get("widget_type") == "checklist"
               for d in _events(res.text, "debug")), res.text
    assert not any(d.get("widget_type") == "youtube_player"
                   for d in _events(res.text, "debug")), res.text
    assert any('data-widget-type="checklist"' in (c.get("content") or "")
               and "Heat" in (c.get("content") or "")
               for c in _events(res.text, "component")), res.text
