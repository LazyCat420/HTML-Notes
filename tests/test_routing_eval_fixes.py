"""Regression tests for routing_eval JARVIS music and type scoring."""
import html
import json
import sys
import types

import pytest

from scripts.routing_eval import route_from_debug, run_system, score

MUSIC_DEBUG = {
    "type": "debug", "path": "jarvis-skill", "skill": "music",
    "widget_type": "mini_music_player", "query": "play jazz music",
}
MUSIC_ROW = {"m": "play jazz music", "type": "music", "kind": "genre", "subject": "jazz"}


def _lines(events):
    return ["data: " + json.dumps(ev) for ev in events]


class _StubResponse:
    def __init__(self, lines):
        self._lines = lines

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def iter_lines(self):
        return iter(self._lines)


class _StubClient:
    def __init__(self, lines):
        self._lines = lines

    def stream(self, *args, **kwargs):
        return _StubResponse(self._lines)


def _install_stream(monkeypatch, events):
    import fastapi.testclient as testclient

    stub_client = _StubClient(_lines(events))
    monkeypatch.setattr(testclient, "TestClient", lambda app: stub_client)
    monkeypatch.setitem(sys.modules, "app.main", types.SimpleNamespace(app=None))


def _component(cfg):
    encoded = html.escape(json.dumps(cfg), quote=True)
    body = (
        '<div id="music-player" class="widget-container music-widget-root" '
        f'data-hn-config="{encoded}" x-data="musicPlayerWidget({{}})"></div>'
    )
    return {"type": "component", "content": body}


def test_system_music_error_only_stream_fails(monkeypatch):
    _install_stream(monkeypatch, [
        MUSIC_DEBUG,
        {"type": "error", "content": "Music playback failed."},
        {"type": "done"},
    ])
    result = run_system([MUSIC_ROW])[0]
    assert result["ok"] is False
    assert result["parts"]["player"] is False


def test_system_music_missing_player_component_fails(monkeypatch):
    _install_stream(monkeypatch, [
        MUSIC_DEBUG,
        {"type": "chunk", "content": "Playing music."},
        {"type": "done"},
    ])
    result = run_system([MUSIC_ROW])[0]
    assert result["ok"] is False
    assert result["parts"]["player"] is False


def test_system_music_error_frame_after_player_fails(monkeypatch):
    _install_stream(monkeypatch, [
        MUSIC_DEBUG,
        _component({"genre": "jazz", "kind": "genre", "autoplay": True}),
        {"type": "error", "content": "Music playback failed."},
        {"type": "done"},
    ])
    result = run_system([MUSIC_ROW])[0]
    assert result["ok"] is False
    assert result["parts"]["player"] is False


def test_system_music_valid_player_scores_config_genre_and_kind(monkeypatch):
    _install_stream(monkeypatch, [
        MUSIC_DEBUG,
        _component({"genre": "jazz", "kind": "genre", "autoplay": True}),
        {"type": "done"},
    ])
    result = run_system([MUSIC_ROW])[0]
    assert result["ok"] is True
    assert result["parts"]["player"] is True
    assert result["kind"] == "genre"
    assert result["query"] == "jazz"


def test_system_music_uses_delivered_config_kind_not_debug(monkeypatch):
    debug = dict(MUSIC_DEBUG, query="play buckethead music", kind="artist")
    _install_stream(monkeypatch, [
        debug,
        _component({"genre": "buckethead", "kind": "genre", "autoplay": True}),
        {"type": "done"},
    ])
    row = {"m": "play buckethead music", "type": "music", "kind": "artist",
           "subject": "buckethead"}
    result = run_system([row])[0]
    assert result["kind"] == "genre"
    assert result["parts"]["kind"] is False
    assert result["parts"]["player"] is True
    assert result["ok"] is False


@pytest.mark.parametrize("debug,expected", [
    ({"type": "debug", "path": "jarvis-skill", "skill": "recipe",
      "widget_type": "data_card", "query": "pizza recipe"}, "answer"),
    ({"type": "debug", "path": "jarvis-skill", "skill": "chart",
      "widget_type": "crypto_card", "query": "bitcoin chart"}, "crypto"),
    ({"type": "debug", "path": "jarvis-skill", "skill": "chart",
      "widget_type": "stock_card", "query": "NVDA chart"}, "stock"),
])
def test_route_from_debug_maps_jarvis_recipe_and_chart_types(debug, expected):
    got_type, got_query, got_live = route_from_debug(debug)
    assert (got_type, got_query, got_live) == (expected, debug["query"], None)
    row = {"m": debug["query"], "type": expected, "subject": ""}
    ok, parts = score(row, got_type, "", got_query, got_live)
    assert ok is True and parts["type"] is True


@pytest.mark.parametrize("debug,row", [
    ({"type": "debug", "path": "jarvis-skill", "skill": "recipe",
      "widget_type": "data_card", "query": "pizza recipe"},
     {"m": "pizza recipe", "type": "answer", "subject": "pizza"}),
    ({"type": "debug", "path": "jarvis-skill", "skill": "chart",
      "widget_type": "crypto_card", "query": "bitcoin chart"},
     {"m": "bitcoin chart", "type": "crypto", "subject": "bitcoin"}),
    ({"type": "debug", "path": "jarvis-skill", "skill": "chart",
      "widget_type": "stock_card", "query": "NVDA chart"},
     {"m": "NVDA chart", "type": "stock", "subject": "nvda"}),
])
def test_system_rows_score_recipe_and_chart_router_types(monkeypatch, debug, row):
    _install_stream(monkeypatch, [debug, {"type": "done"}])
    result = run_system([row])[0]
    assert result["ok"] is True
    assert result["type"] == row["type"]
