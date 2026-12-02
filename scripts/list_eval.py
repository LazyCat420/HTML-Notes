#!/usr/bin/env python3
"""Checklist CONTENT accuracy eval: are the items real and from the requested year/genre?

Unlike scripts/routing_eval.py (which lane fired), this measures whether the
checklist CONTENT satisfies the ask. Rows live in tests/list_content_eval.jsonl,
each labelled with the expected widget, the factual constraint (year / genre /
kind, null for free-form lists) and a minimum item count.

Modes
  offline — no network, no model. Asserts the deterministic layer agrees with
            every label: checklist rows must name a list (LIST_INTENT_RE or
            list_overrides_video), extract_list_constraints reproduces
            year/genre/kind and .factual matches, and video rows hit
            VIDEO_ASK_RE without being overridden by the list lane.
  live    — drives the real POST /session/message in-process (TestClient), reads
            SSE to `done` (the checklist commit happens late, so we never break
            early), then re-verifies every produced item against Wikidata
            (app.list_grounding.verify_items) and scores constraint satisfaction
            (kept/total >= 0.8) plus the minimum item count.

    ../../.venv/bin/python scripts/list_eval.py --mode offline
    ../../.venv/bin/python scripts/list_eval.py --mode live --out /tmp/list.json

Exit code is always 0: this is a measuring tool; the gate lives in
tests/test_list_content_eval_set.py.
"""
import argparse
import asyncio
import json
import os
import pathlib
import statistics
import sys
import tempfile
import time
import uuid

ROOT = pathlib.Path(os.environ.get("HN_ROOT") or pathlib.Path(__file__).resolve().parent.parent)
EVAL_FILE = pathlib.Path(__file__).resolve().parent.parent / "tests" / "list_content_eval.jsonl"
sys.path.insert(0, str(ROOT))


def _prepare_env():
    """Process setup the app needs (cwd + temp DB). Importing this module for
    `load_rows`/`score_offline` must not chdir, so tests never inherit it."""
    os.chdir(ROOT)
    os.environ.setdefault("DATABASE_URL",
                          str(pathlib.Path(tempfile.gettempdir()) / "list_eval.db"))

VIDEO_PREFIXES = {"video", "youtube", "live"}


def load_rows(path=None):
    """Rows from the eval file: one JSON object per line, or a single JSON
    object carrying a "rows" list (the current file shape)."""
    p = pathlib.Path(path) if path else EVAL_FILE
    text = p.read_text().strip()
    try:
        doc = json.loads(text)
    except json.JSONDecodeError:
        doc = None
    if isinstance(doc, dict) and isinstance(doc.get("rows"), list):
        return doc["rows"]
    rows = []
    for line in text.splitlines():
        line = line.strip()
        if line:
            rows.append(json.loads(line))
    return rows


def score_offline(row):
    """Deterministic-layer agreement for one row -> (ok, parts).

    Checklist rows must name a list (LIST_INTENT_RE) or be accepted by the
    list-vs-video arbitration (list_overrides_video); a factual constraint alone
    is NOT a list signal — "top 10 horror movies of 2025" stays a video ask.
    """
    prev = os.getcwd()
    _prepare_env()
    try:
        return _score_offline(row)
    finally:
        os.chdir(prev)


def _score_offline(row):
    # app.main must be imported before app.routes.fast_path (which reads it at
    # call time); see the import-order comment in scripts/routing_eval.py.
    import app.main as main
    from app.routes.fast_path import list_overrides_video
    from app.list_grounding import extract_list_constraints

    text = row["m"]
    clean = text.lower()  # message.py routes on the lowercased text
    expect = row["expect"]
    parts = {}
    if expect["widget"] == "checklist":
        constraints = extract_list_constraints(text)
        overrides = list_overrides_video(clean)
        video_wins = bool(main.VIDEO_ASK_RE.search(clean)) and not overrides
        parts["lane"] = bool(
            (main.LIST_INTENT_RE.search(clean) or overrides) and not video_wins
        )
        if expect.get("year") is not None:
            parts["year"] = constraints.year == expect["year"]
            parts["genre"] = constraints.genre == (expect.get("genre") or None)
            parts["kind"] = constraints.kind == (expect.get("kind") or None)
            parts["factual"] = constraints.factual
        else:
            parts["factual"] = not constraints.factual
    elif expect["widget"] == "video":
        parts["video"] = bool(main.VIDEO_ASK_RE.search(clean))
        parts["not_overridden"] = not list_overrides_video(clean)
    else:
        # No widget-specific deterministic lane: the ask must not be claimed by
        # the list or video lane.
        parts["lane"] = not (
            main.LIST_INTENT_RE.search(clean)
            or list_overrides_video(clean)
            or main.VIDEO_ASK_RE.search(clean)
        )
    return all(parts.values()), parts


def lane_of(debug):
    """Reported widget from the first debug frame: fast-path type/id_prefix or
    the router's first widget. checklist -> 'checklist', video prefixes -> 'video'."""
    if not debug:
        return "agent"
    path = debug.get("path")
    if path == "fast-path":
        widget_type = debug.get("widget_type")
        prefix = debug.get("id_prefix")
        if widget_type == "checklist" or prefix == "checklist":
            return "checklist"
        if prefix in VIDEO_PREFIXES:
            return "video"
        return widget_type or prefix or "fast-path"
    if path == "router":
        return (debug.get("widgets") or [None])[0] or "router"
    return path or "agent"


async def score_live(row, lane, got, secs):
    """Score one live row: widget match, item count and Wikidata satisfaction."""
    from app.list_grounding import (GroundingUnavailable, ListConstraints,
                                    verify_items)

    expect = row["expect"]
    items = [it["text"] for it in (got[2] if got else [])]
    parts = {"widget": lane == expect["widget"]}
    satisfaction = None
    error = None
    if expect["widget"] == "checklist":
        if got is None:
            parts["items"] = False
        else:
            parts["items"] = len(items) >= expect["min_items"]
            if expect.get("year") is not None:
                try:
                    kept, _dropped = await verify_items(items, ListConstraints(
                        year=expect["year"], genre=expect.get("genre"),
                        kind=expect.get("kind")))
                    satisfaction = len(kept) / max(1, len(items))
                    parts["satisfaction"] = satisfaction >= 0.8
                except GroundingUnavailable:
                    error = "wikidata unavailable"
                    parts["satisfaction"] = False
    ok = all(parts.values())
    return {"m": row["m"], "ok": ok, "parts": parts, "secs": round(secs, 2),
            "lane": lane, "title": (got[1] if got else None),
            "item_count": len(items), "satisfaction": satisfaction,
            "items": items, "error": error, "expect": expect}


def run_live(rows):
    _prepare_env()
    import app.main as main_module
    from fastapi.testclient import TestClient
    from app.main import app

    client = TestClient(app)
    canvas = '<div id="dashboard-grid" class="dashboard-grid"></div>'
    results = []
    for row in rows:
        sid = f"eval-{uuid.uuid4().hex[:8]}"
        t0 = time.perf_counter()
        debug = None
        done_at = None
        parse_error = None
        parse_errors = 0
        with client.stream("POST", "/session/message", json={
                "session_id": sid, "message": row["m"],
                "current_canvas": canvas}) as r:
            for line in r.iter_lines():
                if not line.startswith("data: "):
                    continue
                try:
                    ev = json.loads(line[6:])
                except json.JSONDecodeError:
                    parse_errors += 1
                    continue
                except Exception as exc:  # never silently drop a real failure
                    parse_error = f"parse: {exc}"
                    continue
                if ev.get("type") == "debug" and debug is None:
                    debug = ev
                if ev.get("type") == "done":
                    done_at = time.perf_counter()
                    break
        secs = (done_at or time.perf_counter()) - t0
        lane = lane_of(debug)
        got = main_module._extract_existing_checklist(sid)
        scored = asyncio.run(score_live(row, lane, got, secs))
        scored["parse_errors"] = parse_errors
        if parse_error:
            scored["error"] = (f"{scored['error']}; {parse_error}"
                               if scored["error"] else parse_error)
        results.append(scored)
    return results


def summarize(results):
    n = len(results)
    ok = sum(r["ok"] for r in results)
    secs = sorted(r["secs"] for r in results)
    p50 = statistics.median(secs) if secs else 0
    p95 = secs[min(n - 1, int(round(0.95 * (n - 1))))] if secs else 0
    by_widget = {}
    for r in results:
        w = r["expect"]["widget"]
        a, b = by_widget.get(w, (0, 0))
        by_widget[w] = (a + r["ok"], b + 1)
    sats = [r["satisfaction"] for r in results if r["satisfaction"] is not None]
    return {"ok": ok, "n": n, "p50": round(p50, 2), "p95": round(p95, 2),
            "by_widget": {w: f"{a}/{b}" for w, (a, b) in sorted(by_widget.items())},
            "mean_satisfaction": round(statistics.mean(sats), 3) if sats else None}


def print_offline(results, summary):
    for r in results:
        bad = ",".join(k for k, v in r["parts"].items() if not v)
        print(f"{'PASS' if r['ok'] else 'FAIL'}  {r['m'][:64]:<64}"
              + (f"  [{bad}]" if bad else ""))
    print(f"\n== offline: {summary['ok']}/{summary['n']}")


def print_live(results, summary):
    for r in results:
        bad = ",".join(k for k, v in r["parts"].items() if not v)
        sat = "n/a" if r["satisfaction"] is None else f"{r['satisfaction']:.2f}"
        print(f"{'PASS' if r['ok'] else 'FAIL'} {r['secs']:>6.2f}s  {r['m'][:56]:<56}"
              f" lane={r['lane']} title={str(r['title'])[:32]!r} items={r['item_count']}"
              f" sat={sat}" + (f"  [{bad}]" if bad else "")
              + (f"  error={r['error']}" if r["error"] else ""))
        for item in r["items"][:8]:
            print(f"        - {item[:40]}")
    print(f"\n== live: {summary['ok']}/{summary['n']}  latency p50={summary['p50']:.2f}s"
          f" p95={summary['p95']:.2f}s  mean satisfaction={summary['mean_satisfaction']}")
    for w, score in summary["by_widget"].items():
        print(f"   {w:<12} {score}")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--mode", choices=["offline", "live"], required=True)
    ap.add_argument("--only", default="", help="substring filter on the message")
    ap.add_argument("--out", default="")
    args = ap.parse_args()
    rows = [r for r in load_rows() if args.only.lower() in r["m"].lower()]
    if args.mode == "offline":
        results = []
        for row in rows:
            ok, parts = score_offline(row)
            results.append({"m": row["m"], "ok": ok, "parts": parts, "expect": row["expect"]})
        summary = summarize([dict(r, secs=0.0, satisfaction=None) for r in results])
        print_offline(results, summary)
    else:
        results = run_live(rows)
        summary = summarize(results)
        print_live(results, summary)
    if args.out:
        pathlib.Path(args.out).write_text(json.dumps({"summary": summary, "rows": results}, indent=1))


if __name__ == "__main__":
    main()
