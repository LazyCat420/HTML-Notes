"""Consolidated local LLM gateway client for html-notes's in-repo harness.

Routes all model discovery and chat completions through lazy-agent-service's
stateless `/vllm-shim/*` proxy by default (pooled GPU load-balancing, automatic
Qwen/DeepSeek thinking-flag translation, shared concurrency budget), with
automatic failover to direct local `VLLM_ENDPOINTS` if LAS is unreachable.

100% local vLLM only — never hardcodes a model slug and never calls cloud APIs.
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import time
from dataclasses import dataclass, field
from typing import Any, AsyncGenerator, Dict, List, Optional, Tuple

import httpx

logger = logging.getLogger("html_notes.harness.llm_gateway")

NO_THINKING_KWARGS: Dict[str, Any] = {"enable_thinking": False, "thinking": False}

# Provider dropdown id -> LAS /vllm-shim/<upstream> segment.
_PROVIDER_TO_SHIM: Dict[str, str] = {
    "vllm-2": "gold-spark",
    "gold-spark": "gold-spark",
    "vllm-4": "qwen",
    "vllm-5": "qwen",
    "qwen": "qwen",
    "dell1": "dell1",
    "dell2": "dell2",
    "vllm": "jetson",
    "jetson": "jetson",
}

_NON_CHAT_TOKENS = (
    "embed",
    "embedding",
    "rerank",
    "whisper",
    "tts",
    "stt",
    "bge-",
    "e5-",
    "nomic-embed",
    "mxbai-embed",
)

# Sticky failover & short model-id cache (keyed by base URL)
_MODEL_CACHE: Dict[str, Tuple[float, str]] = {}
_MODEL_CACHE_TTL_S = 60.0
_ENDPOINT_LAST_FAILURE: Dict[str, float] = {}
_FAILURE_COOLDOWN_S = 60.0


def is_chat_capable_model(model_id: Optional[str]) -> bool:
    """True when a discovered model id is suitable for chat/tool completions."""
    if not model_id or not isinstance(model_id, str):
        return False
    low = model_id.strip().lower()
    if not low:
        return False
    return not any(tok in low for tok in _NON_CHAT_TOKENS)


def reset_caches() -> None:
    """Clear endpoint model cache and sticky failure timestamps (for tests)."""
    _MODEL_CACHE.clear()
    _ENDPOINT_LAST_FAILURE.clear()


@dataclass
class ToolCallDelta:
    index: int
    id: str = ""
    name: str = ""
    arguments_chunk: str = ""


@dataclass
class LLMStreamEvent:
    kind: str  # "text_delta" | "tool_call" | "finish"
    text: str = ""
    tool_calls: List[Dict[str, Any]] = field(default_factory=list)
    finish_reason: str = ""
    model: str = ""
    endpoint: str = ""


class LLMGatewayError(RuntimeError):
    """Raised when every configured local vLLM gateway endpoint fails."""


class LLMGateway:
    """Stateless local LLM client backed by LAS `/vllm-shim` + direct fallback."""

    def __init__(
        self,
        las_url: Optional[str] = None,
        shim_path: Optional[str] = None,
        fallback_endpoints: Optional[List[str]] = None,
        project: str = "html-notes-client",
        username: str = "admin",
        connect_timeout: float = 4.0,
        read_timeout: float = 90.0,
    ) -> None:
        from app import config as _cfg

        self.las_url = (las_url or getattr(_cfg, "LAZY_AGENT_URL", None) or os.getenv("LAZY_AGENT_URL", "http://10.0.0.16:5591")).rstrip("/")
        raw_shim = shim_path or getattr(_cfg, "VLLM_SHIM_PATH", None) or os.getenv("VLLM_SHIM_PATH", "/vllm-shim/qwen")
        self.shim_path = "/" + raw_shim.strip("/")
        self._explicit_fallbacks = fallback_endpoints is not None
        self.fallback_endpoints = list(
            fallback_endpoints
            if fallback_endpoints is not None
            else (getattr(_cfg, "VLLM_ENDPOINTS", None) or [])
        )
        self.project = project
        self.username = username
        self.connect_timeout = connect_timeout
        self.read_timeout = read_timeout

    def _headers(self) -> Dict[str, str]:
        return {
            "x-project": self.project,
            "x-username": self.username,
            "Content-Type": "application/json",
        }

    def _fallback_endpoints(self) -> List[str]:
        if self._explicit_fallbacks:
            return list(self.fallback_endpoints)
        from app import config as _cfg
        return list(getattr(_cfg, "VLLM_ENDPOINTS", None) or [])

    def candidate_bases(self, provider: Optional[str] = None) -> List[str]:
        """Ordered list of OpenAI-compatible base URLs to try (LAS shim first)."""
        bases: List[str] = []
        if provider:
            seg = _PROVIDER_TO_SHIM.get(provider.strip().lower())
            if seg:
                bases.append(f"{self.las_url}/vllm-shim/{seg}")
        default_shim = f"{self.las_url}{self.shim_path}"
        if default_shim not in bases:
            bases.append(default_shim)
        for ep in self._fallback_endpoints():
            clean = (ep or "").strip().rstrip("/")
            if clean and clean not in bases:
                bases.append(clean)
        now = time.time()
        # Sort cooled-down failed endpoints to the end while preserving priority order.
        return sorted(
            bases,
            key=lambda u: 1 if _ENDPOINT_LAST_FAILURE.get(u, 0.0) > now - _FAILURE_COOLDOWN_S else 0,
        )

    async def discover_model(self, base_url: str, client: Optional[httpx.AsyncClient] = None) -> Optional[str]:
        """Dynamically discover the live chat model id served at `base_url/v1/models`."""
        now = time.time()
        cached = _MODEL_CACHE.get(base_url)
        if cached and (now - cached[0]) < _MODEL_CACHE_TTL_S and is_chat_capable_model(cached[1]):
            return cached[1]

        own_client = client is None
        if own_client:
            client = httpx.AsyncClient(timeout=httpx.Timeout(5.0, connect=min(2.5, self.connect_timeout)))
        try:
            resp = await client.get(f"{base_url.rstrip('/')}/v1/models", headers={"x-project": self.project, "x-username": self.username})
            if resp.status_code != 200:
                return None
            data = resp.json().get("data") or []
            for entry in data:
                mid = entry.get("id") if isinstance(entry, dict) else None
                if is_chat_capable_model(mid):
                    _MODEL_CACHE[base_url] = (now, mid)
                    return mid
            return None
        except Exception as e:
            logger.debug("Model discovery failed for %s: %s", base_url, e)
            return None
        finally:
            if own_client:
                await client.aclose()

    async def list_models(self) -> List[Dict[str, str]]:
        """Return chat-capable models for the UI model picker (LAS /config-local first)."""
        flat: List[Dict[str, str]] = []
        seen: set[Tuple[str, str]] = set()
        preferred = ("vllm-2", "vllm-4", "vllm-5", "vllm")

        try:
            async with httpx.AsyncClient(timeout=httpx.Timeout(6.0, connect=2.5)) as client:
                resp = await client.get(
                    f"{self.las_url}/config?includeLocal=true",
                    headers={"x-project": self.project, "x-username": self.username},
                )
                if resp.status_code == 200:
                    models_map = (resp.json().get("textToText") or {}).get("models") or {}

                    def _rank(p: str) -> int:
                        return preferred.index(p) if p in preferred else len(preferred)

                    for prov in sorted(models_map.keys(), key=_rank):
                        for entry in models_map.get(prov) or []:
                            name = entry.get("name") if isinstance(entry, dict) else None
                            if not is_chat_capable_model(name):
                                continue
                            key = (prov, name)
                            if key in seen:
                                continue
                            seen.add(key)
                            flat.append({
                                "provider": prov,
                                "model": name,
                                "label": (entry.get("label") or name),
                            })
        except Exception as e:
            logger.debug("LAS /config model list failed (%s); falling back to /vllm-shim", e)

        if flat:
            return flat

        # Fallback: query pooled shim / direct vLLM endpoints dynamically
        async with httpx.AsyncClient(timeout=httpx.Timeout(4.0, connect=2.0)) as client:
            for base in self.candidate_bases():
                mid = await self.discover_model(base, client=client)
                if mid:
                    prov = "qwen" if "/vllm-shim/" in base else "vllm"
                    key = (prov, mid)
                    if key not in seen:
                        seen.add(key)
                        flat.append({"provider": prov, "model": mid, "label": mid})
                    break
        return flat

    async def canary_status(self) -> Dict[str, Any]:
        """Read-only probe of LAS `/vllm-shim/canary` (or direct `/v1/models` fallback)."""
        try:
            async with httpx.AsyncClient(timeout=httpx.Timeout(4.0, connect=2.0)) as client:
                resp = await client.get(
                    f"{self.las_url}/vllm-shim/canary",
                    headers={"x-project": self.project, "x-username": self.username},
                )
                if resp.status_code == 200:
                    body = resp.json()
                    return {
                        "ok": bool(body.get("ok", True)),
                        "gateway": self.las_url,
                        "shim": f"{self.las_url}{self.shim_path}",
                        "healthy_generation_boxes": body.get("healthy_generation_boxes", 0),
                        "upstreams": body.get("upstreams", []),
                    }
        except Exception as e:
            logger.debug("LAS /vllm-shim/canary probe failed: %s", e)

        # Fallback: check if any direct vLLM endpoint answers /v1/models
        for base in self._fallback_endpoints():
            mid = await self.discover_model(base)
            if mid:
                return {
                    "ok": True,
                    "gateway": base,
                    "shim": "direct-fallback",
                    "model": mid,
                    "warning": f"LAS {self.las_url} unavailable; using direct vLLM fallback",
                }
        return {"ok": False, "gateway": self.las_url, "error": "No local vLLM endpoint reachable"}

    async def stream_chat(
        self,
        messages: List[Dict[str, Any]],
        *,
        tools: Optional[List[Dict[str, Any]]] = None,
        model: Optional[str] = None,
        provider: Optional[str] = None,
        temperature: float = 0.2,
        max_tokens: int = 3072,
        thinking: bool = False,
    ) -> AsyncGenerator[LLMStreamEvent, None]:
        """Stream an OpenAI-compatible chat completion with tool-call assembly."""
        bases = self.candidate_bases(provider=provider)
        last_error: Optional[str] = None
        explicit_model = model if is_chat_capable_model(model) else None

        for base in bases:
            try:
                timeout = httpx.Timeout(self.read_timeout, connect=self.connect_timeout)
                async with httpx.AsyncClient(timeout=timeout) as client:
                    # Prefer dynamically discovered model on this endpoint unless explicit matches
                    discovered = await self.discover_model(base, client=client)
                    resolved_model = discovered or explicit_model
                    if explicit_model and discovered and explicit_model == discovered:
                        resolved_model = explicit_model
                    if not resolved_model:
                        last_error = f"No chat model advertised at {base}/v1/models"
                        continue

                    payload: Dict[str, Any] = {
                        "model": resolved_model,
                        "messages": messages,
                        "temperature": temperature,
                        "max_tokens": max_tokens,
                        "stream": True,
                        "chat_template_kwargs": (
                            {"enable_thinking": True, "thinking": True}
                            if thinking
                            else dict(NO_THINKING_KWARGS)
                        ),
                    }
                    if tools:
                        payload["tools"] = tools
                        payload["tool_choice"] = "auto"

                    tool_builders: Dict[int, Dict[str, Any]] = {}
                    finish_reason = ""
                    saw_any_event = False

                    async with client.stream(
                        "POST",
                        f"{base.rstrip('/')}/v1/chat/completions",
                        json=payload,
                        headers=self._headers(),
                    ) as resp:
                        if resp.status_code != 200:
                            body_preview = (await resp.aread()).decode("utf-8", errors="ignore")[:240]
                            last_error = f"{base} returned HTTP {resp.status_code}: {body_preview}"
                            logger.warning("LLMGateway error: %s", last_error)
                            if resp.status_code >= 500 or resp.status_code == 429:
                                _ENDPOINT_LAST_FAILURE[base] = time.time()
                                _MODEL_CACHE.pop(base, None)
                            continue

                        async for raw_line in resp.aiter_lines():
                            line = (raw_line or "").strip()
                            if not line or not line.startswith("data:"):
                                continue
                            data_str = line[5:].strip()
                            if data_str == "[DONE]":
                                break
                            try:
                                chunk = json.loads(data_str)
                            except json.JSONDecodeError:
                                continue

                            choices = chunk.get("choices") or []
                            if not choices:
                                continue
                            choice = choices[0] or {}
                            if choice.get("finish_reason"):
                                finish_reason = str(choice["finish_reason"])
                            delta = choice.get("delta") or {}

                            content = delta.get("content")
                            if content:
                                saw_any_event = True
                                yield LLMStreamEvent(
                                    kind="text_delta",
                                    text=content,
                                    model=resolved_model,
                                    endpoint=base,
                                )

                            for tc in delta.get("tool_calls") or []:
                                saw_any_event = True
                                idx = int(tc.get("index", 0))
                                slot = tool_builders.setdefault(
                                    idx,
                                    {"id": "", "type": "function", "function": {"name": "", "arguments": ""}},
                                )
                                if tc.get("id"):
                                    slot["id"] = str(tc["id"])
                                fn = tc.get("function") or {}
                                if fn.get("name"):
                                    slot["function"]["name"] += str(fn["name"])
                                if fn.get("arguments"):
                                    slot["function"]["arguments"] += str(fn["arguments"])

                    assembled_calls: List[Dict[str, Any]] = []
                    for idx in sorted(tool_builders.keys()):
                        slot = tool_builders[idx]
                        if not slot["id"]:
                            slot["id"] = f"call_{idx}_{int(time.time() * 1000) % 100000}"
                        if slot["function"]["name"]:
                            assembled_calls.append(slot)

                    if assembled_calls:
                        yield LLMStreamEvent(
                            kind="tool_call",
                            tool_calls=assembled_calls,
                            finish_reason=finish_reason or "tool_calls",
                            model=resolved_model,
                            endpoint=base,
                        )
                    yield LLMStreamEvent(
                        kind="finish",
                        finish_reason=finish_reason or ("tool_calls" if assembled_calls else "stop"),
                        model=resolved_model,
                        endpoint=base,
                    )
                    if saw_any_event or finish_reason:
                        return
                    last_error = f"{base} returned an empty stream"
            except (httpx.ConnectError, httpx.ReadTimeout, httpx.ConnectTimeout, httpx.RemoteProtocolError) as e:
                _ENDPOINT_LAST_FAILURE[base] = time.time()
                _MODEL_CACHE.pop(base, None)
                last_error = f"{base} transport error: {type(e).__name__}: {e}"
                logger.warning("LLMGateway failover: %s", last_error)
                continue
            except asyncio.CancelledError:
                raise
            except Exception as e:
                _MODEL_CACHE.pop(base, None)
                last_error = f"{base} unexpected error: {type(e).__name__}: {e}"
                logger.warning("LLMGateway error: %s", last_error)
                continue

        raise LLMGatewayError(last_error or "No local vLLM endpoint reachable")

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
            messages,
            tools=None,
            model=model,
            provider=provider,
            temperature=temperature,
            max_tokens=max_tokens,
            thinking=False,
        ):
            if ev.kind == "text_delta" and ev.text:
                parts.append(ev.text)
        return "".join(parts).strip()


_default_gateway: Optional[LLMGateway] = None


def get_llm_gateway() -> LLMGateway:
    global _default_gateway
    if _default_gateway is None:
        _default_gateway = LLMGateway()
    return _default_gateway
