"""Thin HTTP/SSE entrypoint for html-notes chat turns, model list, STT, and history.

Replaces the legacy 3,571-line regex/Tier-2-router/remote-LAS proxy with:
1. Unambiguous local UI controls (`app.harness.ui_controls.try_handle_ui_control`)
2. High-confidence deterministic JARVIS skills (`app.harness.jarvis_skills.try_handle_jarvis_skill`)
3. Repo-owned Agentic Harness (`app.harness.AgentHarness`) backed by
   lazy-agent-service's stateless `/vllm-shim` LLM gateway.
"""
from __future__ import annotations

import logging
import uuid

import httpx
from fastapi import APIRouter, HTTPException
from fastapi.responses import JSONResponse

import app.main as main
from app import database
from app.canvas_manager import _session_canvas_version
from app.harness import AgentHarness, HarnessTurnContext, get_llm_gateway
from app.harness.jarvis_skills import try_handle_jarvis_skill
from app.harness.tools import register_all_tools
from app.harness.ui_controls import _wrap_stream, try_handle_ui_control
from app.main import MessageRequest, TranscribeRequest

logger = logging.getLogger("html_notes.routes.message")

router = APIRouter()


async def stream_harness_turn(
    req: MessageRequest,
    req_seq: int,
    *,
    recipe_synthesis_attempted: bool = False,
):
    """Run one repo-owned AgentHarness turn as SSE lines.

    Shared by the normal route and the JARVIS skill fallback so both run the
    exact same history/context/gateway setup.
    """
    registry = register_all_tools()
    harness = AgentHarness(registry=registry, gateway=get_llm_gateway())
    history = database.get_session_messages(req.session_id, limit=20)
    ctx = HarnessTurnContext(
        session_id=req.session_id,
        user_message=req.message,
        current_canvas=req.current_canvas or "",
        focus_widget_id=req.focus_widget_id,
        canvas_version=req.canvas_version,
        provider=req.provider,
        model=req.model,
        req_seq=req_seq,
        recipe_synthesis_attempted=recipe_synthesis_attempted,
    )
    async for line in harness.run_turn(ctx, history=history):
        yield line


@router.get("/models")
async def get_models():
    """Return live chat-capable local models from LAS /config + /vllm-shim."""
    try:
        models = await get_llm_gateway().list_models()
        return JSONResponse(content={"models": models})
    except Exception as e:
        logger.error("Error fetching models: %s", e)
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/session/message")
async def send_message(req: MessageRequest):
    """Stream one conversational + canvas turn via UI controls or the in-repo harness."""
    try:
        req_seq = next(main._request_counter)
        logger.info("[QUERY] seq=%s session=%s msg=%r", req_seq, req.session_id[:8], req.message)

        # Persist user message immediately
        database.save_chat_message(
            message_id=f"msg_{uuid.uuid4().hex[:8]}",
            session_id=req.session_id,
            role="user",
            content=req.message,
        )

        # 1. Deterministic fast-path ONLY for unambiguous local UI controls
        ui_resp = await try_handle_ui_control(req, req_seq)
        if ui_resp is not None:
            return ui_resp

        # 2. High-confidence JARVIS skills bypass the LLM tool-calling loop
        skill_resp = await try_handle_jarvis_skill(req, req_seq)
        if skill_resp is not None:
            return skill_resp

        # 3. Repo-owned Agentic Harness for all remaining content, stocks, news, lists, video, and music
        async def _stream():
            async for line in stream_harness_turn(req, req_seq):
                yield line

        return _wrap_stream(req, _stream)
    except HTTPException:
        raise
    except Exception as e:
        logger.exception("Error processing session message: %s", e)
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/session/transcribe")
async def transcribe_audio(req: TranscribeRequest):
    """Proxy base64 audio transcription to lazy-agent-service's stateless STT endpoint."""
    try:
        url = f"{main.LAZY_AGENT_URL}/audio-to-text"
        payload = {
            "provider": "openai",
            "audio": req.audio,
            "skipConversation": True,
            "project": main.AGENT_PROJECT,
            "username": main.AGENT_USERNAME,
        }
        async with httpx.AsyncClient(timeout=45.0) as client:
            res = await client.post(
                url,
                json=payload,
                headers={"x-project": main.AGENT_PROJECT, "x-username": main.AGENT_USERNAME},
            )
            if res.status_code != 200:
                logger.error("Agent STT failed with code %s: %s", res.status_code, res.text)
                raise HTTPException(status_code=500, detail=f"Agent transcription failed: {res.text}")
            return res.json()
    except HTTPException:
        raise
    except Exception as e:
        logger.error("Failed proxying to STT service: %s", e)
        raise HTTPException(status_code=500, detail=f"Transcription service unavailable: {e}")


@router.get("/session/{session_id}/history")
async def get_session_history(session_id: str):
    from app import canvas_manager as _cm

    try:
        history = database.get_session_messages(session_id, limit=100)
        messages = []
        for h in history:
            msg = dict(h)
            content = msg.get("content") or ""
            m = main.CANVAS_BLOCK_RE.search(content)
            if m:
                msg["canvas_html"] = m.group(1).strip()
                msg["content"] = main.CANVAS_BLOCK_RE.sub("", content).strip()
            messages.append(msg)
        return {
            "messages": messages,
            "canvas_version": _session_canvas_version.get(session_id, 0),
            "closed_widgets": _cm.list_dismissed_widgets(session_id),
        }
    except Exception as e:
        logger.error("Error fetching history: %s", e)
        raise HTTPException(status_code=500, detail=str(e))
