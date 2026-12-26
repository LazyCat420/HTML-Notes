"""Regression tests for news and routing acceptance script debug frames."""
import pytest

import app.main  # noqa: F401  (preserve existing app import order)
from scripts.news_check import _is_news_debug
from scripts.routing_eval import route_from_debug, score


@pytest.mark.parametrize("frame", [
    {"type": "debug", "path": "fast-path", "id_prefix": "news",
     "widget_type": "data_card", "query": "news please"},
    {"type": "debug", "path": "fast-path", "id_prefix": "stock-news",
     "widget_type": "data_card", "query": "NVDA stock news"},
    {"type": "debug", "path": "jarvis-skill", "skill": "news",
     "widget_type": "data_card", "query": "news please"},
    {"type": "debug", "path": "jarvis-skill", "skill": "stock_news",
     "widget_type": "data_card", "query": "NVDA stock news"},
])
def test_news_debug_accepts_legacy_and_jarvis_skill(frame):
    assert _is_news_debug(frame) is True


@pytest.mark.parametrize("frame", [
    {"type": "debug", "path": "fast-path", "id_prefix": "music",
     "widget_type": "mini_music_player", "query": "jazz"},
    {"type": "debug", "path": "jarvis-skill", "skill": "recipe",
     "widget_type": "data_card", "query": "pasta recipe"},
    {"type": "debug", "path": "jarvis-skill", "skill": "news",
     "widget_type": "mini_music_player", "query": "news please"},
    {"type": "debug", "path": "jarvis-skill", "skill": "news",
     "query": "news please"},
])
def test_news_debug_rejects_other_routes(frame):
    assert _is_news_debug(frame) is False


def test_routing_maps_jarvis_skill_news_frame():
    debug = {"type": "debug", "path": "jarvis-skill", "skill": "news",
             "widget_type": "data_card", "query": "news please"}
    got_type, got_query, got_live = route_from_debug(debug)
    ok, parts = score(
        {"m": "news please", "type": "news", "subject": ""},
        got_type, "", got_query, got_live)
    assert (got_type, got_query, got_live) == ("news", "news please", None)
    assert ok is True and parts["type"] is True


def test_routing_maps_jarvis_skill_stock_news_frame():
    debug = {"type": "debug", "path": "jarvis-skill", "skill": "stock_news",
             "widget_type": "data_card", "query": "NVDA stock news"}
    got_type, got_query, got_live = route_from_debug(debug)
    ok, _ = score(
        {"m": "NVDA stock news", "type": "stock_news", "subject": "nvda"},
        got_type, "", got_query, got_live)
    assert (got_type, got_query) == ("stock_news", "NVDA stock news")
    assert ok is True


def test_routing_maps_jarvis_skill_music_frame():
    debug = {"type": "debug", "path": "jarvis-skill", "skill": "music",
             "widget_type": "mini_music_player", "query": "play buckethead music",
             "kind": "artist"}
    got_type, got_query, got_live = route_from_debug(debug)
    ok, _ = score(
        {"m": "play buckethead music", "type": "music", "kind": "artist",
         "subject": "buckethead"},
        got_type, debug["kind"], got_query, got_live)
    assert (got_type, got_query) == ("music", "play buckethead music")
    assert ok is True


def test_routing_maps_jarvis_skill_music_widget_without_skill():
    debug = {"type": "debug", "path": "jarvis-skill",
             "widget_type": "mini_music_player", "query": "play jazz music"}
    got_type, got_query, _ = route_from_debug(debug)
    assert (got_type, got_query) == ("music", "play jazz music")


def test_routing_preserves_legacy_frames():
    fast = {"type": "debug", "path": "fast-path", "id_prefix": "stock-news",
            "widget_type": "data_card", "query": "NVDA stock news"}
    assert route_from_debug(fast) == ("stock_news", "NVDA stock news", None)
    music = {"type": "debug", "path": "fast-path", "id_prefix": "music",
             "widget_type": "mini_music_player", "query": "jazz"}
    assert route_from_debug(music) == ("music", "jazz", None)
    router = {"type": "debug", "path": "router", "widgets": ["news"],
              "queries": ["ukraine war"], "modifiers": [{"live": False}]}
    assert route_from_debug(router) == ("news", "ukraine war", False)
    assert route_from_debug({"type": "debug", "path": "agent"}) == (
        "agent", "", None)
