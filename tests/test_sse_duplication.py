import os
import json
from unittest.mock import patch
from fastapi.testclient import TestClient

os.environ["DATABASE_URL"] = "data/test_notes.db"

from app.main import app
from app import database
from app.harness.llm_gateway import LLMStreamEvent

client = TestClient(app)


def _fake_single_tool_stream(tool_name: str, tool_args: dict, reply: str):
    call_idx = {"n": 0}

    async def _stream_chat(self, messages, **kwargs):
        call_idx["n"] += 1
        if call_idx["n"] == 1:
            yield LLMStreamEvent(
                kind="tool_call",
                tool_calls=[{
                    "id": "call_sse_1",
                    "type": "function",
                    "function": {"name": tool_name, "arguments": json.dumps(tool_args)},
                }],
                finish_reason="tool_calls",
                model="test-model",
            )
            yield LLMStreamEvent(kind="finish", finish_reason="tool_calls", model="test-model")
        else:
            yield LLMStreamEvent(kind="text_delta", text=reply)
            yield LLMStreamEvent(kind="finish", finish_reason="stop", model="test-model")

    return _stream_chat


def _seed(session_id: str, title: str):
    database.init_db()
    conn = database.get_connection()
    cursor = conn.cursor()
    cursor.execute("DELETE FROM chat_sessions WHERE id = ?", (session_id,))
    cursor.execute("DELETE FROM chat_messages WHERE session_id = ?", (session_id,))
    cursor.execute(
        "INSERT INTO chat_sessions (id, title, created_at) VALUES (?, ?, ?)",
        (session_id, title, "2026-06-27T11:00:00Z"),
    )
    conn.commit()
    conn.close()


def _parse_events(text: str):
    events = []
    for line in text.split("\n"):
        if line.strip().startswith("data: "):
            try:
                events.append(json.loads(line.strip()[6:]))
            except Exception:
                pass
    return events


def test_sse_no_duplicate_widget():
    session_id = "test-session-sse-duplication"
    _seed(session_id, "SSE Test")

    fake_stream = _fake_single_tool_stream(
        "canvas_upsert_widget",
        {
            "widget_type": "mini_music_player",
            "widget_id": "widget-music-player-1",
            "config": {"autoplay": True, "genre": "jazz"},
        },
        "I have added the widget.",
    )
    with patch("app.harness.llm_gateway.LLMGateway.stream_chat", new=fake_stream):
        res = client.post("/session/message", json={
            "session_id": session_id,
            "message": "Add an audio box please",
            "current_canvas": '<div id="dashboard-grid" class="dashboard-grid"></div>',
        })

    assert res.status_code == 200
    events = _parse_events(res.text)
    component_events = [e for e in events if e.get("type") == "component"]
    assert len(component_events) == 1, f"Expected 1 component event, got {len(component_events)}"
    component_html = component_events[0]["content"]
    assert component_html.count('id="widget-music-player-1"') == 1


def test_youtube_widget_in_place_replacement():
    session_id = "test-session-youtube-replacement"
    _seed(session_id, "Youtube Test")

    existing_canvas = '''
    <div id="dashboard-grid" class="dashboard-grid">
        <div class="widget-container col-span-2 relative overflow-hidden h-[380px]" id="widget-pokemon-30th" x-data="youtubePlayerWidget('old_video_id', 'Old Title')">
            <iframe src="https://www.youtube.com/embed/old_video_id"></iframe>
        </div>
    </div>
    '''

    fake_stream = _fake_single_tool_stream(
        "canvas_upsert_widget",
        {
            "widget_type": "youtube_player",
            "widget_id": "fireship-video-latest",
            "config": {"video_id": "new_video_id", "title": "New Video Title"},
        },
        "Updated your video player.",
    )
    with patch("app.harness.llm_gateway.LLMGateway.stream_chat", new=fake_stream):
        res = client.post("/session/message", json={
            "session_id": session_id,
            "message": "Add the latest Fireship upload",
            "current_canvas": existing_canvas,
        })

    assert res.status_code == 200
    events = _parse_events(res.text)
    component_events = [e for e in events if e.get("type") == "component"]
    assert len(component_events) == 1
    component_html = component_events[0]["content"]
    assert "widget-pokemon-30th" in component_html
    assert "fireship-video-latest" not in component_html
    assert "new_video_id" in component_html
    assert "New Video Title" in component_html
    assert component_html.count('id="widget-pokemon-30th"') == 1
