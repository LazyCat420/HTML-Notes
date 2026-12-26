#!/usr/bin/env python3
"""Routing A/B eval: what does html-notes decide for real asks?

Rows: tests/routing_eval.json (real asks mined from the deployed chat history,
labelled with the expected widget type, music kind and subject).

Modes
  router  — call the real route_with_llm(message, "") for every row (live local
            vLLM, no canvas context). Measures the LLM's own understanding and
            its latency.
  system  — drive the real POST /session/message in-process (TestClient) and
            read the FIRST debug frame (which lane fired) plus, for music, the
            data-hn-config the server stamped on the widget. Measures what the
            user actually gets. Stops reading as soon as it has both, so slow
            builders (news research, YouTube search) don't run to completion.

    ../../.venv/bin/python scripts/routing_eval.py --mode router --out /tmp/r.json
    ../../.venv/bin/python scripts/routing_eval.py --mode system --out /tmp/s.json

Prints per-row PASS/FAIL and a summary (accuracy overall and per expected
type, p50/p95 latency). Exit code is always 0: this is a measuring tool; the
gate lives in tests/test_routing_eval_set.py.
"""
import argparse
import asyncio
import html as _html
import json
import os
import pathlib
import re
import statistics
import sys
import tempfile
import time
import uuid

ROOT = pathlib.Path(os.environ.get("HN_ROOT") or pathlib.Path(__file__).resolve().parent.parent)
EVAL_FILE = pathlib.Path(__file__).resolve().parent.parent / "tests" / "routing_eval.json"
sys.path.insert(0, str(ROOT))
os.chdir(ROOT)
os.environ.setdefault("DATABASE_URL", str(pathlib.Path(tempfile.gettempdir()) / "routing_eval.db"))

EVAL = json.loads(EVAL_FILE.read_text())["rows"]

# Lane id_prefix (fast-path debug frame) → router widget type.
PREFIX_TO_TYPE = {
    "music": "music", "video": "video", "youtube": "video", "live": "video",
    "news": "news", "stock-news": "stock_news", "stock-report": "stock_news",
}
_JARVIS_SKILL_TO_TYPE = {
    "news": "news", "stock_news": "stock_news",
    "music": "music", "recipe": "answer",
}
_JARVIS_WIDGET_TO_TYPE = {
    "mini_music_player": "music", "data_card": "data_card",
    "crypto_card": "crypto", "stock_card": "stock",
}


def _has_music_config(cfg):
    """True when a delivered music player carries a readable configuration."""
    return isinstance(cfg, dict) and bool(
        (isinstance(cfg.get("genre"), str) and cfg["genre"].strip())
        or cfg.get("tracks") or cfg.get("queueLabel")
    )


def _jarvis_skill_type(debug):
    skill = str(debug.get("skill") or "").strip()
    widget_type = str(debug.get("widget_type") or "").strip()
    if skill in _JARVIS_SKILL_TO_TYPE:
        return _JARVIS_SKILL_TO_TYPE[skill]
    return _JARVIS_WIDGET_TO_TYPE.get(
        widget_type, widget_type or skill or "jarvis-skill")


def route_from_debug(debug):
    """Map a first debug frame to (widget type, query, live) for scoring."""
    debug = debug or {}
    path = debug.get("path")
    if path == "fast-path":
        got_type = ("open_app" if debug.get("widget_type") == "open_app" else
                    PREFIX_TO_TYPE.get(debug.get("id_prefix"), debug.get("id_prefix")))
        return got_type, debug.get("query") or "", None
    if path == "router":
        got_type = (debug.get("widgets") or [None])[0]
        got_query = (debug.get("queries") or [""])[0] or ""
        got_live = ((debug.get("modifiers") or [{}])[0] or {}).get("live")
        return got_type, got_query, got_live
    if path == "jarvis-skill":
        return _jarvis_skill_type(debug), debug.get("query") or "", None
    return path or "agent", "", None


def score(row, got_type, got_kind, got_query, got_live=None, got_player=None):
    ok_type = got_type == row["type"]
    ok_kind = True
    if row["type"] == "music" and row.get("kind"):
        # The widget treats kind "" exactly like "genre" (genre mix first,
        # artist on a miss — widgets.js startStream), so "" is right for a
        # genre ask and wrong for an artist ask.
        got = got_kind or ""
        ok_kind = got == row["kind"] or (row["kind"] == "genre" and got == "")
    ok_subj = True
    if row.get("subject"):
        ok_subj = row["subject"].lower() in (got_query or "").lower()
    ok_live = True
    if row.get("live") is not None and got_live is not None:
        ok_live = bool(got_live) == bool(row["live"])
    ok_player = True
    parts = {"type": ok_type, "kind": ok_kind, "subject": ok_subj, "live": ok_live}
    if got_player is not None:
        ok_player = bool(got_player)
        parts["player"] = ok_player
    return ok_type and ok_kind and ok_subj and ok_live and ok_player, parts


async def run_router(rows):
    # app.llm copies app.main's globals at import; importing app.llm first left
    # it partially initialised (ImportError on discover_fallback_vllm_model).
    import app.main  # noqa: F401
    from app.llm import route_with_llm
    out = []
    for row in rows:
        t0 = time.perf_counter()
        plan = await route_with_llm(row["m"], "")
        dt = time.perf_counter() - t0
        w = ((plan or {}).get("widgets") or [{}])[0] if plan else {}
        mods = w.get("modifiers") or {}
        got_type = w.get("type") or ("reply" if (plan or {}).get("reply") else
                                     "defer" if (plan or {}).get("defer") else None)
        got_kind = mods.get("kind", "")
        got_query = w.get("query") or ""
        ok, parts = score(row, got_type, got_kind, got_query, mods.get("live"))
        out.append({"m": row["m"], "ok": ok, "parts": parts, "type": got_type,
                    "kind": got_kind, "query": got_query, "secs": round(dt, 2),
                    "subject_type": ((plan or {}).get("checks") or {}).get("subject_type"),
                    "expect": row})
    return out


def _wants_music(ev):
    return (ev.get("widget_type") == "mini_music_player"
            or "music" in (ev.get("widgets") or []))


def _component_config(body):
    """Read a widget config from data-hn-config or the legacy x-data literal."""
    m = re.search(r'data-hn-config=(?:"([^"]*)"|\'([^\']*)\')', body)
    if m:
        try:
            return json.loads(_html.unescape(m.group(1) or m.group(2)))
        except Exception:
            return None
    x = re.search(r'musicPlayerWidget\(\{([^)]*)\}\)', _html.unescape(body))
    if not x:
        return None
    g = re.search(r'genre:\s*"([^"]*)"', x.group(1))
    k = re.search(r'kind:\s*"([^"]*)"', x.group(1))
    return {"genre": g.group(1) if g else "", "kind": k.group(1) if k else ""}


def _collect_system_stream(lines, t0):
    """Parse SSE lines until the first non-music debug or done frame."""
    debug = cfg = first_debug_at = None
    refined = stream_error = False
    for line in lines:
        if not line.startswith("data: "):
            continue
        try:
            ev = json.loads(line[6:])
        except (json.JSONDecodeError, TypeError):
            continue
        kind = ev.get("type")
        if kind == "error":
            stream_error = True
            continue
        if kind == "debug" and debug is None:
            debug, first_debug_at = ev, time.perf_counter() - t0
            if not _wants_music(ev):
                break
        if kind == "component":
            cfg = _component_config(ev.get("html") or ev.get("content") or "")
            # Keep reading: a late router answer sends a SECOND component
            # (path router-refine) that rebuilds the player.
            continue
        if kind == "debug" and ev.get("path") == "router-refine":
            refined = True
        if kind == "done":
            break
    return debug, cfg, first_debug_at, refined, stream_error


def run_system(rows):
    from fastapi.testclient import TestClient
    from app.main import app
    client = TestClient(app)
    canvas = '<div id="dashboard-grid" class="dashboard-grid"></div>'
    out = []
    for row in rows:
        sid = f"eval-{uuid.uuid4().hex[:8]}"
        t0 = time.perf_counter()
        with client.stream("POST", "/session/message", json={
                "session_id": sid, "message": row["m"], "current_canvas": canvas}) as r:
            debug, cfg, first_debug_at, refined, stream_error = _collect_system_stream(
                r.iter_lines(), t0)
        debug = debug or {}
        got_type, got_query, got_live = route_from_debug(debug)
        cfg = cfg if isinstance(cfg, dict) else None
        player_ok = None
        if row["type"] == "music":
            # A debug announcement alone is not playback: require a delivered
            # player config and no playback error frame.
            player_ok = bool(cfg and _has_music_config(cfg) and not stream_error)
            got_kind = str(cfg.get("kind") or "") if cfg else ""
            got_query = str(cfg.get("genre") or cfg.get("queueLabel")
                            or cfg.get("title") or "") if cfg else ""
        else:
            got_kind = (cfg or {}).get("kind", "") or (debug.get("kind") or "")
            if cfg and cfg.get("genre"):
                got_query = cfg["genre"]
        ok, parts = score(row, got_type, got_kind, got_query, got_live, player_ok)
        out.append({"m": row["m"], "ok": ok, "parts": parts,
                    "path": debug.get("path") + ("+refine" if refined else "") if debug.get("path") else None,
                    "type": got_type, "kind": got_kind, "query": got_query,
                    "secs": round(first_debug_at or (time.perf_counter() - t0), 2),
                    "expect": row})
    return out


def summarize(results, label):
    n = len(results)
    ok = sum(r["ok"] for r in results)
    secs = sorted(r["secs"] for r in results)
    p95 = secs[min(n - 1, int(round(0.95 * (n - 1))))] if secs else 0
    by_type = {}
    for r in results:
        t = r["expect"]["type"]
        a, b = by_type.get(t, (0, 0))
        by_type[t] = (a + r["ok"], b + 1)
    print(f"\n== {label}: {ok}/{n} = {100 * ok / max(n, 1):.1f}%  "
          f"latency p50={statistics.median(secs) if secs else 0:.2f}s p95={p95:.2f}s")
    for t, (a, b) in sorted(by_type.items()):
        print(f"   {t:<11} {a}/{b}")
    return {"label": label, "ok": ok, "n": n, "p50": statistics.median(secs) if secs else 0,
            "p95": p95, "by_type": by_type}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--mode", choices=["router", "system"], required=True)
    ap.add_argument("--only", default="", help="substring filter on the message")
    ap.add_argument("--type", default="", help="only rows expecting this widget type")
    ap.add_argument("--out", default="")
    args = ap.parse_args()
    rows = [r for r in EVAL if args.only.lower() in r["m"].lower()
            and (not args.type or r["type"] == args.type)]
    results = asyncio.run(run_router(rows)) if args.mode == "router" else run_system(rows)
    for r in results:
        flag = "PASS" if r["ok"] else "FAIL"
        bad = ",".join(k for k, v in r["parts"].items() if not v)
        print(f"{flag} {r['secs']:>6.2f}s  {r['m'][:60]:<60} → {r.get('path', 'router')}/"
              f"{r['type']} kind={r['kind']!r} q={r['query'][:40]!r}" + (f"  [{bad}]" if bad else ""))
    summary = summarize(results, args.mode)
    if args.out:
        pathlib.Path(args.out).write_text(json.dumps({"summary": summary, "rows": results}, indent=1))


if __name__ == "__main__":
    main()
