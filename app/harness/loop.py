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
from typing import Any, AsyncGenerator, Dict, List, Optional, Tuple

from app.harness.hooks import HarnessTurnContext, HookPipeline
from app.harness.llm_gateway import LLMGateway, LLMGatewayError, get_llm_gateway
from app.harness.prompt import build_system_prompt
from app.harness.registry import ToolRegistry, tool_registry

logger = logging.getLogger("html_notes.harness.loop")

_CANVAS_BLOCK_RE = re.compile(r"<!--CANVAS_HTML_START-->.*?<!--CANVAS_HTML_END-->", re.DOTALL)


def _format_history_messages(raw_history: List[Dict[str, Any]], max_messages: int = 10) -> List[Dict[str, str]]:
    """Build compact recent chat turns for LLM context, stripping raw canvas HTML."""
    import app.main as main

    out: List[Dict[str, str]] = []
    for row in (raw_history or [])[-max_messages:]:
        role = row.get("role")
        if role not in ("user", "assistant"):
            continue
        content = str(row.get("content") or "")
        if role == "assistant":
            if "<!--CANVAS_HTML_START-->" in content:
                try:
                    content = _CANVAS_BLOCK_RE.sub(
                        lambda m: main._summarize_canvas_for_history(m.group(0)),
                        content,
                    )
                except Exception:
                    content = _CANVAS_BLOCK_RE.sub("[Canvas updated]", content)
            if len(content) > 2000:
                content = content[:2000] + "… [truncated]"
        content = content.strip()
        if not content or content == "[tool-only turn]":
            continue
        out.append({"role": role, "content": content})
    return out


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

    async def run_turn(
        self,
        ctx: HarnessTurnContext,
        *,
        history: Optional[List[Dict[str, Any]]] = None,
    ) -> AsyncGenerator[str, None]:
        """Run one complete user turn and yield HTML-Notes SSE lines."""
        # Emit routing breadcrumb so DevTools shows the new consolidated harness
        yield (
            "data: "
            + json.dumps({
                "type": "debug",
                "path": "agent",
                "harness": "html-notes-in-repo",
                "query": ctx.user_message,
            })
            + "\n\n"
        )
        yield f'data: {json.dumps({"type": "status", "message": "thinking…", "phase": "routing"})}\n\n'

        await self.hooks.pre_turn(ctx)

        system_prompt = build_system_prompt(ctx)
        messages: List[Dict[str, Any]] = [{"role": "system", "content": system_prompt}]
        hist_msgs = _format_history_messages(history or [], max_messages=10)
        messages.extend(hist_msgs)
        # Ensure current user message is the final user message (without duplicating if already in history)
        if not hist_msgs or hist_msgs[-1].get("role") != "user" or hist_msgs[-1].get("content") != ctx.user_message.strip():
            messages.append({"role": "user", "content": ctx.user_message})

        openai_tools = self.registry.openai_tools()
        final_text = ""

        try:
            for iteration in range(ctx.max_iterations):
                iter_text_parts: List[str] = []
                tool_calls: List[Dict[str, Any]] = []
                streamed_live_chunks = False

                # Buffer early text until we know whether this iteration is emitting tool_calls
                # (prevents internal "Let me search..." preambles from cluttering the final reply).
                pre_tool_buffer: List[str] = []
                buffer_flushed = False

                # On the final iteration, omit tools to force a clean natural-language wrap-up
                iter_tools = openai_tools if iteration < (ctx.max_iterations - 1) else None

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
                        iter_text_parts.append(ev.text)
                        # Stream live only when tools are disabled (final pass) or buffer grows past preamble threshold
                        if iter_tools is None:
                            streamed_live_chunks = True
                            yield f'data: {json.dumps({"type": "chunk", "content": ev.text})}\n\n'
                        else:
                            pre_tool_buffer.append(ev.text)
                            if not buffer_flushed and sum(len(p) for p in pre_tool_buffer) > 180:
                                buffer_flushed = True
                                streamed_live_chunks = True
                                joined = "".join(pre_tool_buffer)
                                pre_tool_buffer.clear()
                                yield f'data: {json.dumps({"type": "chunk", "content": joined})}\n\n'
                            elif buffer_flushed:
                                streamed_live_chunks = True
                                yield f'data: {json.dumps({"type": "chunk", "content": ev.text})}\n\n'
                    elif ev.kind == "tool_call" and ev.tool_calls:
                        tool_calls = ev.tool_calls

                iter_text = "".join(iter_text_parts)

                # No tool calls -> this is the model's final answer
                if not tool_calls:
                    if pre_tool_buffer and not streamed_live_chunks:
                        rem = "".join(pre_tool_buffer)
                        if rem:
                            yield f'data: {json.dumps({"type": "chunk", "content": rem})}\n\n'
                    final_text = iter_text.strip()
                    break

                # Emit tool_call UI frames before running tools
                for tc in tool_calls:
                    fn = tc.get("function") or {}
                    tname = str(fn.get("name") or "")
                    try:
                        parsed_preview = json.loads(fn.get("arguments") or "{}")
                    except Exception:
                        parsed_preview = {}
                    yield f'data: {json.dumps({"type": "tool_call", "tool": tname, "args": parsed_preview, "call_id": tc.get("id", ""), "phase": "tool"}, default=str)}\n\n'

                yield f'data: {json.dumps({"type": "status", "message": _status_label_for_tools(tool_calls), "phase": "tool"})}\n\n'

                # Append assistant tool-call turn to conversation
                messages.append({
                    "role": "assistant",
                    "content": iter_text if iter_text.strip() else None,
                    "tool_calls": tool_calls,
                })

                # Run tool calls concurrently when multiple are emitted (canvas mutations serialize on canvas lock)
                if len(tool_calls) == 1:
                    results = [await self._execute_single_tool(ctx, tool_calls[0])]
                else:
                    results = list(
                        await asyncio.gather(*(self._execute_single_tool(ctx, tc) for tc in tool_calls))
                    )

                # Flush any SSE frames emitted by tools (e.g., immediate `component` or `open_url`)
                for sse_line in ctx.drain_sse():
                    yield sse_line

                # Append tool results to conversation for next iteration
                for call_id, tname, _args_dict, res_payload in results:
                    messages.append({
                        "role": "tool",
                        "tool_call_id": call_id,
                        "name": tname,
                        "content": json.dumps(res_payload, default=str),
                    })

                yield f'data: {json.dumps({"type": "status", "message": "composing answer…", "phase": "composing"})}\n\n'

            # Post-turn hook: guarantee non-empty grounded reply & persist to SQLite
            final_text, synthesized = await self.hooks.post_turn(
                ctx,
                final_text,
                llm_gateway=self.gateway,
            )
            for sse_line in ctx.drain_sse():
                yield sse_line
            if synthesized and final_text:
                yield f'data: {json.dumps({"type": "chunk", "content": final_text})}\n\n'

        except LLMGatewayError as e:
            logger.error("Harness LLM gateway failure: %s", e)
            yield f'data: {json.dumps({"type": "error", "code": "LLM_UNAVAILABLE", "message": f"Local LLM unavailable: {e}"})}\n\n'
        except asyncio.CancelledError:
            logger.info("Harness turn cancelled for session %s", ctx.session_id[:8])
            raise
        except Exception as e:
            logger.exception("Unhandled harness error: %s", e)
            yield f'data: {json.dumps({"type": "error", "code": "HARNESS_ERROR", "message": str(e)})}\n\n'

        yield 'data: {"type": "done"}\n\n'


def _status_label_for_tools(tool_calls: List[Dict[str, Any]]) -> str:
    names = [str((tc.get("function") or {}).get("name") or "") for tc in tool_calls]
    if any(n.startswith("market_") or n.startswith("stock_") or n.startswith("trading_") or n.startswith("smart_money") for n in names):
        return "pulling stored trading & market data…"
    if any(n.startswith("wallgarden_") or n == "youtube_search" for n in names):
        return "checking Wallgarden & YouTube…"
    if any(n.startswith("music_") for n in names):
        return "loading from music-player library…"
    if any(n.startswith("canvas_") for n in names):
        return "updating your canvas…"
    if any(n in ("web_search", "read_web_page", "get_news") for n in names):
        return "searching and verifying sources…"
    return f"running {', '.join(n for n in names if n) or 'tools'}…"
