"""Unit tests for the internalized `app.lib.las_client` HTTP/SSE client."""

from __future__ import annotations

import json

import httpx
import pytest
import respx

from app.lib.las_client import (
    WIRE_CONTRACT_SHA256,
    WIRE_CONTRACT_VERSION,
    CreateRunRequest,
    RunEventDecodeError,
    RunNotFoundError,
    RuntimeClient,
    RuntimeClientError,
)


def _sse_frame(payload: str | dict) -> str:
    body = payload if isinstance(payload, str) else json.dumps(payload)
    return f"data: {body}\n\n"


@pytest.mark.asyncio
async def test_stream_run_success_dedup_and_wire_contract_once():
    req = CreateRunRequest(profile_id="html_chat", input="hi")
    sse = (
        ": keepalive\n\n"
        + _sse_frame(
            {
                "id": "e1",
                "runId": "r1",
                "type": "message.delta",
                "timestamp": "2026-11-21T00:00:00Z",
                "data": {"delta": "hi"},
            }
        )
        + _sse_frame(
            {
                "id": "e1",
                "runId": "r1",
                "type": "message.delta",
                "timestamp": "2026-11-21T00:00:00Z",
                "data": {"delta": "dup"},
            }
        )
        + "data: " + '{"id": "e2", "runId": "r1",\n'
        + 'data: "type": "run.completed", "timestamp": "2026-11-21T00:00:01Z", "data": {}}\n\n'
    )
    with respx.mock(assert_all_mocked=True) as mock:
        wire = mock.get("http://las.test:5591/v1/contracts/wire-schema").mock(
            return_value=httpx.Response(
                200,
                json={"contract_version": WIRE_CONTRACT_VERSION, "digest": WIRE_CONTRACT_SHA256},
            )
        )
        runs = mock.post("http://las.test:5591/v1/runs").mock(
            return_value=httpx.Response(200, text=sse, headers={"content-type": "text/event-stream"})
        )
        client = RuntimeClient(base_url="http://las.test:5591", verify_contract=True)
        events1 = [e async for e in client.stream_run(req)]
        events2 = [e async for e in client.stream_run(req)]

    assert [e.id for e in events1] == ["e1", "e2"]
    assert [e.id for e in events2] == ["e1", "e2"]
    assert wire.call_count == 1
    assert runs.call_count == 2


@pytest.mark.asyncio
async def test_stream_run_cutoff_eof_raises_and_cancels():
    req = CreateRunRequest(profile_id="html_chat", input="hi")
    sse = _sse_frame(
        {
            "id": "e1",
            "runId": "r_cut",
            "type": "message.delta",
            "timestamp": "2026-11-21T00:00:00Z",
            "data": {"delta": "partial"},
        }
    )
    with respx.mock(assert_all_mocked=True) as mock:
        mock.post("http://las.test:5591/v1/runs").mock(
            return_value=httpx.Response(200, text=sse, headers={"content-type": "text/event-stream"})
        )
        cancel = mock.post("http://las.test:5591/v1/runs/r_cut/cancel").mock(
            return_value=httpx.Response(200, json={"cancelled": True})
        )
        client = RuntimeClient(base_url="http://las.test:5591")
        seen = []
        with pytest.raises(RunEventDecodeError, match="terminal"):
            async for evt in client.stream_run(req):
                seen.append(evt.id)

    assert seen == ["e1"]
    assert cancel.call_count == 1


@pytest.mark.asyncio
async def test_stream_run_done_before_terminal_and_invalid_json_and_http_error():
    req = CreateRunRequest(profile_id="html_chat", input="hi")
    with respx.mock(assert_all_mocked=True) as mock:
        mock.post("http://las.test:5591/v1/runs").mock(
            side_effect=[
                httpx.Response(200, text="data: [DONE]\n\n"),
                httpx.Response(200, text="data: {bad-json\n\n"),
                httpx.Response(503, text="overloaded"),
            ]
        )
        client = RuntimeClient(base_url="http://las.test:5591")
        with pytest.raises(RunEventDecodeError, match="without a terminal"):
            async for _ in client.stream_run(req):
                pass
        with pytest.raises(RunEventDecodeError, match="Invalid runtime SSE event"):
            async for _ in client.stream_run(req):
                pass
        with pytest.raises(RuntimeClientError) as exc_info:
            async for _ in client.stream_run(req):
                pass
        assert exc_info.value.status_code == 503


@pytest.mark.asyncio
async def test_cancel_submit_tool_result_and_wire_mismatch():
    with respx.mock(assert_all_mocked=True) as mock:
        mock.post("http://las.test:5591/v1/runs/r1/cancel").mock(
            side_effect=[
                httpx.Response(200, json={"cancelled": True}),
                httpx.Response(404, text="missing"),
                httpx.Response(500, text="err"),
            ]
        )
        mock.post("http://las.test:5591/v1/runs/r1/tools/c1/result").mock(
            side_effect=[
                httpx.Response(200, json={"ok": True}),
                httpx.Response(400, text="rejected"),
            ]
        )
        mock.get("http://las.test:5591/v1/contracts/wire-schema").mock(
            return_value=httpx.Response(200, json={"contract_version": "wrong", "digest": WIRE_CONTRACT_SHA256})
        )
        client = RuntimeClient(base_url="http://las.test:5591", verify_contract=True)
        assert await client.cancel_run("r1") is True
        with pytest.raises(RunNotFoundError):
            await client.cancel_run("r1")
        with pytest.raises(RuntimeClientError):
            await client.cancel_run("r1")
        assert await client.submit_tool_result("r1", "c1", result={"x": 1}) == {"ok": True}
        with pytest.raises(RuntimeClientError):
            await client.submit_tool_result("r1", "c1", result={"x": 1})
        with pytest.raises(RuntimeClientError, match="mismatch"):
            await client.check_wire_compatibility()


@pytest.mark.asyncio
async def test_strict_canonical_validation_naive_timestamp_early_close_and_failed_cancel_log(caplog):
    req = CreateRunRequest(profile_id="html_chat", input="hi")
    naive_ts = _sse_frame(
        {"id": "e1", "runId": "r1", "type": "run.completed", "timestamp": "2026-11-21T00:00:00", "data": {}}
    )
    extra_canonical = _sse_frame(
        {
            "id": "e2",
            "runId": "r2",
            "type": "run.completed",
            "timestamp": "2026-11-21T00:00:00Z",
            "data": {},
            "unexpectedField": True,
        }
    )
    two_events = _sse_frame(
        {"id": "e3", "runId": "r_break", "type": "message.delta", "timestamp": "2026-11-21T00:00:00Z", "data": {}}
    ) + _sse_frame(
        {"id": "e4", "runId": "r_break", "type": "run.completed", "timestamp": "2026-11-21T00:00:01Z", "data": {}}
    )
    timed_out = _sse_frame(
        {
            "id": "e5",
            "runId": "r_timeout",
            "type": "run.timed_out",
            "timestamp": "2026-11-21T00:00:02Z",
            "data": {"error": {"message": "Timed out"}},
        }
    )
    with respx.mock(assert_all_mocked=True) as mock, caplog.at_level("WARNING", logger="html-notes.lib.las_client"):
        mock.post("http://las.test:5591/v1/runs").mock(
            side_effect=[
                httpx.Response(200, text=naive_ts, headers={"content-type": "text/event-stream"}),
                httpx.Response(200, text=extra_canonical, headers={"content-type": "text/event-stream"}),
                httpx.Response(200, text=two_events, headers={"content-type": "text/event-stream"}),
                httpx.Response(200, text=timed_out, headers={"content-type": "text/event-stream"}),
            ]
        )
        cancel_break = mock.post("http://las.test:5591/v1/runs/r_break/cancel").mock(
            return_value=httpx.Response(500, text="err")
        )
        cancel_empty = mock.post("http://las.test:5591/v1/runs/r_empty/cancel").mock(
            return_value=httpx.Response(202, text="")
        )
        client = RuntimeClient(base_url="http://las.test:5591")

        for _ in range(2):
            with pytest.raises(RunEventDecodeError, match="Invalid runtime SSE event"):
                async for _ in client.stream_run(req):
                    pass

        gen = client.stream_run(req)
        evt = await anext(gen)
        assert evt.id == "e3"
        await gen.aclose()
        assert cancel_break.call_count == 1

        timed_out_events = [item async for item in client.stream_run(req)]
        assert [item.type for item in timed_out_events] == ["run.timed_out"]
        assert await client.cancel_run("r_empty") is True
        assert cancel_empty.call_count == 1

    assert any("r_break" in rec.message and "RuntimeClientError" in rec.message for rec in caplog.records)


def test_audit_functional_html_fails_closed_on_parser_exception(monkeypatch):
    from app.lib import html_auditor

    def _boom(*_a, **_kw):
        raise RuntimeError("boom")

    monkeypatch.setattr(html_auditor, "BeautifulSoup", _boom)
    res = html_auditor.audit_functional_html("<button onclick='ok()'>x</button>")
    assert res["is_valid"] is False
    assert any("Failed to audit HTML: boom" in err for err in res["errors"])
