"""HTTP & SSE runtime client for `lazy-agent-service` (`/v1/runs`) inside `html-notes`."""

from __future__ import annotations

import asyncio
import json
import logging
import os
from typing import Any, AsyncIterator, List, Optional, Union
from urllib.parse import quote

import httpx
from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, constr, field_validator

logger = logging.getLogger("html-notes.lib.las_client")

WIRE_CONTRACT_VERSION = "runtime-wire.v1.0.0"
WIRE_CONTRACT_SHA256 = "sha256-7eda854107eb351e69532eea929994aa7bf9faa20598a42c7395e4cdb326cdf7"
TERMINAL_EVENT_TYPES: frozenset[str] = frozenset(
    {"run.completed", "run.failed", "run.cancelled", "run.timed_out"}
)
_CANONICAL_WIRE_EVENT_TYPES: frozenset[str] = frozenset(
    {
        "run.admitted",
        "run.started",
        "run.created",
        "run.warning",
        "message.delta",
        "message.completed",
        "tool.invoked",
        "tool.called",
        "tool.completed",
        "tool.result",
        "tool.failed",
        "approval.required",
        "approval.resolved",
        "worker.dispatched",
        "worker.completed",
        "run.completed",
        "run.failed",
        "run.cancelled",
    }
)


def _runtime_token() -> Optional[str]:
    return (
        os.environ.get("RUNTIME_API_TOKEN")
        or os.environ.get("RUNTIME_AUTH_SECRET")
        or os.environ.get("INTERNAL_EXECUTE_TOKEN")
        or None
    )


class RunBudget(BaseModel):
    model_config = ConfigDict(populate_by_name=True, extra="allow")
    max_tokens: Optional[int] = Field(default=None, alias="maxTokens", ge=0, le=9007199254740991)
    max_tool_calls: Optional[int] = Field(default=None, alias="maxToolCalls", ge=0, le=50)
    max_retries: Optional[int] = Field(default=None, alias="maxRetries", ge=0, le=10)
    max_duration_ms: Optional[int] = Field(default=None, alias="maxDurationMs", ge=0, le=600000)


class Message(BaseModel):
    model_config = ConfigDict(populate_by_name=True, extra="allow")
    role: str
    content: str


class CreateRunRequest(BaseModel):
    model_config = ConfigDict(populate_by_name=True, extra="allow")
    profile_id: str = Field(..., alias="profileId")
    profile_version: Optional[str] = Field(default=None, alias="profileVersion")
    input: Union[str, List[Union[Message, dict[str, Any]]]]
    model: Optional[str] = None
    budget: Optional[RunBudget] = None
    tools: Optional[List[dict[str, Any]]] = None
    stream: bool = False
    idempotency_key: Optional[str] = Field(default=None, alias="idempotencyKey")


class _CanonicalWireEvent(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: constr(min_length=1)
    run_id: constr(min_length=1)
    runId: Optional[str] = None
    type: str
    timestamp: AwareDatetime
    data: dict[str, Any]


class RunEvent(BaseModel):
    model_config = ConfigDict(populate_by_name=True, extra="allow")
    id: constr(min_length=1)
    run_id: constr(min_length=1) = Field(..., alias="runId")
    type: str
    timestamp: AwareDatetime
    data: dict[str, Any] = Field(default_factory=dict)

    @field_validator("type")
    @classmethod
    def validate_type_not_empty(cls, v: str) -> str:
        if not v or not v.strip():
            raise ValueError("Event 'type' cannot be empty")
        return v


def _validate_wire_event(raw: dict[str, Any]) -> RunEvent:
    """Validate canonical wire events strictly against the neutral schema."""
    if raw.get("type") in _CANONICAL_WIRE_EVENT_TYPES:
        canonical = {**raw}
        if "run_id" not in canonical and "runId" in canonical:
            canonical["run_id"] = canonical["runId"]
        _CanonicalWireEvent.model_validate(canonical)
    return RunEvent.model_validate(raw)


class RuntimeClientError(Exception):
    def __init__(self, message: str, status_code: Optional[int] = None, details: Any = None):
        super().__init__(message)
        self.status_code = status_code
        self.details = details


class RunNotFoundError(RuntimeClientError):
    pass


class RunEventDecodeError(RuntimeClientError):
    pass


class RuntimeClient:
    def __init__(
        self,
        base_url: Optional[str] = None,
        timeout: Any = 600.0,
        project: str = "html-notes",
        username: str = "lazycat",
        client: Optional[httpx.AsyncClient] = None,
        authorization_bearer: Optional[str] = None,
        verify_contract: bool = False,
    ):
        raw = (
            base_url
            or os.getenv("LAZYCAT_RUNTIME_URL")
            or os.getenv("LAZY_AGENT_URL")
            or "http://localhost:5591"
        ).rstrip("/")
        if raw.endswith("/v1/runs"):
            raw = raw.rsplit("/v1/runs", 1)[0]
        self.root_url = raw
        self.base_url = f"{raw}/v1/runs"
        self.timeout = timeout
        self.project = project
        self.username = username
        self._external_client = client
        self._authorization_bearer = authorization_bearer
        self.verify_contract = verify_contract
        self._contract_checked = False
        self._contract_lock = asyncio.Lock()

    @property
    def wire_contract_url(self) -> str:
        return f"{self.root_url}/v1/contracts/wire-schema"

    def _get_headers(self, idempotency_key: Optional[str] = None) -> dict[str, str]:
        headers = {
            "x-project": self.project,
            "x-username": self.username,
            "Content-Type": "application/json",
            "Accept": "application/json",
        }
        if self._authorization_bearer:
            headers["Authorization"] = f"Bearer {self._authorization_bearer}"
        else:
            tok = _runtime_token()
            if tok:
                headers["x-runtime-token"] = tok
        if idempotency_key:
            headers["x-idempotency-key"] = idempotency_key
        return headers

    def _get_http_client(self) -> httpx.AsyncClient:
        return self._external_client or httpx.AsyncClient(timeout=self.timeout, trust_env=False)

    async def check_wire_compatibility(
        self,
        expected_version: str = WIRE_CONTRACT_VERSION,
        expected_digest: Optional[str] = WIRE_CONTRACT_SHA256,
    ) -> dict[str, Any]:
        client = self._get_http_client()
        should_close = self._external_client is None
        try:
            resp = await client.get(self.wire_contract_url, headers=self._get_headers())
            if resp.status_code != 200:
                raise RuntimeClientError(
                    f"Failed to fetch runtime wire contract (HTTP {resp.status_code})",
                    status_code=resp.status_code,
                )
            document = resp.json()
            if document.get("contract_version") != expected_version:
                raise RuntimeClientError("Runtime wire contract version mismatch", details=document)
            if expected_digest is not None and document.get("digest") != expected_digest:
                raise RuntimeClientError("Runtime wire contract digest mismatch", details=document)
            return document
        finally:
            if should_close:
                await client.aclose()

    async def _ensure_contract(self) -> None:
        if not self.verify_contract or self._contract_checked:
            return
        async with self._contract_lock:
            if self._contract_checked:
                return
            await self.check_wire_compatibility(WIRE_CONTRACT_VERSION, WIRE_CONTRACT_SHA256)
            self._contract_checked = True

    @staticmethod
    async def _iter_sse_payloads(resp: httpx.Response) -> AsyncIterator[str]:
        data_lines: list[str] = []
        async for line in resp.aiter_lines():
            if line.startswith(":"):
                continue
            if line:
                if line.startswith("data:"):
                    data_lines.append(line[5:].lstrip(" "))
                continue
            if data_lines:
                yield "\n".join(data_lines)
                data_lines.clear()

    @staticmethod
    def _decode_wire_event(raw: str) -> RunEvent:
        if raw == "[DONE]":
            raise RunEventDecodeError("Stream ended without a terminal run outcome")
        try:
            payload = json.loads(raw)
            if not isinstance(payload, dict):
                raise TypeError("SSE payload is not a JSON object")
            return _validate_wire_event(payload)
        except Exception as exc:
            raise RunEventDecodeError("Invalid runtime SSE event", details=raw) from exc

    @classmethod
    async def _iter_sse_events(cls, resp: httpx.Response) -> AsyncIterator[RunEvent]:
        seen: set[str] = set()
        async for raw in cls._iter_sse_payloads(resp):
            evt = cls._decode_wire_event(raw)
            if evt.id in seen:
                continue
            seen.add(evt.id)
            yield evt
            if evt.type in TERMINAL_EVENT_TYPES:
                return
        raise RunEventDecodeError("Runtime stream ended before a terminal run outcome")

    async def _cancel_incomplete_run(self, run_id: Optional[str], terminal_seen: bool) -> None:
        if not run_id or terminal_seen:
            return
        # Closing an SSE response does not cancel the server-side run.
        # Keep cancellation best-effort so failures or timeouts never hide
        # the original stream exception, while letting CancelledError propagate.
        cancel_task = asyncio.create_task(self.cancel_run(run_id))
        try:
            await asyncio.wait_for(asyncio.shield(cancel_task), timeout=2.0)
        except asyncio.CancelledError:
            cancel_task.cancel()
            raise
        except (Exception, asyncio.TimeoutError) as exc:
            cancel_task.cancel()
            logger.warning(
                "las_client.cancel_incomplete_run_failed run_id=%s error_type=%s error=%s",
                run_id,
                type(exc).__name__,
                exc,
            )

    async def stream_run(self, request: CreateRunRequest) -> AsyncIterator[RunEvent]:
        await self._ensure_contract()
        payload = request.model_dump(by_alias=True, exclude_none=True)
        payload["stream"] = True
        headers = self._get_headers(request.idempotency_key)
        headers["Accept"] = "text/event-stream"
        client = self._get_http_client()
        should_close = self._external_client is None
        run_id: Optional[str] = None
        terminal_seen = False
        try:
            async with client.stream("POST", self.base_url, json=payload, headers=headers) as resp:
                if resp.status_code != 200:
                    body = await resp.aread()
                    raise RuntimeClientError(
                        f"Runtime stream failed (HTTP {resp.status_code}): {body.decode('utf-8', 'replace')[:300]}",
                        status_code=resp.status_code,
                    )
                async for evt in self._iter_sse_events(resp):
                    run_id = evt.run_id or run_id
                    if evt.type in TERMINAL_EVENT_TYPES:
                        terminal_seen = True
                    yield evt
        finally:
            await self._cancel_incomplete_run(run_id, terminal_seen)
            if should_close:
                await client.aclose()

    async def cancel_run(self, run_id: str) -> bool:
        client = self._get_http_client()
        should_close = self._external_client is None
        try:
            resp = await client.post(
                f"{self.base_url}/{quote(run_id, safe='')}/cancel",
                headers=self._get_headers(),
            )
            if resp.status_code in (200, 202):
                if not resp.content.strip():
                    return True
                try:
                    return bool(resp.json().get("cancelled", True))
                except ValueError as exc:
                    raise RuntimeClientError(
                        f"Invalid JSON cancelling run '{run_id}'", status_code=resp.status_code
                    ) from exc
            if resp.status_code == 404:
                raise RunNotFoundError(f"Run '{run_id}' not found", status_code=404)
            raise RuntimeClientError(f"Failed to cancel run '{run_id}'", status_code=resp.status_code)
        finally:
            if should_close:
                await client.aclose()

    async def submit_tool_result(
        self,
        run_id: str,
        call_id: str,
        *,
        result: Any,
        authorization_receipt: dict | None = None,
        is_error: bool = False,
    ) -> dict:
        client = self._get_http_client()
        should_close = self._external_client is None
        try:
            resp = await client.post(
                f"{self.base_url}/{quote(run_id, safe='')}/tools/{quote(call_id, safe='')}/result",
                headers=self._get_headers(),
                json={
                    "result": result,
                    "is_error": is_error,
                    "authorization_receipt": authorization_receipt or {},
                },
            )
            if resp.status_code != 200:
                raise RuntimeClientError("Tool result rejected", status_code=resp.status_code)
            return resp.json()
        finally:
            if should_close:
                await client.aclose()
