"""JARVIS latency + quality sweet test for html-notes.

Drives the real ``/session/message`` SSE endpoint sequentially with fresh
``bench-<uuid>`` sessions and reports, per prompt: quality PASS/FAIL, latency
markers (first event/tool_call/component/chunk/done/total), a phase breakdown
(planning, tool exec, hydration/render, compose, stream), captured tool calls
(name + args), widgets (type/id/title), final chat text and component text.

``score_quality``, ``parse_sse_stream``, ``summarize_timings`` and
``parse_component_html`` are pure module-level functions (re-exported from
``bench.jarvis.core``) testable without network.

Usage:
    python bench/jarvis/run.py [--base-url http://10.0.0.16:8035] \
        [--prompts "give me a pizza recipe" ...] [--json-out path] \
        [--repeat 1] [--timeout 180]

Exit code is 0 when every run passes quality with HTTP 200, else 1.
"""
from __future__ import annotations

import argparse
import json
import platform
import re
import statistics
import sys
import time
import uuid
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Tuple

import httpx

try:  # imported as package (tests / python -m)
    from .core import (
        STANDARD_PROMPTS,
        classify_prompt,
        parse_component_html,
        parse_sse_stream,
        score_quality,
        summarize_timings,
    )
    from .suites import BenchCase, BenchTurn, FULL_SUITE, SWEET_SUITE, get_suite
except ImportError:  # direct script execution: python bench/jarvis/run.py
    from core import (  # type: ignore[import-not-found] — direct script execution
        STANDARD_PROMPTS,
        classify_prompt,
        parse_component_html,
        parse_sse_stream,
        score_quality,
        summarize_timings,
    )
    from suites import (  # type: ignore[import-not-found] — direct script execution
        BenchCase,
        BenchTurn,
        FULL_SUITE,
        SWEET_SUITE,
        get_suite,
    )

DEFAULT_BASE_URL = "http://10.0.0.16:8035"
DEFAULT_TIMEOUT = 180.0
DEFAULT_CANVAS = '<div id="dashboard-grid"></div>'


def _event_brief(ev: Dict[str, Any], t0: float) -> Dict[str, Any]:
    brief: Dict[str, Any] = {
        "type": ev.get("type"),
        "t_ms": round((ev["t"] - t0) * 1000.0, 1),
    }
    for key in ("phase", "tool", "code", "widget_id"):
        if ev.get(key):
            brief[key] = ev[key]
    if isinstance(ev.get("content"), str):
        brief["content_chars"] = len(ev["content"])
    elif isinstance(ev.get("html"), str):
        brief["content_chars"] = len(ev["html"])
    return brief


def _collect_stream_events(events: List[Dict[str, Any]]) -> Dict[str, Any]:
    """Extract tool calls, routing telemetry, rendered HTML, canvas version, chat chunks, errors and done state."""
    tool_calls: List[Dict[str, Any]] = []
    routing: Dict[str, Any] = {
        "path": "", "skill": "", "llm_model": "", "llm_endpoint": "",
        "llm_hedged": None, "llm_failover_reason": None,
    }
    component_html = ""
    canvas_version: Optional[int] = None
    chat_parts: List[str] = []
    sse_errors: List[str] = []
    has_done = False
    for ev in events:
        etype = ev.get("type")
        if etype == "debug":
            if ev.get("path"):
                routing["path"] = str(ev["path"])
            if ev.get("skill"):
                routing["skill"] = str(ev["skill"])
            llm_info = ev.get("llm")
            if isinstance(llm_info, dict):
                routing["llm_model"] = str(llm_info.get("model") or routing["llm_model"])
                routing["llm_endpoint"] = str(llm_info.get("endpoint") or routing["llm_endpoint"])
                routing["llm_hedged"] = llm_info.get("hedged")
                routing["llm_failover_reason"] = llm_info.get("failover_reason")
        elif etype == "done":
            has_done = True
        elif etype == "error":
            code = str(ev.get("code") or "ERROR")
            message = str(ev.get("message") or "").strip()
            sse_errors.append(f"{code}: {message}" if message else code)
        elif etype == "tool_call":
            args = ev.get("args")
            tool_calls.append({"tool": str(ev.get("tool") or ev.get("name") or ""),
                               "args": args if isinstance(args, dict) else {}})
        elif etype in ("component", "canvas_diff"):
            html = ev.get("content") or ev.get("html") or ""
            if isinstance(html, str) and html:
                component_html = html
            ver = ev.get("version")
            if isinstance(ver, int) and not isinstance(ver, bool):
                canvas_version = ver
        elif etype == "chunk" and isinstance(ev.get("content"), str):
            chat_parts.append(ev["content"])
    return {
        "tool_calls": tool_calls,
        "routing": routing,
        "component_html": component_html,
        "canvas_version": canvas_version,
        "chat_text": "".join(chat_parts),
        "sse_errors": sse_errors,
        "has_done": has_done,
    }


def _stream_sse_lines(
    url: str,
    payload: Dict[str, Any],
    timeout: float,
    client: Optional[httpx.Client],
) -> Tuple[List[Any], Optional[int], Optional[str], float, float]:
    timed_lines: List[Any] = []
    status_code: Optional[int] = None
    error: Optional[str] = None
    t0 = time.monotonic()
    owned = client is None
    if owned:
        client = httpx.Client(timeout=httpx.Timeout(timeout))
    try:
        with client.stream(
            "POST", url, json=payload, headers={"Accept": "text/event-stream"}, timeout=timeout
        ) as resp:
            status_code = resp.status_code
            try:
                for line in resp.iter_lines():
                    timed_lines.append((time.monotonic(), line))
            except Exception as exc:
                error = f"stream failed: {exc}"
    except Exception as exc:
        error = f"request failed: {exc}"
    finally:
        t_end = time.monotonic()
        if owned and client is not None:
            client.close()
    return timed_lines, status_code, error, t0, t_end


def run_prompt(
    base_url: str,
    prompt: str,
    *,
    timeout: float = DEFAULT_TIMEOUT,
    client: Optional[httpx.Client] = None,
    session_id: Optional[str] = None,
    current_canvas: str = DEFAULT_CANVAS,
    canvas_version: int = 0,
    focus_widget_id: Optional[str] = None,
    expected_kind: Optional[str] = None,
    expected_entities: Optional[Iterable[str]] = None,
    expected_range: str = "",
    forbidden_widgets: Optional[Iterable[str]] = None,
    forbid_bare_widgets: Optional[Iterable[str]] = None,
    prev_component_html: str = "",
    must_change_from_prev: bool = False,
    expect_doubled_yield: bool = False,
    expect_in_place_update: bool = False,
    max_tool_calls: Optional[int] = None,
    max_price_usd: Optional[float] = None,
    forbid_refusal: bool = False,
    required_any_terms: Optional[Iterable[str]] = None,
    forbidden_terms: Optional[Iterable[str]] = None,
) -> Dict[str, Any]:
    """Run one prompt against the live SSE endpoint (fresh or shared session)."""
    sid = session_id or f"bench-{uuid.uuid4().hex[:8]}"
    url = base_url.rstrip("/") + "/session/message"
    payload: Dict[str, Any] = {
        "session_id": sid,
        "message": prompt,
        "current_canvas": current_canvas,
        "canvas_version": canvas_version,
    }
    if focus_widget_id:
        payload["focus_widget_id"] = focus_widget_id
    timed_lines, status_code, error, t0, t_end = _stream_sse_lines(url, payload, timeout, client)

    events = parse_sse_stream(timed_lines)
    if status_code is not None and status_code != 200 and not error:
        body = " ".join(line for _, line in timed_lines)[:300]
        error = f"HTTP {status_code}: {body}"

    collected = _collect_stream_events(events)
    tool_calls = collected["tool_calls"]
    component_html = collected["component_html"]
    chat_text = collected["chat_text"]
    if collected["sse_errors"] and not error:
        error = "; ".join(collected["sse_errors"])
    if not collected["has_done"] and not error:
        error = "stream ended without done event"
    parsed = parse_component_html(component_html)
    quality = score_quality(
        prompt,
        component_html,
        chat_text,
        expected_kind=expected_kind,
        expected_entities=expected_entities,
        expected_range=expected_range,
        forbidden_widgets=forbidden_widgets,
        forbid_bare_widgets=forbid_bare_widgets,
        prev_component_html=prev_component_html,
        must_change_from_prev=must_change_from_prev,
        expect_doubled_yield=expect_doubled_yield,
        expect_in_place_update=expect_in_place_update,
        tool_call_count=len(tool_calls),
        max_tool_calls=max_tool_calls,
        max_price_usd=max_price_usd,
        forbid_refusal=forbid_refusal,
        required_any_terms=required_any_terms,
        forbidden_terms=forbidden_terms,
    )
    if error:
        quality["passed"] = False
    timings = summarize_timings(events, t0, t_end=t_end)
    return {
        "prompt": prompt,
        "kind": quality["kind"],
        "session_id": sid,
        "http_status": status_code,
        "error": error,
        "routing": collected["routing"],
        "quality": quality,
        "tool_calls": tool_calls,
        "tool_names": [tc["tool"] for tc in tool_calls],
        "widgets": parsed["widgets"],
        "widget_texts": parsed.get("widget_texts") or [],
        "widget_types": [w["type"] for w in parsed["widgets"]],
        "final_chat_text": chat_text,
        "component_text": parsed["text"],
        "component_text_chars": len(parsed["text"]),
        "component_html_chars": len(component_html),
        "component_html": component_html,
        "canvas_version": collected["canvas_version"],
        "timings": timings,
        "event_count": len(events),
        "event_timeline": [_event_brief(ev, t0) for ev in events],
    }


_FOCUS_STOPWORDS = frozenset({
    "the", "and", "for", "with", "that", "this", "from", "under", "over",
    "show", "give", "find", "make", "best", "top", "good", "please", "what",
})


def _pick_focus_widget_id(
    widgets: List[Dict[str, Any]],
    prompt: str,
    prev_ids: set,
    expected_entities: Tuple[str, ...] = (),
    widget_texts: Iterable[str] = (),
) -> Optional[str]:
    texts = list(widget_texts or ())
    indexed = [
        (i, w, str(w.get("text") or (texts[i] if i < len(texts) else "")))
        for i, w in enumerate(widgets or [])
        if str(w.get("id") or "").strip()
    ]
    if not indexed:
        return None
    fresh = [item for item in indexed if str(item[1].get("id") or "") not in prev_ids]
    pool = fresh or indexed
    tokens = {
        t for t in re.findall(r"[a-z0-9]{3,}", f"{prompt} {' '.join(expected_entities)}".lower())
        if t not in _FOCUS_STOPWORDS
    }
    best_id = str(pool[-1][1]["id"])
    best_score = (-1, -1)
    for idx, (_orig_i, w, w_text) in enumerate(pool):
        hay = f"{w.get('id', '')} {w.get('title', '')} {w.get('type', '')} {w_text}".lower()
        hits = sum(1 for tok in tokens if tok in hay)
        key = (hits, idx)
        if key > best_score:
            best_score = key
            best_id = str(w["id"])
    return best_id


def run_case(
    base_url: str,
    case: BenchCase,
    *,
    timeout: float = DEFAULT_TIMEOUT,
    client: Optional[httpx.Client] = None,
) -> List[Dict[str, Any]]:
    """Run all turns of a benchmark case on a single session."""
    sid = f"bench-{uuid.uuid4().hex[:8]}"
    canvas = DEFAULT_CANVAS
    canvas_version = 0
    prev_html = ""
    focus_widget_id: Optional[str] = None
    prev_widget_ids: set = set()
    results: List[Dict[str, Any]] = []
    for turn_idx, turn in enumerate(case.turns):
        send_focus = focus_widget_id if turn.expect_in_place_update else None
        res = run_prompt(
            base_url,
            turn.prompt,
            timeout=timeout,
            client=client,
            session_id=sid,
            current_canvas=canvas,
            canvas_version=canvas_version,
            focus_widget_id=send_focus,
            expected_kind=turn.expected_kind,
            expected_entities=turn.expected_entities,
            expected_range=turn.expected_range,
            forbidden_widgets=turn.forbidden_widgets,
            forbid_bare_widgets=turn.forbid_bare_widgets,
            prev_component_html=prev_html,
            must_change_from_prev=turn.must_change_from_prev,
            expect_doubled_yield=turn.expect_doubled_yield,
            expect_in_place_update=turn.expect_in_place_update,
            max_tool_calls=turn.max_tool_calls,
            max_price_usd=turn.max_price_usd,
            forbid_refusal=turn.forbid_refusal,
            required_any_terms=turn.required_any_terms,
            forbidden_terms=turn.forbidden_terms,
        )
        res["case_id"] = case.id
        res["turn_index"] = turn_idx
        if res.get("component_html"):
            prev_html = res["component_html"]
            canvas = res["component_html"]
        if isinstance(res.get("canvas_version"), int):
            canvas_version = res["canvas_version"]
        picked = _pick_focus_widget_id(
            res.get("widgets") or [],
            turn.prompt,
            prev_widget_ids,
            turn.expected_entities,
            widget_texts=res.get("widget_texts") or [],
        )
        if picked:
            focus_widget_id = picked
        prev_widget_ids = {str(w.get("id") or "") for w in (res.get("widgets") or []) if w.get("id")}
        results.append(res)
    return results


TIMING_KEYS = (
    "total_ms", "first_chunk_ms", "planning_ms", "tool_exec_ms",
    "hydration_render_ms", "compose_ms", "stream_ms",
)


def _numeric_metric_medians(items: List[Dict[str, Any]]) -> Dict[str, float]:
    samples: Dict[str, List[float]] = {}
    for run in items:
        metrics = run["quality"].get("metrics") or {}
        for key, value in metrics.items():
            if isinstance(value, (int, float)) and not isinstance(value, bool):
                samples.setdefault(key, []).append(float(value))
        recipe = metrics.get("recipe")
        if isinstance(recipe, dict):
            for key, value in recipe.items():
                if isinstance(value, (int, float)) and not isinstance(value, bool):
                    samples.setdefault(f"recipe_{key}", []).append(float(value))
    return {key: round(statistics.median(vals), 1) for key, vals in samples.items() if vals}


def summarize_runs(runs: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Aggregate per-prompt pass rate, quality checks/metrics and median timings."""
    grouped: Dict[str, List[Dict[str, Any]]] = {}
    for run in runs:
        grouped.setdefault(run["prompt"], []).append(run)
    summary: List[Dict[str, Any]] = []
    for prompt, items in grouped.items():
        medians: Dict[str, Optional[float]] = {}
        for key in TIMING_KEYS:
            vals = [r["timings"][key] for r in items if r["timings"].get(key) is not None]
            medians[key] = round(statistics.median(vals), 1) if vals else None
        check_passes: Dict[str, int] = {}
        for run in items:
            for check in run["quality"]["checks"]:
                if check["passed"]:
                    check_passes[check["name"]] = check_passes.get(check["name"], 0) + 1
        summary.append({
            "prompt": prompt,
            "kind": items[0].get("kind") or classify_prompt(prompt),
            "runs": len(items),
            "quality_passed": sum(1 for r in items if r["quality"]["passed"]),
            "errors": sum(1 for r in items if r.get("error")),
            "check_passes": check_passes,
            "quality_metrics": _numeric_metric_medians(items),
            "medians": medians,
        })
    return summary


def _fmt_ms(value: Optional[float]) -> str:
    return "-" if value is None else f"{value:.0f}"


def _widgets_label(run: Dict[str, Any]) -> str:
    types = run.get("widget_types") or []
    return ",".join(dict.fromkeys(types)) if types else "-"


def _print_runs_table(runs: List[Dict[str, Any]]) -> None:
    header = (
        f"{'#':>2}  {'prompt':<30} {'kind':<6} {'qual':<4} {'total':>7} {'ttfc':>6} "
        f"{'plan':>6} {'tool':>6} {'hydr':>5} {'comp':>6} {'tools':>5}  widgets"
    )
    print(header)
    print("-" * len(header))
    for i, run in enumerate(runs, 1):
        t = run["timings"]
        qual = "PASS" if run["quality"]["passed"] else "FAIL"
        if run.get("error"):
            qual = "ERR"
        print(
            f"{i:>2}  {run['prompt'][:30]:<30} {run['kind']:<6} {qual:<4} "
            f"{_fmt_ms(t['total_ms']):>7} {_fmt_ms(t['first_chunk_ms']):>6} "
            f"{_fmt_ms(t['planning_ms']):>6} {_fmt_ms(t['tool_exec_ms']):>6} "
            f"{_fmt_ms(t['hydration_render_ms']):>5} {_fmt_ms(t['compose_ms']):>6} "
            f"{len(run.get('tool_calls') or []):>5}  {_widgets_label(run)}"
        )
        checks = " | ".join(
            f"{c['name']}={'PASS' if c['passed'] else 'FAIL'}({c['detail']})"
            for c in run["quality"]["checks"]
        )
        print(f"    quality {qual}: {checks or 'no checks'}")
        if run.get("error"):
            print(f"    error: {run['error']}")
        if run.get("tool_names"):
            print(f"    tools: {', '.join(run['tool_names'])}")


def _print_summary_table(summary: List[Dict[str, Any]]) -> None:
    header = (
        f"{'prompt':<30} {'kind':<6} {'pass':>6} {'err':>4} {'total':>7} "
        f"{'ttfc':>6} {'plan':>6} {'tool':>6} {'hydr':>5} {'comp':>6}  (median ms)"
    )
    print(header)
    print("-" * len(header))
    for row in summary:
        m = row["medians"]
        print(
            f"{row['prompt'][:30]:<30} {row['kind']:<6} "
            f"{row['quality_passed']}/{row['runs']:<4} {row['errors']:>4} "
            f"{_fmt_ms(m['total_ms']):>7} {_fmt_ms(m['first_chunk_ms']):>6} "
            f"{_fmt_ms(m['planning_ms']):>6} {_fmt_ms(m['tool_exec_ms']):>6} "
            f"{_fmt_ms(m['hydration_render_ms']):>5} {_fmt_ms(m['compose_ms']):>6}"
        )


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="JARVIS latency + quality sweet test")
    parser.add_argument("--base-url", default=DEFAULT_BASE_URL)
    parser.add_argument("--suite", choices=("sweet", "full", "accuracy"), default="sweet",
                        help="benchmark suite to run (default: sweet)")
    parser.add_argument("--prompts", nargs="+", default=None,
                        help="explicit prompts to run (overrides --suite)")
    parser.add_argument("--json-out", default=None, help="write full results JSON here")
    parser.add_argument("--repeat", type=int, default=1, help="repeat the prompt set N times")
    parser.add_argument("--timeout", type=float, default=DEFAULT_TIMEOUT)
    args = parser.parse_args(argv)
    if args.repeat < 1:
        parser.error("--repeat must be >= 1")
    if args.prompts:
        cases: List[BenchCase] = [
            BenchCase(id=f"custom_{i}", turns=(BenchTurn(p, expected_kind=""),))
            for i, p in enumerate(args.prompts, 1)
        ]
    else:
        cases = list(get_suite(args.suite))
    prompts = [turn.prompt for case in cases for turn in case.turns]

    runs: List[Dict[str, Any]] = []
    with httpx.Client(timeout=httpx.Timeout(args.timeout)) as client:
        total = args.repeat * len(prompts)
        for rep in range(1, args.repeat + 1):
            for case in cases:
                for turn_res in run_case(args.base_url, case, timeout=args.timeout, client=client):
                    idx = len(runs) + 1
                    print(f"[{idx}/{total}] {turn_res['prompt']}", file=sys.stderr, flush=True)
                    turn_res["repeat_index"] = rep
                    runs.append(turn_res)
                    qual = "PASS" if turn_res["quality"]["passed"] else "FAIL"
                    t = turn_res["timings"]
                    print(
                        f"  -> {qual} total={_fmt_ms(t['total_ms'])}ms "
                        f"ttfc={_fmt_ms(t['first_chunk_ms'])}ms widgets={_widgets_label(turn_res)}",
                        file=sys.stderr, flush=True,
                    )

    print()
    _print_runs_table(runs)
    summary = summarize_runs(runs)
    if args.repeat > 1:
        print("\nAggregate medians per prompt:")
        _print_summary_table(summary)

    failed = [
        r for r in runs
        if r.get("error") or r.get("http_status") != 200 or not r["quality"]["passed"]
    ]
    print(f"\n{len(runs) - len(failed)}/{len(runs)} runs passed quality")
    payload = {
        "benchmark": "jarvis-sweet-test",
        "suite": "custom" if args.prompts else args.suite,
        "schema_version": 2,
        "base_url": args.base_url,
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "environment": {"python": platform.python_version(), "platform": sys.platform},
        "repeat": args.repeat,
        "prompts": prompts,
        "timing_keys": list(TIMING_KEYS),
        "runs": runs,
        "summary": summary,
        "failed_runs": len(failed),
        "failed_prompts": [r["prompt"] for r in failed],
    }
    if args.json_out:
        out_path = Path(args.json_out)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(json.dumps(payload, indent=1), encoding="utf-8")
        print(f"wrote {out_path}")
    return 0 if not failed else 1


if __name__ == "__main__":
    raise SystemExit(main())
