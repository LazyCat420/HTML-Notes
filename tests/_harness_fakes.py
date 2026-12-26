"""Shared deterministic gateway stub for harness unit tests (no respx dependency)."""
from __future__ import annotations

from app.harness.llm_gateway import LLMStreamEvent


class _FakeGateway:
    """Deterministic local LLM gateway stub emitting scripted tool calls & text turns."""

    def __init__(self, turns, *, fallback_text: str = "Synthesized grounded fallback answer based on verified tool results."):
        self.turns = list(turns)
        self.calls = []
        self._fallback_text = fallback_text

    async def stream_chat(self, messages, **kwargs):
        self.calls.append({"messages": list(messages), "tools": kwargs.get("tools")})
        events = self.turns.pop(0) if self.turns else [LLMStreamEvent(kind="finish", finish_reason="stop")]
        for ev in events:
            yield ev

    async def complete_text(self, messages, **kwargs):
        return self._fallback_text
