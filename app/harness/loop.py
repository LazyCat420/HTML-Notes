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

from app.harness.hooks import HarnessTurnContext, HookPipeline, _needs_fallback_synthesis, _serialize_tool_payload
from app.harness.json_repair import (
    clean_spoken_reply,
    could_be_incomplete_tool_json,
    extract_inline_tool_calls,
    has_repetitive_line_loop,
    looks_like_tool_markup,
    offered_tool_names,
    parse_llm_json_object,
    strip_dangling_tool_markup,
)
from app.harness.llm_gateway import LLMGateway, LLMGatewayError, get_llm_gateway
from app.harness.prompt import build_system_prompt
from app.harness.registry import ToolRegistry, tool_registry
from app.harness.tool_scope import select_openai_tools

logger = logging.getLogger("html_notes.harness.loop")

_CANVAS_BLOCK_RE = re.compile(r"<!--CANVAS_HTML_START-->.*?<!--CANVAS_HTML_END-->", re.DOTALL)
_CANVAS_TAG_RE = re.compile(r"\[Canvas updated[^\]]*\]", re.IGNORECASE)
_LIVE_FLUSH_THRESHOLD_WITH_TOOLS = 180
_LIVE_FLUSH_THRESHOLD_FINAL = 160

_TOOL_STATUS_RULES: Tuple[Tuple[Tuple[str, ...], str], ...] = (
    (("market_", "stock_", "trading_", "smart_money"), "pulling stored trading & market data…"),
    (("wallgarden_", "youtube_search"), "checking Wallgarden & YouTube…"),
    (("music_",), "loading from music-player library…"),
    (("canvas_",), "updating your canvas…"),
    (("web_search", "read_web_page", "get_news"), "searching and verifying sources…"),
)


from app.presentation.sse.formatter import SSEFormatter

_sse = SSEFormatter.format_event


def _summarize_history_for_system(raw_history: List[Dict[str, Any]], user_message: str, max_messages: int = 8) -> str:
    """Fold prior turns into a compact system summary so tool-less history never poisons tool-calling."""
    lines: List[str] = []
    rows = list(raw_history or [])[-max_messages:]
    # Drop trailing duplicate of the current user message if already persisted before run_turn
    if rows and rows[-1].get("role") == "user" and str(rows[-1].get("content") or "").strip() == (user_message or "").strip():
        rows = rows[:-1]
    for row in rows:
        role = row.get("role")
        if role not in ("user", "assistant"):
            continue
        content = str(row.get("content") or "")
        if role == "assistant":
            content = _CANVAS_TAG_RE.sub("", _CANVAS_BLOCK_RE.sub("", content))
        content = " ".join(content.split()).strip()
        if not content or content == "[tool-only turn]":
            continue
        label = "User" if role == "user" else "Assistant"
        if len(content) > 180:
            content = content[:180] + "…"
        lines.append(f"- {label}: {content}")
    return "\n".join(lines)


_RESEARCH_LOOP_TOOLS = frozenset({"web_search", "get_news", "read_web_page"})


def _build_initial_messages(ctx: HarnessTurnContext, history: Optional[List[Dict[str, Any]]]) -> Tuple[List[Dict[str, Any]], str]:
    history_summary = _summarize_history_for_system(history or [], ctx.user_message)
    msgs = [
        {"role": "system", "content": build_system_prompt(ctx, history_summary=history_summary)},
        {"role": "user", "content": ctx.user_message},
    ]
    return msgs, history_summary


def _iteration_llm_params(ctx: HarnessTurnContext, iter_tools: Optional[List[Dict[str, Any]]]) -> Tuple[int, bool]:
    """Choose `(max_tokens, thinking)` for this pass: brief final chat, snappy thinking=False everywhere."""
    if iter_tools is None:
        return (180 if ctx.committed_widgets else 600), False
    # Give card-synthesis passes after evidence gathering extra token headroom so
    # rich markdown/recipe payloads never truncate mid-JSON while staying fast (thinking=False).
    if ctx.has_information_evidence() and not ctx.canvas_mutated:
        return 2048, False
    return 1536, False


def _status_label_for_tools(tool_calls: List[Dict[str, Any]]) -> str:
    names = [str((tc.get("function") or {}).get("name") or "") for tc in tool_calls]
    for prefixes, label in _TOOL_STATUS_RULES:
        if any(n.startswith(p) for n in names for p in prefixes):
            return label
    return f"running {', '.join(n for n in names if n) or 'tools'}…"


def _tool_call_preview_frame(tc: Dict[str, Any]) -> str:
    fn = tc.get("function") or {}
    tname = str(fn.get("name") or "")
    parsed_preview, err = parse_llm_json_object(fn.get("arguments") or "{}")
    if err or parsed_preview is None:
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
    model: str = ""
    endpoint: str = ""
    hedged: bool = False
    failover_reason: str = ""


def _llm_debug_frame(state: _IterationState) -> Optional[str]:
    if not (state.model or state.endpoint):
        return None
    return _sse({
        "type": "debug",
        "path": "agent",
        "harness": "html-notes-in-repo",
        "llm": {
            "model": state.model,
            "endpoint": state.endpoint,
            "hedged": state.hedged,
            "failover_reason": state.failover_reason or None,
        },
    })


def _fast_finish_spoken(
    ctx: HarnessTurnContext,
    tool_calls: List[Dict[str, Any]],
    prev_widgets: int,
) -> str:
    """Return cleaned spoken_summary when a clean canvas_upsert_widget batch completes the turn."""
    batch_records = ctx.tool_history[-len(tool_calls):]
    if not all(r.tool == "canvas_upsert_widget" for r in batch_records):
        return ""
    if any(r.is_error or r.result.get("confirmation_required") for r in batch_records):
        return ""
    touched_ids = {
        str(r.result.get("widget_id") or "")
        for r in batch_records
        if isinstance(r.result, dict) and r.result.get("widget_id")
    }
    candidates = [
        w for w in ctx.committed_widgets
        if (w.widget_id in touched_ids)
    ] or ctx.committed_widgets[prev_widgets:]
    spoken = next(
        (w.spoken_summary for w in reversed(candidates) if w.turn_complete and w.spoken_summary),
        "",
    )
    cleaned = clean_spoken_reply(spoken)
    if cleaned and not _needs_fallback_synthesis(cleaned, ctx):
        return cleaned
    return ""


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
            parsed_args, parse_err = parse_llm_json_object(raw_args)
            safe_args = parsed_args if (parse_err is None and isinstance(parsed_args, dict)) else {}
            final_res = await self.hooks.post_tool(ctx, tool_name, safe_args, rejection, consumed_budget=False)
            return call_id, tool_name, safe_args, final_res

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
        max_tokens, thinking = _iteration_llm_params(ctx, iter_tools)
        async for ev in self.gateway.stream_chat(
            messages,
            tools=iter_tools,
            model=ctx.model,
            provider=ctx.provider,
            temperature=0.2,
            max_tokens=max_tokens,
            thinking=thinking,
            validate_full=(iter_tools is None),
        ):
            if ev.kind == "text_delta" and ev.text:
                state.text_parts.append(ev.text)
                # While tools are offered, hold prose until the pass ends without tool calls so
                # mid-turn monologue ("Let me try the screener again...") never leaks to chat.
                if iter_tools is not None:
                    state.buffer.append(ev.text)
                    continue
                if state.buffer_flushed:
                    state.streamed_live = True
                    yield SSEFormatter.chunk_frame(ev.text)
                    continue
                state.buffer.append(ev.text)
                joined_buf = "".join(state.buffer)
                if (
                    len(joined_buf) > threshold
                    and not looks_like_tool_markup(joined_buf)
                    and not has_repetitive_line_loop(joined_buf)
                    and not could_be_incomplete_tool_json(joined_buf)
                ):
                    state.buffer_flushed = True
                    state.streamed_live = True
                    state.buffer.clear()
                    yield SSEFormatter.chunk_frame(joined_buf)
            elif ev.kind == "tool_call" and ev.tool_calls:
                state.tool_calls = ev.tool_calls
            elif ev.kind == "finish":
                state.model = ev.model or state.model
                state.endpoint = ev.endpoint or state.endpoint
                state.hedged = bool(ev.hedged)
                state.failover_reason = ev.failover_reason or state.failover_reason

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

    def _canonicalize_tool_calls_for_history(
        self,
        tool_calls: List[Dict[str, Any]],
        results: List[Tuple[str, str, Dict[str, Any], Dict[str, Any]]],
    ) -> List[Dict[str, Any]]:
        """Ensure assistant tool_calls stored in history carry valid JSON arguments for vLLM."""
        by_id = {call_id: args_dict for call_id, _tname, args_dict, _res in results}
        out: List[Dict[str, Any]] = []
        for tc in tool_calls:
            cid = str(tc.get("id") or "call_0")
            fn = dict(tc.get("function") or {})
            args_dict = by_id.get(cid)
            if isinstance(args_dict, dict):
                fn["arguments"] = json.dumps(args_dict, default=str)
            else:
                repaired, err = parse_llm_json_object(fn.get("arguments"))
                fn["arguments"] = json.dumps(repaired if (err is None and repaired is not None) else {}, default=str)
            out.append({**tc, "function": fn})
        return out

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
        results = await self._run_tool_batch(ctx, tool_calls)
        history_calls = self._canonicalize_tool_calls_for_history(tool_calls, results)
        messages.append({
            "role": "assistant",
            "content": iter_text if iter_text.strip() else None,
            "tool_calls": history_calls,
        })
        for sse_line in ctx.drain_sse():
            yield sse_line
        for call_id, tname, _args_dict, res_payload in results:
            messages.append({
                "role": "tool",
                "tool_call_id": call_id,
                "name": tname,
                "content": _serialize_tool_payload(res_payload),
            })
        yield _sse({"type": "status", "message": "composing answer…", "phase": "composing"})

    def _finalize_buffered_text(self, state: _IterationState, final_text: str, ctx: HarnessTurnContext) -> Tuple[Optional[str], bool]:
        if not final_text or looks_like_tool_markup(final_text) or has_repetitive_line_loop(final_text):
            return None, state.streamed_live
        if state.buffer and not state.streamed_live and not _needs_fallback_synthesis(final_text, ctx):
            return SSEFormatter.chunk_frame(final_text), True
        return None, state.streamed_live

    def _select_iter_tools(
        self,
        ctx: HarnessTurnContext,
        openai_tools: List[Dict[str, Any]],
        iteration: int,
    ) -> Optional[List[Dict[str, Any]]]:
        # Keep the final pass tool-less so the model can synthesize a reply after
        # committing the card (default max_iterations=7 leaves 6 tool passes).
        if iteration >= (ctx.max_iterations - 1):
            return None
        if not (ctx.canvas_mutated and ctx.committed_widgets):
            return openai_tools
        # Cap multi-widget turns at 2 committed widgets BEFORE checking tool errors
        # so a failed follow-up call cannot reopen tools once the cap is reached.
        if len(ctx.committed_widgets) >= ctx.max_turn_widgets:
            return None
        if ctx.tool_history and ctx.tool_history[-1].is_error:
            return openai_tools
        filtered = [t for t in openai_tools if t.get("function", {}).get("name") not in _RESEARCH_LOOP_TOOLS]
        return filtered or None

    async def run_turn(
        self,
        ctx: HarnessTurnContext,
        *,
        history: Optional[List[Dict[str, Any]]] = None,
    ) -> AsyncGenerator[str, None]:
        """Run one complete user turn and yield HTML-Notes SSE lines."""
        route_label = f"in-repo ({ctx.model or 'auto'})"
        yield _sse({
            "type": "debug",
            "path": "agent",
            "harness": "html-notes-in-repo",
            "router": {"status": route_label},
            "query": ctx.user_message,
        })
        yield _sse({"type": "status", "message": "thinking…", "phase": "routing"})

        await self.hooks.pre_turn(ctx)
        messages, history_summary = _build_initial_messages(ctx, history)
        openai_tools = select_openai_tools(self.registry, ctx, history_summary=history_summary)
        final_text = ""
        final_streamed_live = False

        try:
            for iteration in range(ctx.max_iterations):
                state = _IterationState()
                iter_tools = self._select_iter_tools(ctx, openai_tools, iteration)
                if iter_tools is None and len(ctx.committed_widgets) >= 2 and iteration < (ctx.max_iterations - 1):
                    # Use role="user" rather than a second role="system" message so vLLM Jinja templates accept it.
                    messages.append({
                        "role": "user",
                        "content": (
                            "The 2-widget canvas limit for this turn is reached and tools are now disabled. "
                            "Write a concise final comparison or summary directly in 1-2 short sentences "
                            "without announcing or attempting to create another card."
                        ),
                    })
                async for line in self._stream_iteration(ctx, messages, iter_tools, state):
                    yield line

                iter_text = "".join(state.text_parts)
                if not state.tool_calls and iter_tools is not None:
                    allowed = offered_tool_names(iter_tools)
                    if allowed:
                        cleaned_text, inline_calls = extract_inline_tool_calls(iter_text, allowed_names=allowed)
                        if inline_calls:
                            iter_text = cleaned_text
                            state.tool_calls = inline_calls
                if not state.tool_calls:
                    sanitized = clean_spoken_reply(strip_dangling_tool_markup(iter_text))
                    final_text = "" if (looks_like_tool_markup(sanitized) or has_repetitive_line_loop(sanitized)) else sanitized
                    buffered_frame, final_streamed_live = self._finalize_buffered_text(state, final_text, ctx)
                    if buffered_frame:
                        yield buffered_frame
                    dbg = _llm_debug_frame(state)
                    if dbg:
                        yield dbg
                    break

                prev_widgets = len(ctx.committed_widgets)
                async for line in self._handle_tool_calls_step(ctx, messages, iter_text, state.tool_calls):
                    yield line

                fast_spoken = _fast_finish_spoken(ctx, state.tool_calls, prev_widgets)
                if fast_spoken:
                    final_text = fast_spoken
                    final_streamed_live = True
                    yield SSEFormatter.chunk_frame(final_text)
                    dbg = _llm_debug_frame(state)
                    if dbg:
                        yield dbg
                    break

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
