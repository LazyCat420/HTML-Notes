"""In-repo streaming OpenAI-tool-calling Agentic Loop for html-notes.

Owns the full multi-step loop inside `apps/html-notes`, calling `lazy-agent-service`
ONLY as the stateless `/vllm-shim` local LLM gateway. Streams the exact SSE frame
contract consumed by `app/static/index.js`:
`debug`, `status`, `tool_call`, `component`, `open_url`, `chunk`, `error`, `done`.
"""
from __future__ import annotations

import asyncio
import json
import logging
import re
from dataclasses import dataclass, field
from typing import Any, AsyncGenerator, Dict, List, Optional, Tuple

from app.harness.hooks import HarnessTurnContext, HookPipeline, _needs_fallback_synthesis
from app.harness.llm_gateway import LLMGateway, LLMGatewayError, get_llm_gateway
from app.harness.prompt import build_system_prompt
from app.harness.registry import ToolRegistry, tool_registry

logger = logging.getLogger("html_notes.harness.loop")

_CANVAS_BLOCK_RE = re.compile(r"<!--CANVAS_HTML_START-->.*?<!--CANVAS_HTML_END-->", re.DOTALL)
_LIVE_FLUSH_THRESHOLD_WITH_TOOLS = 180
_LIVE_FLUSH_THRESHOLD_FINAL = 40

_TOOL_STATUS_RULES: Tuple[Tuple[Tuple[str, ...], str], ...] = (
    (("market_", "stock_", "trading_", "smart_money"), "pulling stored trading & market data…"),
    (("wallgarden_", "youtube_search"), "checking Wallgarden & YouTube…"),
    (("music_",), "loading from music-player library…"),
    (("canvas_",), "updating your canvas…"),
    (("web_search", "read_web_page", "get_news"), "searching and verifying sources…"),
)


def _sse(payload: Dict[str, Any]) -> str:
    return f"data: {json.dumps(payload, default=str)}\n\n"


def _strip_canvas_block(content: str) -> str:
    import app.main as main

    if "<!--CANVAS_HTML_START-->" not in content:
        return content
    try:
        return _CANVAS_BLOCK_RE.sub(lambda m: main._summarize_canvas_for_history(m.group(0)), content)
    except Exception:
        return _CANVAS_BLOCK_RE.sub("[Canvas updated]", content)


def _format_history_messages(raw_history: List[Dict[str, Any]], max_messages: int = 10) -> List[Dict[str, str]]:
    """Build compact recent chat turns for LLM context, stripping raw canvas HTML."""
    out: List[Dict[str, str]] = []
    for row in (raw_history or [])[-max_messages:]:
        role = row.get("role")
        if role not in ("user", "assistant"):
            continue
        content = str(row.get("content") or "")
        if role == "assistant":
            content = _strip_canvas_block(content)
            if len(content) > 2000:
                content = content[:2000] + "… [truncated]"
        content = content.strip()
        if content and content != "[tool-only turn]":
            out.append({"role": role, "content": content})
    return out


def _build_initial_messages(ctx: HarnessTurnContext, history: Optional[List[Dict[str, Any]]]) -> List[Dict[str, Any]]:
    messages: List[Dict[str, Any]] = [{"role": "system", "content": build_system_prompt(ctx)}]
    hist_msgs = _format_history_messages(history or [], max_messages=10)
    messages.extend(hist_msgs)
    is_dup = bool(hist_msgs) and hist_msgs[-1].get("role") == "user" and hist_msgs[-1].get("content") == ctx.user_message.strip()
    if not is_dup:
        messages.append({"role": "user", "content": ctx.user_message})
    return messages


def _status_label_for_tools(tool_calls: List[Dict[str, Any]]) -> str:
    names = [str((tc.get("function") or {}).get("name") or "") for tc in tool_calls]
    for prefixes, label in _TOOL_STATUS_RULES:
        if any(n.startswith(p) for n in names for p in prefixes):
            return label
    return f"running {', '.join(n for n in names if n) or 'tools'}…"


def _tool_call_preview_frame(tc: Dict[str, Any]) -> str:
    fn = tc.get("function") or {}
    tname = str(fn.get("name") or "")
    try:
        parsed_preview = json.loads(fn.get("arguments") or "{}")
    except Exception:
        parsed_preview = {}
    return _sse({
        "type": "tool_call",
        "tool": tname,
        "args": parsed_preview,
        "call_id": tc.get("id", ""),
        "phase": "tool",
    })


@dataclass
class _IterationState:
    text_parts: List[str] = field(default_factory=list)
    buffer: List[str] = field(default_factory=list)
    buffer_flushed: bool = False
    streamed_live: bool = False
    tool_calls: List[Dict[str, Any]] = field(default_factory=list)


class AgentHarness:
    """Self-contained repo-owned agentic harness for HTML-Notes."""

    def __init__(
        self,
        *,
        registry: Optional[ToolRegistry] = None,
        gateway: Optional[LLMGateway] = None,
        hooks: Optional[HookPipeline] = None,
    ) -> None:
        self.registry = registry or tool_registry
        self.gateway = gateway or get_llm_gateway()
        self.hooks = hooks or HookPipeline(self.registry)

    async def _execute_single_tool(
        self,
        ctx: HarnessTurnContext,
        tool_call: Dict[str, Any],
    ) -> Tuple[str, str, Dict[str, Any], Dict[str, Any]]:
        call_id = str(tool_call.get("id") or "call_0")
        fn = tool_call.get("function") or {}
        tool_name = str(fn.get("name") or "").strip()
        raw_args = fn.get("arguments", "{}")

        spec, validated, rejection = await self.hooks.pre_tool(ctx, tool_name, raw_args)
        if rejection is not None:
            parsed_args = raw_args if isinstance(raw_args, dict) else {}
            final_res = await self.hooks.post_tool(ctx, tool_name, parsed_args, rejection)
            return call_id, tool_name, parsed_args, final_res

        args_dict = validated.model_dump(mode="json")
        try:
            result = await spec.handler(validated, ctx)
            if not isinstance(result, dict):
                result = {"result": result}
        except asyncio.CancelledError:
            raise
        except Exception as e:
            logger.exception("Tool %s failed: %s", tool_name, e)
            result = {"is_error": True, "error": f"{tool_name} failed: {type(e).__name__}: {e}"}

        final_res = await self.hooks.post_tool(ctx, tool_name, args_dict, result)
        return call_id, tool_name, args_dict, final_res

    async def _stream_iteration(
        self,
        ctx: HarnessTurnContext,
        messages: List[Dict[str, Any]],
        iter_tools: Optional[List[Dict[str, Any]]],
        state: _IterationState,
    ) -> AsyncGenerator[str, None]:
        """Stream one LLM call, holding back short texts until past the title-echo/preamble threshold."""
        threshold = _LIVE_FLUSH_THRESHOLD_FINAL if iter_tools is None else _LIVE_FLUSH_THRESHOLD_WITH_TOOLS
        async for ev in self.gateway.stream_chat(
            messages,
            tools=iter_tools,
            model=ctx.model,
            provider=ctx.provider,
            temperature=0.2,
            max_tokens=3072,
            thinking=False,
        ):
            if ev.kind == "text_delta" and ev.text:
                state.text_parts.append(ev.text)
                if state.buffer_flushed:
                    state.streamed_live = True
                    yield _sse({"type": "chunk", "content": ev.text})
                    continue
                state.buffer.append(ev.text)
                if sum(len(p) for p in state.buffer) > threshold:
                    state.buffer_flushed = True
                    state.streamed_live = True
                    joined = "".join(state.buffer)
                    state.buffer.clear()
                    yield _sse({"type": "chunk", "content": joined})
            elif ev.kind == "tool_call" and ev.tool_calls:
                state.tool_calls = ev.tool_calls

    async def _run_tool_batch(
        self,
        ctx: HarnessTurnContext,
        tool_calls: List[Dict[str, Any]],
    ) -> List[Tuple[str, str, Dict[str, Any], Dict[str, Any]]]:
        if len(tool_calls) == 1:
            return [await self._execute_single_tool(ctx, tool_calls[0])]
        return list(await asyncio.gather(*(self._execute_single_tool(ctx, tc) for tc in tool_calls)))

    async def _persist_mid_turn_on_error(self, ctx: HarnessTurnContext, partial_text: str) -> None:
        """Ensure canvas mutations/tool state persist to SQLite even if a later LLM pass fails."""
        if not (ctx.canvas_mutated or ctx.tool_history):
            return
        try:
            await self.hooks.post_turn(ctx, partial_text, llm_gateway=None)
        except Exception as persist_err:
            logger.warning("Mid-turn error persistence skipped: %s", persist_err)

    async def _handle_tool_calls_step(
        self,
        ctx: HarnessTurnContext,
        messages: List[Dict[str, Any]],
        iter_text: str,
        tool_calls: List[Dict[str, Any]],
    ) -> AsyncGenerator[str, None]:
        for tc in tool_calls:
            yield _tool_call_preview_frame(tc)
        yield _sse({"type": "status", "message": _status_label_for_tools(tool_calls), "phase": "tool"})
        messages.append({
            "role": "assistant",
            "content": iter_text if iter_text.strip() else None,
            "tool_calls": tool_calls,
        })
        results = await self._run_tool_batch(ctx, tool_calls)
        for sse_line in ctx.drain_sse():
            yield sse_line
        for call_id, tname, _args_dict, res_payload in results:
            messages.append({
                "role": "tool",
                "tool_call_id": call_id,
                "name": tname,
                "content": json.dumps(res_payload, default=str),
            })
        yield _sse({"type": "status", "message": "composing answer…", "phase": "composing"})

    def _finalize_buffered_text(self, state: _IterationState, final_text: str, ctx: HarnessTurnContext) -> Tuple[Optional[str], bool]:
        if state.buffer and not state.streamed_live and not _needs_fallback_synthesis(final_text, ctx):
            return _sse({"type": "chunk", "content": "".join(state.buffer)}), True
        return None, state.streamed_live

    async def run_turn(
        self,
        ctx: HarnessTurnContext,
        *,
        history: Optional[List[Dict[str, Any]]] = None,
    ) -> AsyncGenerator[str, None]:
        """Run one complete user turn and yield HTML-Notes SSE lines."""
        yield _sse({"type": "debug", "path": "agent", "harness": "html-notes-in-repo", "query": ctx.user_message})
        yield _sse({"type": "status", "message": "thinking…", "phase": "routing"})

        await self.hooks.pre_turn(ctx)
        messages = _build_initial_messages(ctx, history)
        openai_tools = self.registry.openai_tools()
        final_text = ""
        final_streamed_live = False

        try:
            for iteration in range(ctx.max_iterations):
                state = _IterationState()
                iter_tools = openai_tools if iteration < (ctx.max_iterations - 1) else None
                async for line in self._stream_iteration(ctx, messages, iter_tools, state):
                    yield line

                iter_text = "".join(state.text_parts)
                if not state.tool_calls:
                    final_text = iter_text.strip()
                    buffered_frame, final_streamed_live = self._finalize_buffered_text(state, final_text, ctx)
                    if buffered_frame:
                        yield buffered_frame
                    break

                async for line in self._handle_tool_calls_step(ctx, messages, iter_text, state.tool_calls):
                    yield line

            final_text, synthesized = await self.hooks.post_turn(ctx, final_text, llm_gateway=self.gateway)
            for sse_line in ctx.drain_sse():
                yield sse_line
            if final_text and (synthesized or not final_streamed_live):
                yield _sse({"type": "chunk", "content": final_text})

        except LLMGatewayError as e:
            logger.error("Harness LLM gateway failure: %s", e)
            await self._persist_mid_turn_on_error(ctx, final_text)
            yield _sse({"type": "error", "code": "LLM_UNAVAILABLE", "message": f"Local LLM unavailable: {e}"})
        except asyncio.CancelledError:
            logger.info("Harness turn cancelled for session %s", ctx.session_id[:8])
            raise
        except Exception as e:
            logger.exception("Unhandled harness error: %s", e)
            await self._persist_mid_turn_on_error(ctx, final_text)
            yield _sse({"type": "error", "code": "HARNESS_ERROR", "message": str(e)})

        yield 'data: {"type": "done"}\n\n'
