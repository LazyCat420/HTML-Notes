"""Regression tests verifying codebase class/helper consolidations."""
from __future__ import annotations

import asyncio
import datetime
import json
import pathlib
import httpx
import pytest
import respx

from app import content_quality, main, schemas, youtube_search
from app import canvas_manager
from app.harness import loop as harness_loop, ui_controls
from app.harness.registry import EmptyToolArgs
from app.harness.tools import canvas_tools, notes_apps_tools, trading_tools
from app.presentation.sse.formatter import SSEFormatter
from app.services import search as search_service
from app.services.hub import BaseHubClient, MusicHub, TradingHub, WallgardenHub


def test_empty_tool_args_is_consolidated_across_tool_modules():
    assert canvas_tools.EmptyToolArgs is EmptyToolArgs
    assert notes_apps_tools.EmptyToolArgs is EmptyToolArgs
    assert trading_tools.EmptyToolArgs is EmptyToolArgs
    # Backwards-compatible import aliases must point to the shared EmptyToolArgs class
    assert canvas_tools.EmptyCanvasArgs is EmptyToolArgs
    assert notes_apps_tools.EmptyArgs is EmptyToolArgs
    assert trading_tools.EmptyTradingArgs is EmptyToolArgs


def test_request_schemas_reexported_with_identity():
    for name in schemas.__all__:
        assert getattr(main, name) is getattr(schemas, name), f"app.main.{name} must re-export app.schemas.{name}"


def test_hub_clients_inherit_from_base_hub_client():
    for cls, default_host in (
        (TradingHub, "http://trading.local:8888"),
        (WallgardenHub, "http://wallgarden.local:8007"),
        (MusicHub, "http://music.local:8002"),
    ):
        assert issubclass(cls, BaseHubClient)
        inst = cls(base_url=default_host + "/")
        assert inst.base_url == default_host
        assert isinstance(inst.service_name, str) and inst.service_name


def test_content_quality_uses_shared_sqlite_wal_connection(tmp_path, monkeypatch):
    db_file = str(tmp_path / "quality_wal_check.db")
    monkeypatch.setattr(content_quality, "DATABASE_URL", db_file)
    conn = content_quality.get_connection()
    try:
        mode = conn.execute("PRAGMA journal_mode;").fetchone()[0]
        timeout_ms = conn.execute("PRAGMA busy_timeout;").fetchone()[0]
        fk_enabled = conn.execute("PRAGMA foreign_keys;").fetchone()[0]
        assert str(mode).lower() == "wal"
        assert int(timeout_ms) == 5000
        assert int(fk_enabled) == 1
    finally:
        conn.close()


def test_sse_formatting_consolidated_and_handles_non_json_types():
    assert harness_loop._sse is SSEFormatter.format_event
    assert ui_controls._sse is SSEFormatter.format_event
    frame = SSEFormatter.format_event({"type": "status", "date": datetime.date(2026, 12, 16)})
    assert frame.startswith("data: ") and frame.endswith("\n\n")
    parsed = json.loads(frame[len("data: "):].strip())
    assert parsed["date"] == "2026-12-16"


@pytest.mark.asyncio
async def test_fetch_top_result_page_texts_honors_one_arg_monkeypatch_and_timeout(monkeypatch):
    monkeypatch.setattr(search_service, "_fetch_news_page_text", lambda item: f"body:{item['url']}")
    out = await search_service.fetch_top_result_page_texts(
        [{"url": "https://a.test"}, {"url": "https://b.test"}, {"url": "https://c.test"}],
        limit=2,
        max_chars=1000,
        timeout_s=2.0,
        context_label="unit-test",
    )
    assert out == ["body:https://a.test", "body:https://b.test"]

    async def _slow_fetch(item, max_chars=2500):
        await asyncio.sleep(5.0)
        return "late"

    monkeypatch.setattr(search_service, "_fetch_news_page_text", _slow_fetch)
    timed_out = await search_service.fetch_top_result_page_texts(
        [{"url": "https://slow.test"}],
        limit=1,
        timeout_s=0.05,
        context_label="unit-test-timeout",
    )
    assert timed_out == []


def test_duration_parsers_are_disambiguated():
    assert main.parse_natural_duration_seconds("1 hour 15 minutes") == 4500
    assert main._parse_duration_seconds is main.parse_natural_duration_seconds
    assert not hasattr(youtube_search, "_parse_duration_seconds")
    assert youtube_search._parse_video_duration_seconds('"lengthText":{"simpleText":"1:02:03"}') == 3723
    assert youtube_search._parse_video_duration_seconds('"lengthText":{"simpleText":"6:51"}') == 411


def test_public_keyword_parameter_compatibility():
    video = youtube_search.Video(video_id="abc12345678", id="abc12345678", title="Python Tutorial", views=50000, duration_sec=600)
    intent = youtube_search.Intent(query="Python Tutorial")
    weights = youtube_search.Weights()
    scored = youtube_search.score_video(v=video, intent=intent, w=weights)
    assert scored is video and scored.score > 0
    ranked = youtube_search.score_videos(videos=[video], intent=intent, w=weights)
    assert ranked == [video]
    assert youtube_search.hit_is_short(h={"duration_sec": 45}) is True
    queue: asyncio.Queue = asyncio.Queue()
    canvas_manager._session_event_queues.setdefault("kw-test-session", set()).add(queue)
    canvas_manager.unsubscribe_session_events(session_id="kw-test-session", q=queue)
    assert "kw-test-session" not in canvas_manager._session_event_queues


@pytest.mark.asyncio
@respx.mock
async def test_wallgarden_empty_200_clears_stale_cache():
    hub = WallgardenHub(base_url="http://wallgarden.test:8007")
    hub._state_cache = {"watched": {"vid1": True}}
    hub._state_fetched_at = 0.0
    respx.get("http://wallgarden.test:8007/sync/global").mock(
        return_value=httpx.Response(200, content=b"null", headers={"content-type": "application/json"})
    )
    state = await hub.get_state(force=True)
    assert state == {}
    assert hub._state_cache == {}

    # Malformed non-empty non-dict JSON must preserve existing cache and timestamp
    hub._state_cache = {"watched": {"vid2": True}}
    hub._state_fetched_at = 1234.0
    respx.get("http://wallgarden.test:8007/sync/global").mock(
        return_value=httpx.Response(200, json=["unexpected", "array"])
    )
    preserved = await hub.get_state(force=True)
    assert preserved == {"watched": {"vid2": True}}
    assert hub._state_cache == {"watched": {"vid2": True}}
    assert hub._state_fetched_at == 1234.0


def test_css_theme_variables_and_selectors_retained():
    css = (pathlib.Path(__file__).resolve().parent.parent / "app" / "static" / "index.css").read_text()
    for token in (
        "--bg-color:", "--glow:", "--panel-bg:", "--border-color:",
        ".loading-indicator", ".streaming-indicator", ".text-gradient",
        ".chat-history-panel", ".dragging-widget", ".drag-over-widget",
    ):
        assert token in css, f"Retained CSS contract missing: {token}"
