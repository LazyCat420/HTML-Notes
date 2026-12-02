import os
import pytest
from unittest.mock import patch
from fastapi.testclient import TestClient

os.environ["DATABASE_URL"] = "data/test_notes_canvas.db"

from app.main import app
from app.harness.llm_gateway import LLMStreamEvent

client = TestClient(app)


@pytest.mark.asyncio
async def test_large_canvas_not_truncated():
    # Construct a canvas HTML larger than the old 3000 limit, under 50000.
    large_canvas = (
        '<div id="dashboard-grid"><div class="widget-container checklist" id="widget-1">'
        '<h3>My Checklist</h3>'
        + ("<p>Some list item placeholder</p>\n" * 150)
        + "</div></div>"
    )
    assert len(large_canvas) > 3000
    assert len(large_canvas) < 50000

    captured_messages = []

    async def fake_stream_chat(self, messages, **kwargs):
        captured_messages.extend(messages)
        yield LLMStreamEvent(kind="text_delta", text="Checked your checklist.")
        yield LLMStreamEvent(kind="finish", finish_reason="stop", model="test-model")

    with patch("app.harness.llm_gateway.LLMGateway.stream_chat", new=fake_stream_chat):
        response = client.post("/session/message", json={
            "session_id": "test_session_large_canvas",
            "message": "Modify my dashboard tasks",
            "current_canvas": large_canvas,
        })

    assert response.status_code == 200
    assert len(captured_messages) > 0
    system_instruction_msg = captured_messages[0]["content"]
    assert "CURRENT CANVAS" in system_instruction_msg
    assert "#widget-1" in system_instruction_msg
    assert "checklist" in system_instruction_msg
    assert "..." not in system_instruction_msg[-100:]
