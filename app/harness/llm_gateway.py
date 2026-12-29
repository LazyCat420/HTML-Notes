"""Stateless local LLM gateway for html-notes's in-repo harness.

Routes chat completions through `lazy-agent-service`'s pooled `/vllm-shim/<provider>`
endpoint first, with direct local `VLLM_ENDPOINTS` failover and dynamic `/v1/models` discovery.
"""
from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import os
import time
from dataclasses import dataclass, field
from typing import Any, AsyncIterator, Dict, List, Optional, Tuple

import httpx

from app.harness import endpoint_health
from app.harness.hedging import NO_ENDPOINT_ERROR, run_hedged_attempts
from app.harness.json_repair import (
    extract_inline_tool_calls, has_repetitive_line_loop, is_degenerate_prompt_echo,
    is_position_in_code_span, is_position_in_open_code_span, looks_like_tool_markup,
    offered_tool_names, strip_dangling_tool_markup,
)
from app.presentation.sse.parse import parse_sse_data_line

logger = logging.getLogger("html_notes.harness.llm_gateway")

_REAL_ASYNC_CLIENT = httpx.AsyncClient
_DEFAULT_CONNECT_TIMEOUT_S = 3.0
_DEFAULT_READ_TIMEOUT_S = 30.0
_TOOL_TAG_PREFIXES = (
    "<tool_call", "<｜dsml｜", "</｜dsml｜", "<|dsml|", "</|dsml|", "to=functions.", "to=tool.",
)

_MODEL_CACHE: Dict[str, Tuple[float, List[str]]] = {}
_ENDPOINT_LAST_FAILURE: Dict[str, float] = {}
_MODEL_CACHE_TTL_S = 180.0
_FAILURE_COOLDOWN_S = 60.0

_NON_CHAT_TOKENS = (
    "embedding", "embed", "rerank", "whisper", "tts", "kokoro", "bge-", "e5-", "nomic-embed", "mxbai",
)

_PROVIDER_TO_SHIM: Dict[str, str] = {
    "vllm-2": "qwen", "vllm-4": "qwen", "vllm-5": "qwen", "qwen": "qwen", "deepseek": "qwen",
}

_PREFERRED_PROVIDERS = ("vllm-2", "vllm-4", "vllm-5", "vllm")


def is_chat_capable_model(model_id: Optional[str]) -> bool:
    """Reject embedding/reranker/audio models advertised alongside chat models."""
    if not model_id or not isinstance(model_id, str):
        return False
    low = model_id.strip().lower()
    if not low:
        return False
    return not any(tok in low for tok in _NON_CHAT_TOKENS)


@dataclass
class LLMStreamEvent:
    """Normalized streaming event yielded by `LLMGateway.stream_chat`."""

    kind: str  # "text_delta" | "tool_call" | "finish"
    text: str = ""
    tool_calls: List[Dict[str, Any]] = field(default_factory=list)
    finish_reason: str = ""
    model: str = ""
    endpoint: str = ""
    hedged: bool = False
    failover_reason: str = ""


class LLMGatewayError(RuntimeError):
    """Raised when every configured local vLLM gateway endpoint fails."""


def _parse_config_models(models_map: Dict[str, Any]) -> List[Dict[str, str]]:
    """Normalize LAS `/config?includeLocal=true` model map into preferred-ordered flat list."""
    flat: List[Dict[str, str]] = []
    seen: set[Tuple[str, str]] = set()

    def _rank(p: str) -> int:
        return _PREFERRED_PROVIDERS.index(p) if p in _PREFERRED_PROVIDERS else len(_PREFERRED_PROVIDERS)

    for prov in sorted(models_map.keys(), key=_rank):
        for entry in models_map.get(prov) or []:
            name = entry.get("name") if isinstance(entry, dict) else None
            if not is_chat_capable_model(name):
                continue
            key = (prov, name)
            if key in seen:
                continue
            seen.add(key)
            flat.append({"provider": prov, "model": name, "label": entry.get("label") or name})
    return flat


def _build_chat_payload(
    *, resolved_model: str, messages: List[Dict[str, Any]], tools: Optional[List[Dict[str, Any]]],
    temperature: float, max_tokens: int, thinking: bool,
) -> Dict[str, Any]:
    payload: Dict[str, Any] = {
        "model": resolved_model, "messages": messages, "temperature": temperature,
        "max_tokens": max_tokens, "stream": True,
        "chat_template_kwargs": {"enable_thinking": thinking, "thinking": thinking},
    }
    if tools:
        payload["tools"] = tools
        payload["tool_choice"] = "auto"
    return payload


def _accumulate_tool_deltas(tool_builders: Dict[int, Dict[str, Any]], deltas: List[Dict[str, Any]]) -> None:
    for tc in deltas:
        idx = int(tc.get("index", 0))
        slot = tool_builders.setdefault(idx, {"id": "", "type": "function", "function": {"name": "", "arguments": ""}})
        if tc.get("id"):
            slot["id"] = str(tc["id"])
        fn = tc.get("function") or {}
        if fn.get("name"):
            slot["function"]["name"] += str(fn["name"])
        if fn.get("arguments"):
            slot["function"]["arguments"] += str(fn["arguments"])


def _finalize_tool_calls(tool_builders: Dict[int, Dict[str, Any]]) -> List[Dict[str, Any]]:
    assembled: List[Dict[str, Any]] = []
    for idx in sorted(tool_builders.keys()):
        slot = tool_builders[idx]
        if not slot["id"]:
            slot["id"] = f"call_{idx}_{int(time.time() * 1000) % 100000}"
        if slot["function"]["name"]:
            assembled.append(slot)
    return assembled


def _parse_sse_chunk(raw_line: str) -> Optional[Dict[str, Any]]:
    return parse_sse_data_line(raw_line)


def _split_safe_streaming_prefix(pending: str) -> Tuple[str, str]:
    """Split `pending` into `(safe_to_emit, keep_tail)` so split tool, Harmony, or DSML tags never leak."""
    low = pending.lower()
    earliest = -1
    for prefix in _TOOL_TAG_PREFIXES:
        start = 0
        while True:
            idx = low.find(prefix, start)
            if idx < 0:
                break
            if prefix.startswith("to=") and idx > 0 and low[idx - 1].isalnum():
                start = idx + 1
                continue
            if earliest < 0 or idx < earliest:
                earliest = idx
            break
    if earliest >= 0:
        return pending[:earliest], pending[earliest:]
    # Retain any trailing suffix that could be the start of a tool/Harmony/DSML tag.
    max_hold = min(len(pending), max(len(p) for p in _TOOL_TAG_PREFIXES) - 1)
    for k in range(max_hold, 0, -1):
        suffix = low[-k:]
        if any(p.startswith(suffix) for p in _TOOL_TAG_PREFIXES):
            if suffix.startswith("t") and len(pending) > k and low[-k - 1].isalnum():
                continue
            return pending[:-k], pending[-k:]
    return pending, ""


def _last_user_message(messages: List[Dict[str, Any]]) -> str:
    for msg in reversed(messages or []):
        if msg.get("role") == "user":
            content = msg.get("content")
            if isinstance(content, str) and content.strip():
                return content.strip()
    return ""
def _extract_choice_delta(chunk: Optional[Dict[str, Any]]) -> Tuple[str, str, list, str]:
    if not chunk:
        return "", "", [], ""
    choices = chunk.get("choices") or []
    if not choices:
        return "", "", [], ""
    c0 = choices[0]
    delta = c0.get("delta") or {}
    reasoning = str(delta.get("reasoning_content") or delta.get("reasoning") or "")
    return str(c0.get("finish_reason") or ""), str(delta.get("content") or ""), list(delta.get("tool_calls") or []), reasoning


class LLMGateway:
    """Stateless local LLM client backed by LAS `/vllm-shim` + direct fallback."""

    def __init__(
        self,
        las_url: Optional[str] = None,
        shim_path: Optional[str] = None,
        fallback_endpoints: Optional[List[str]] = None,
        project: str = "html-notes-client",
        username: str = "admin",
        connect_timeout: float = _DEFAULT_CONNECT_TIMEOUT_S,
        read_timeout: Optional[float] = None,
    ) -> None:
        from app import config as _cfg

        self.las_url = (las_url or getattr(_cfg, "LAZY_AGENT_URL", None) or os.getenv("LAZY_AGENT_URL", "http://10.0.0.16:5591")).rstrip("/")
        raw_shim = shim_path or getattr(_cfg, "VLLM_SHIM_PATH", None) or os.getenv("VLLM_SHIM_PATH", "/vllm-shim/qwen")
        self.shim_path = "/" + raw_shim.strip("/")
        self._explicit_fallbacks = fallback_endpoints is not None
        self.fallback_endpoints = list(fallback_endpoints if fallback_endpoints is not None else (getattr(_cfg, "VLLM_ENDPOINTS", None) or []))
        self.project, self.username = project, username
        self.connect_timeout = connect_timeout
        if read_timeout is None:
            try:
                read_timeout = float(os.getenv("LLM_READ_TIMEOUT_S", str(_DEFAULT_READ_TIMEOUT_S)))
            except ValueError:
                read_timeout = _DEFAULT_READ_TIMEOUT_S
        self.read_timeout = max(5.0, float(read_timeout))
        self._pooled_client: Optional[httpx.AsyncClient] = None
        self._pooled_loop_id: Optional[int] = None

    @contextlib.asynccontextmanager
    async def _get_client(self, timeout: httpx.Timeout) -> AsyncIterator[httpx.AsyncClient]:
        if httpx.AsyncClient is not _REAL_ASYNC_CLIENT:
            async with httpx.AsyncClient(timeout=timeout) as client:
                yield client
            return
        loop_id = id(asyncio.get_running_loop())
        if (
            self._pooled_client is None
            or self._pooled_client.is_closed
            or self._pooled_loop_id != loop_id
        ):
            self._pooled_client = httpx.AsyncClient(
                timeout=timeout,
                limits=httpx.Limits(max_connections=20, max_keepalive_connections=10),
            )
            self._pooled_loop_id = loop_id
        yield self._pooled_client

    def _headers(self) -> Dict[str, str]:
        return {"x-project": self.project, "x-username": self.username, "Content-Type": "application/json"}

    def _fallback_endpoints(self) -> List[str]:
        if self._explicit_fallbacks:
            return list(self.fallback_endpoints)
        from app import config as _cfg
        return list(getattr(_cfg, "VLLM_ENDPOINTS", None) or [])

    def candidate_bases(self, provider: Optional[str] = None, explicit_model: Optional[str] = None) -> List[str]:
        """Ordered OpenAI-compatible base URLs ranked by adaptive health, load, and latency."""
        bases: List[str] = []
        seg = _PROVIDER_TO_SHIM.get(provider.strip().lower()) if provider else None
        if seg:
            bases.append(f"{self.las_url}/vllm-shim/{seg}")
        default_shim = f"{self.las_url}{self.shim_path}"
        if default_shim not in bases:
            bases.append(default_shim)
        for ep in self._fallback_endpoints():
            clean = (ep or "").strip().rstrip("/")
            if clean and clean not in bases:
                bases.append(clean)
        return endpoint_health.rank_bases(bases, explicit_model=explicit_model, model_cache=_MODEL_CACHE, failure_cache=_ENDPOINT_LAST_FAILURE)

    async def discover_models(self, base_url: str, client: Optional[httpx.AsyncClient] = None) -> List[str]:
        """Return all live chat-capable model IDs served at `base_url/v1/models`."""
        now = time.time()
        cached = _MODEL_CACHE.get(base_url)
        if cached and (now - cached[0]) < _MODEL_CACHE_TTL_S and cached[1]:
            return list(cached[1])
        own_client = client is None
        if own_client:
            client = httpx.AsyncClient(timeout=httpx.Timeout(4.0, connect=min(1.2, self.connect_timeout)))
        try:
            resp = await client.get(
                f"{base_url.rstrip('/')}/v1/models",
                headers={"x-project": self.project, "x-username": self.username},
                timeout=httpx.Timeout(3.0, connect=min(1.2, self.connect_timeout)),
            )
            if resp.status_code != 200:
                _ENDPOINT_LAST_FAILURE[base_url] = now
                endpoint_health.record_failure(base_url, hard=(resp.status_code >= 500))
                return []
            data = resp.json().get("data") or []
            ids = [str(e["id"]) for e in data if isinstance(e, dict) and is_chat_capable_model(e.get("id"))]
            if ids:
                _MODEL_CACHE[base_url] = (now, ids)
            return ids
        except Exception as e:
            _ENDPOINT_LAST_FAILURE[base_url] = now
            endpoint_health.record_failure(base_url, hard=True)
            logger.debug("Model discovery failed for %s: %s", base_url, e)
            return []
        finally:
            if own_client:
                await client.aclose()

    async def discover_model(self, base_url: str, client: Optional[httpx.AsyncClient] = None) -> Optional[str]:
        """Return the primary live chat model ID served at `base_url/v1/models`."""
        ids = await self.discover_models(base_url, client=client)
        return ids[0] if ids else None

    async def _discover_fallback_models(self) -> List[Dict[str, str]]:
        async with httpx.AsyncClient(timeout=httpx.Timeout(4.0, connect=2.0)) as client:
            for base in self.candidate_bases():
                mid = await self.discover_model(base, client=client)
                if mid:
                    prov = "qwen" if "/vllm-shim/" in base else "vllm"
                    return [{"provider": prov, "model": mid, "label": mid}]
        return []

    async def list_models(self) -> List[Dict[str, str]]:
        """Return chat-capable models for the UI model picker (LAS /config first)."""
        try:
            async with httpx.AsyncClient(timeout=httpx.Timeout(6.0, connect=2.5)) as client:
                resp = await client.get(
                    f"{self.las_url}/config?includeLocal=true",
                    headers={"x-project": self.project, "x-username": self.username},
                )
                if resp.status_code == 200:
                    models_map = (resp.json().get("textToText") or {}).get("models") or {}
                    flat = _parse_config_models(models_map)
                    if flat:
                        return flat
        except Exception as e:
            logger.debug("LAS /config model list failed (%s); falling back to /vllm-shim", e)
        return await self._discover_fallback_models()

    async def canary_status(self) -> Dict[str, Any]:
        """Read-only probe of LAS `/vllm-shim/canary` (or direct `/v1/models` fallback)."""
        try:
            async with httpx.AsyncClient(timeout=httpx.Timeout(4.0, connect=2.0)) as client:
                resp = await client.get(f"{self.las_url}/vllm-shim/canary", headers=self._headers())
                if resp.status_code == 200:
                    body = resp.json()
                    return {
                        "ok": bool(body.get("ok", True)), "gateway": self.las_url,
                        "shim": f"{self.las_url}{self.shim_path}",
                        "healthy_generation_boxes": body.get("healthy_generation_boxes", 0),
                        "upstreams": body.get("upstreams", []),
                    }
        except Exception as e:
            logger.debug("LAS /vllm-shim/canary probe failed: %s", e)

        for base in self._fallback_endpoints():
            mid = await self.discover_model(base)
            if mid:
                return {
                    "ok": True, "gateway": base, "shim": "direct-fallback",
                    "model": mid, "warning": f"LAS {self.las_url} unavailable; using direct vLLM fallback",
                }
        return {"ok": False, "gateway": self.las_url, "error": "No local vLLM endpoint reachable"}

    async def _resolve_endpoint_model(
        self,
        base: str,
        explicit_model: Optional[str],
        client: httpx.AsyncClient,
        *,
        strict_explicit: bool = False,
        advertised: Optional[List[str]] = None,
    ) -> Optional[str]:
        """Pick the right model ID for `base`, honoring user-selected `explicit_model` when served."""
        if advertised is None:
            advertised = await self.discover_models(base, client=client)
        if explicit_model:
            if explicit_model in advertised:
                return explicit_model
            if strict_explicit:
                return None
            if not advertised:
                return explicit_model
        return advertised[0] if advertised else None

    def _consume_content_delta(
        self, content: str, state: Dict[str, Any], resolved_model: str, base: str,
    ) -> List[LLMStreamEvent]:
        if state["holding_markup"]:
            state["held_parts"].append(content)
            return []
        events: List[LLMStreamEvent] = []
        buf = state["pending_tail"] + content
        state["pending_tail"] = ""
        while buf:
            safe, tail = _split_safe_streaming_prefix(buf)
            low_tail = tail.lower()
            if not any(low_tail.startswith(p) for p in _TOOL_TAG_PREFIXES):
                state["pending_tail"] = tail
                if safe:
                    state["emitted_text"] += safe
                    events.extend(self._emit_non_ws_delta(safe, state, resolved_model, base))
                break
            prefix_so_far = state["emitted_text"] + safe
            full_here = prefix_so_far + tail
            if is_position_in_code_span(full_here, len(prefix_so_far)):
                # Advance past this closed code span so any subsequent genuine tool marker is still caught.
                close_end = len(prefix_so_far) + 1
                for p in _TOOL_TAG_PREFIXES:
                    if low_tail.startswith(p):
                        close_end = len(prefix_so_far) + len(p)
                        break
                while close_end < len(full_here) and is_position_in_code_span(full_here, close_end):
                    close_end += 1
                if close_end < len(full_here) and full_here[close_end] in ("`", "~"):
                    close_end += 1
                chunk_out = full_here[len(state["emitted_text"]) : close_end]
                state["emitted_text"] += chunk_out
                if chunk_out:
                    events.extend(self._emit_non_ws_delta(chunk_out, state, resolved_model, base))
                buf = full_here[close_end:]
                continue
            in_open_code = is_position_in_open_code_span(full_here, len(prefix_so_far))
            state["holding_markup"] = True
            if not in_open_code:
                if "dsml" in low_tail:
                    state["saw_dsml"] = True
                if low_tail.startswith(("to=functions.", "to=tool.")):
                    state["saw_harmony"] = True
            state["held_parts"].append(tail)
            if safe:
                state["emitted_text"] = prefix_so_far
                events.extend(self._emit_non_ws_delta(safe, state, resolved_model, base))
            break
        return events

    async def _consume_sse_response(
        self, resp: httpx.Response, base: str, resolved_model: str,
        tool_builders: Dict[int, Dict[str, Any]], state: Dict[str, Any],
    ) -> AsyncIterator[LLMStreamEvent]:
        async for raw_line in resp.aiter_lines():
            reason, content, tc_deltas, reasoning = _extract_choice_delta(_parse_sse_chunk(raw_line))
            if reason:
                state["finish_reason"] = reason
            if reasoning:
                state["saw_reasoning"] = True
            if content:
                for ev in self._consume_content_delta(content, state, resolved_model, base):
                    yield ev
            if tc_deltas:
                _accumulate_tool_deltas(tool_builders, tc_deltas)

    def _emit_non_ws_delta(self, text: str, state: Dict[str, Any], resolved_model: str, base: str) -> List[LLMStreamEvent]:
        """Buffer leading whitespace until substantive text arrives so whitespace-only streams fail over."""
        if not state["emitted_any"]:
            state["leading_ws"] += text
            if not state["leading_ws"].strip():
                return []
            text = state["leading_ws"]
            state["leading_ws"] = ""
        state["emitted_any"] = True
        return [LLMStreamEvent(kind="text_delta", text=text, model=resolved_model, endpoint=base)]

    @staticmethod
    def _remaining_after_prefix(cleaned_full: str, prefix: str) -> str:
        prefix_r = prefix.rstrip()
        prefix_s = prefix.strip()
        if cleaned_full.startswith(prefix):
            return cleaned_full[len(prefix) :]
        if prefix_r and cleaned_full == prefix_r:
            return ""
        if prefix_r and cleaned_full.startswith(prefix_r):
            return cleaned_full[len(prefix_r) :].lstrip()
        if prefix_s and cleaned_full == prefix_s:
            return ""
        if prefix_s and cleaned_full.startswith(prefix_s):
            return cleaned_full[len(prefix_s) :]
        return cleaned_full

    @staticmethod
    def _record_markup_flags(state: Dict[str, Any], raw_text: str) -> None:
        low = raw_text.lower()
        if any(tok in low for tok in ("dsml", "｜dsml｜", "<|dsml|", "</|dsml|", "｜", "<|", "</|")):
            state["saw_dsml"] = True
        if "to=functions." in low or "to=tool." in low or "to=" in low:
            state["saw_harmony"] = True

    def _flush_eof_buffers(
        self,
        state: Dict[str, Any],
        assembled: List[Dict[str, Any]],
        allowed_tools: set[str],
        resolved_model: str,
        base: str,
    ) -> Tuple[List[LLMStreamEvent], List[Dict[str, Any]]]:
        """Flush buffered tail/held markup at EOF, honoring closed inline code spans."""
        events: List[LLMStreamEvent] = []
        if state["pending_tail"]:
            tail_text = state["pending_tail"]
            prefix = state["emitted_text"]
            full_tail = prefix + tail_text
            if not is_position_in_code_span(full_tail, len(prefix)):
                stripped_full = strip_dangling_tool_markup(full_tail)
                stripped_tail = stripped_full[len(prefix) :] if stripped_full.startswith(prefix) else ""
                if stripped_tail != tail_text:
                    self._record_markup_flags(state, tail_text)
                tail_text = stripped_tail
            if tail_text:
                state["emitted_text"] += tail_text
                events.extend(self._emit_non_ws_delta(tail_text, state, resolved_model, base))
        if state["held_parts"]:
            held_text = "".join(state["held_parts"])
            prefix = state["emitted_text"]
            full_text = prefix + held_text
            in_closed_code = is_position_in_code_span(full_text, len(prefix))
            recovered: List[Dict[str, Any]] = []
            if not assembled and allowed_tools:
                cleaned_full, recovered = extract_inline_tool_calls(full_text, allowed_names=allowed_tools)
            else:
                cleaned_full = full_text
            if recovered:
                assembled = recovered
            stripped_full = strip_dangling_tool_markup(cleaned_full)
            if stripped_full != cleaned_full or (not in_closed_code and not recovered):
                self._record_markup_flags(state, held_text)
            remaining = self._remaining_after_prefix(stripped_full, prefix)
            if remaining.strip() or (in_closed_code and remaining):
                state["emitted_text"] += remaining
                events.extend(self._emit_non_ws_delta(remaining, state, resolved_model, base))
        return events, assembled

    async def _stream_single_base(
        self, client: httpx.AsyncClient, base: str, resolved_model: str, payload: Dict[str, Any],
    ) -> AsyncIterator[LLMStreamEvent]:
        """Stream one OpenAI `/v1/chat/completions` attempt; never fails over after emitting output."""
        url = f"{base.rstrip('/')}/v1/chat/completions"
        tool_builders: Dict[int, Dict[str, Any]] = {}
        state: Dict[str, Any] = {
            "emitted_any": False, "finish_reason": "", "saw_reasoning": False,
            "holding_markup": False, "saw_dsml": False, "saw_harmony": False,
            "held_parts": [], "pending_tail": "", "leading_ws": "", "emitted_text": "",
        }
        allowed_tools = offered_tool_names(payload.get("tools"))
        try:
            async with client.stream("POST", url, headers=self._headers(), json=payload) as resp:
                if resp.status_code != 200:
                    body = (await resp.aread()).decode("utf-8", errors="ignore")[:300]
                    _ENDPOINT_LAST_FAILURE[base] = time.time()
                    _MODEL_CACHE.pop(base, None)
                    raise _RetryableEndpointError(f"{base} HTTP {resp.status_code}: {body}", hard_failure=(resp.status_code >= 500))
                async for ev in self._consume_sse_response(resp, base, resolved_model, tool_builders, state):
                    yield ev

            assembled = _finalize_tool_calls(tool_builders)
            eof_events, assembled = self._flush_eof_buffers(state, assembled, allowed_tools, resolved_model, base)
            for ev in eof_events:
                yield ev
            if assembled:
                state["emitted_any"] = True
                yield LLMStreamEvent(
                    kind="tool_call", tool_calls=assembled,
                    finish_reason=state["finish_reason"] or "tool_calls", model=resolved_model, endpoint=base,
                )
            leaked_markup = state["saw_dsml"] or state["saw_harmony"]
            if leaked_markup and not assembled and (allowed_tools or not state["emitted_any"]):
                kind = "Harmony" if state["saw_harmony"] else "DSML"
                raise _RetryableEndpointError(
                    f"{base} ({resolved_model}) leaked raw {kind} tool markup without executing a valid tool call"
                )
            if not state["emitted_any"]:
                reason = state["finish_reason"] or "none"
                note = " (reasoning exhausted budget)" if state["saw_reasoning"] else ""
                raise _RetryableEndpointError(f"{base} returned no content or tool calls (finish_reason={reason}){note}")
            yield LLMStreamEvent(
                kind="finish", finish_reason=state["finish_reason"] or ("tool_calls" if assembled else "stop"),
                model=resolved_model, endpoint=base,
            )
        except (_RetryableEndpointError, asyncio.CancelledError):
            raise
        except Exception as e:
            _ENDPOINT_LAST_FAILURE[base] = time.time()
            endpoint_health.record_failure(base, hard=True)
            _MODEL_CACHE.pop(base, None)
            if state["emitted_any"]:
                raise LLMGatewayError(f"{base} failed mid-stream after partial output: {type(e).__name__}: {e}") from e
            raise _RetryableEndpointError(f"{base} transport error: {type(e).__name__}: {e}", hard_failure=True) from e

    async def _ordered_attempts(
        self, bases: List[str], explicit_model: Optional[str], client: httpx.AsyncClient,
    ) -> List[Tuple[str, str]]:
        """Build `(base, model)` attempts from a single concurrent discovery pass, promoting a distinct backup model."""
        discovered: Dict[str, List[str]] = {}
        if len(bases) > 1:
            results = await asyncio.gather(*(self.discover_models(b, client=client) for b in bases), return_exceptions=True)
            for base, res in zip(bases, results):
                discovered[base] = res if isinstance(res, list) else []
        elif len(bases) == 1:
            discovered[bases[0]] = await self.discover_models(bases[0], client=client)

        attempts: List[Tuple[str, str]] = []
        seen_bases: set[str] = set()
        if explicit_model:
            for base in bases:
                mid = await self._resolve_endpoint_model(base, explicit_model, client, strict_explicit=True, advertised=discovered.get(base, []))
                if mid:
                    attempts.append((base, mid))
                    seen_bases.add(base)
        for base in bases:
            if base in seen_bases:
                continue
            mid = await self._resolve_endpoint_model(base, explicit_model, client, strict_explicit=False, advertised=discovered.get(base, []))
            if mid:
                attempts.append((base, mid))
                seen_bases.add(base)
        # Promote the first distinct model to index 1 so hedging races two different backends/models.
        if not explicit_model and len(attempts) >= 3:
            primary_model = attempts[0][1]
            if attempts[1][1] == primary_model:
                for idx in range(2, len(attempts)):
                    if attempts[idx][1] != primary_model and not endpoint_health.is_cooling(attempts[idx][0]):
                        attempts.insert(1, attempts.pop(idx))
                        break
        return attempts

    async def _collect_validated_attempt(
        self, client: httpx.AsyncClient, base: str, resolved_model: str, payload: Dict[str, Any], user_message: str,
    ) -> List[LLMStreamEvent]:
        """Collect one buffered tool-enabled attempt; any stream failure or echo is safely retryable."""
        events: List[LLMStreamEvent] = []
        text_parts: List[str] = []
        has_tools = False
        try:
            async for ev in self._stream_single_base(client, base, resolved_model, payload):
                events.append(ev)
                if ev.kind == "text_delta" and ev.text:
                    text_parts.append(ev.text)
                elif ev.kind == "tool_call" and ev.tool_calls:
                    has_tools = True
        except LLMGatewayError as e:
            raise _RetryableEndpointError(str(e)) from e
        if not has_tools:
            joined = "".join(text_parts).strip()
            if payload.get("tools"):
                if is_degenerate_prompt_echo(joined, user_message):
                    raise _RetryableEndpointError(f"{base} ({resolved_model}) returned degenerate prompt-echo/markup without tool calls")
            elif looks_like_tool_markup(joined) or has_repetitive_line_loop(joined):
                raise _RetryableEndpointError(f"{base} ({resolved_model}) leaked markup or repetition loop on final pass")
        return events

    async def stream_chat(
        self,
        messages: List[Dict[str, Any]],
        *,
        tools: Optional[List[Dict[str, Any]]] = None,
        model: Optional[str] = None,
        provider: Optional[str] = None,
        temperature: float = 0.25,
        max_tokens: int = 2048,
        thinking: bool = False,
        validate_full: bool = False,
    ) -> AsyncIterator[LLMStreamEvent]:
        """Stream an OpenAI-compatible chat completion with hedged dual-box failover on tool passes."""
        explicit_model = model.strip() if isinstance(model, str) and is_chat_capable_model(model) else None
        bases = self.candidate_bases(provider=provider, explicit_model=explicit_model)
        timeout = httpx.Timeout(self.read_timeout, connect=self.connect_timeout)
        last_error = NO_ENDPOINT_ERROR
        user_msg = _last_user_message(messages)

        async with self._get_client(timeout) as client:
            if not explicit_model:
                endpoint_health.refresh_canary_background(self.las_url, self._headers())
            attempts = await self._ordered_attempts(bases, explicit_model, client)
            if tools and attempts:
                async def _run_one(base: str, resolved_model: str) -> List[LLMStreamEvent]:
                    payload = _build_chat_payload(
                        resolved_model=resolved_model, messages=messages, tools=tools,
                        temperature=temperature, max_tokens=max_tokens, thinking=thinking,
                    )
                    return await self._collect_validated_attempt(client, base, resolved_model, payload, user_msg)

                try:
                    hedge_delay = None if (not explicit_model and len(attempts) >= 2 and not endpoint_health.is_cooling(attempts[1][0])) else 3600.0
                    outcome = await run_hedged_attempts(attempts, _run_one, _RetryableEndpointError, hedge_delay_s=hedge_delay)
                    for ev in outcome.events:
                        if ev.kind == "finish":
                            ev.hedged = outcome.hedged
                            ev.failover_reason = outcome.failover_reason
                        yield ev
                    return
                except _RetryableEndpointError as e:
                    raise LLMGatewayError(str(e)) from e

            for base, resolved_model in attempts:
                payload = _build_chat_payload(
                    resolved_model=resolved_model, messages=messages, tools=tools,
                    temperature=temperature, max_tokens=max_tokens, thinking=thinking,
                )
                try:
                    t_start = time.monotonic()
                    if validate_full:
                        for ev in await self._collect_validated_attempt(client, base, resolved_model, payload, user_msg):
                            yield ev
                    else:
                        async for ev in self._stream_single_base(client, base, resolved_model, payload):
                            yield ev
                    endpoint_health.record_success(base, (time.monotonic() - t_start) * 1000.0)
                    return
                except _RetryableEndpointError as e:
                    endpoint_health.record_failure(base, hard=e.hard_failure)
                    last_error = str(e)
                    logger.warning("LLMGateway failover: %s", last_error)
                    continue

        raise LLMGatewayError(last_error)

    async def complete_text(
        self,
        messages: List[Dict[str, Any]],
        *,
        model: Optional[str] = None,
        provider: Optional[str] = None,
        temperature: float = 0.2,
        max_tokens: int = 1024,
    ) -> str:
        """Non-streaming text completion over the same LAS shim + fallback chain."""
        parts: List[str] = []
        async for ev in self.stream_chat(
            messages, tools=None, model=model, provider=provider,
            temperature=temperature, max_tokens=max_tokens, thinking=False, validate_full=True,
        ):
            if ev.kind == "text_delta" and ev.text:
                parts.append(ev.text)
        return "".join(parts).strip()


class _RetryableEndpointError(RuntimeError):
    """Internal error signaling safe pre-output failover to the next endpoint."""

    def __init__(self, message: str, *, hard_failure: bool = False) -> None:
        super().__init__(message)
        self.hard_failure = hard_failure


_default_gateway: Optional[LLMGateway] = None


def reset_caches() -> None:
    _MODEL_CACHE.clear()
    _ENDPOINT_LAST_FAILURE.clear()
    endpoint_health.reset()
    if _default_gateway is not None:
        _default_gateway._pooled_client = _default_gateway._pooled_loop_id = None


def get_llm_gateway() -> LLMGateway:
    global _default_gateway
    if _default_gateway is None:
        _default_gateway = LLMGateway()
    return _default_gateway
