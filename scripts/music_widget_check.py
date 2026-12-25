"""End-to-end: "play jungle music" against the LIVE app must go through the
music-player service's genre SSE mix — never the local library.

Pins the fix for "jungle music played from my library": the hardcoded
client-side genre list is gone, so an arbitrary genre must hit
/api/youtube/mix/<genre>/stream?type=genre on the music-player service (:8002),
start streaming audio from it, and populate the queue UI.

Requires the live stack: html-notes (:8035) + music-player (:8002) +
scraper-service (:3031) on the NAS. Live check — not CI.

Run: .venv/bin/python scripts/music_widget_check.py
"""
import sys
import urllib.parse
from music_widget_geometry import base_height, border_ok, height_matches, iframe_matches, widget_frame
from playwright.sync_api import TimeoutError as PlaywrightTimeoutError, sync_playwright

HOST = "http://10.0.0.16:8035"
MUSIC = ":8002"

results, failures = [], 0


def check(name, ok, detail=""):
    global failures
    results.append((ok, name, detail))
    if not ok:
        failures += 1


with sync_playwright() as p:
    b = p.chromium.launch()
    pg = b.new_page()

    music_requests = []
    pg.on("request", lambda r: music_requests.append(r.url) if MUSIC in r.url else None)

    pg.goto(HOST, wait_until="domcontentloaded")
    pg.wait_for_selector("#chat-input", timeout=15000)

    pg.fill("#chat-input", "play jungle music")
    pg.press("#chat-input", "Enter")

    # The widget shell renders fast; audio may take the cold pipeline a while.
    pg.wait_for_selector('[id*="music"] , [x-data*="musicPlayerWidget"]', timeout=30000)
    widget = pg.locator('[x-data*="musicPlayerWidget"]').first

    # 1. Routing: exactly one genre SSE stream request, zero library dumps.
    pg.wait_for_timeout(2000)
    stream_reqs = [u for u in music_requests if "/api/youtube/mix/" in u and "/stream" in u]
    check("genre SSE stream requested",
          any("type=genre" in u and "jungle" in urllib.parse.unquote(u) for u in stream_reqs),
          f"stream reqs: {stream_reqs}")
    check("no /api/tracks library dump",
          not any(u.rstrip("/").endswith("/api/tracks") for u in music_requests),
          str([u for u in music_requests if "tracks" in u]))

    # 2. Playback: within 60s (cold pipeline) the audio element streams from
    #    the music-player service.
    try:
        pg.wait_for_function(
            """() => {
                const w = document.querySelector('[x-data*="musicPlayerWidget"]');
                if (!w) return false;
                const d = Alpine.$data(w);
                return d && d.audio && d.audio.src && d.audio.src.includes('/api/youtube/stream/');
            }""", timeout=60000)
        check("audio streams from music-player", True)
    except Exception:
        state = pg.evaluate(
            """() => {
                const w = document.querySelector('[x-data*="musicPlayerWidget"]');
                if (!w) return 'no widget';
                const d = Alpine.$data(w);
                return d ? {src: d.audio && d.audio.src, err: d.error, q: d.queue.length,
                            status: d.streamStatus} : 'no alpine data';
            }""")
        check("audio streams from music-player", False, str(state))

    # 2b. Geometry on the SSE-rendered widget (not an injected one): the canvas
    # re-render path (renderDynamicComponents -> initCanvasWidgets) must keep the
    # 2D card's derived height: 2:1 screen + 18 px drag header + 34 px controls
    # = width/2 + 52. A stripped inline height leaves the card in an auto-height
    # box instead.
    geo = pg.evaluate(
        """() => {
            const w = document.querySelector('[x-data*="musicPlayerWidget"]');
            const r = w.getBoundingClientRect();
            const cs = getComputedStyle(w);
            const head = w.querySelector(':scope > .widget-header.music-drag-bar');
            const ifr = w.querySelector('iframe');
            const hr = head ? head.getBoundingClientRect() : null;
            const ir = ifr ? ifr.getBoundingClientRect() : null;
            return { w: r.width, h: r.height, inlineH: w.style.height,
                     clientWidth: w.clientWidth, offsetWidth: w.offsetWidth,
                     clientHeight: w.clientHeight, offsetHeight: w.offsetHeight,
                     maxH: cs.maxHeight, headerH: hr ? hr.height : 0,
                     iframeH: ir ? ir.height : 0,
                     handle: !!w.querySelector(':scope > .widget-resize-handle') };
        }""")
    check("SSE-rendered widget keeps its derived height (content width/2 + 52px + 10px border)",
          geo["w"] > 40
          and height_matches(geo)
          and border_ok(geo)
          and abs(geo["headerH"] - 18) <= 1
          and iframe_matches(geo),
          str(geo))
    check("no corner grip on the music widget", not geo["handle"], str(geo))

    # 3. Queue: more than one track landed; the panel opens and jumping works.
    qlen = pg.evaluate(
        """() => Alpine.$data(document.querySelector('[x-data*="musicPlayerWidget"]')).queue.length""")
    check("queue holds multiple tracks", qlen > 1, f"queue={qlen}")

    # The queue lives on the 2D card's #queue drawer inside the iframe, opened
    # by the #controls .hs-key[data-action="queue"] key.
    card = widget_frame(pg, '[x-data*="musicPlayerWidget"] iframe')
    check("walkman card iframe is present", card is not None, "no music widget frame")
    if card is not None:
        try:
            card.wait_for_selector('#controls .hs-key', timeout=15000)
        except PlaywrightTimeoutError:
            pass
        controls_ready = card.evaluate(
            "() => !!document.querySelector('#controls .hs-key') && "
            "!!document.getElementById('scr')")
        check("walkman card controls are ready", controls_ready, "card controls never appeared")
    if card is not None and controls_ready:
        dom = card.evaluate(
            """() => {
                const card = document.getElementById('card');
                const vol = document.querySelector('#controls input#volTrack');
                return {
                    order: [...card.children].map(n => n.id).join(','),
                    scr: !!document.querySelector('#screen .lcd canvas#scr'),
                    aux: [...document.querySelectorAll('#screen .hs-aux')]
                        .map(b => b.dataset.action),
                    keys: [...document.querySelectorAll('#controls .hs-key')]
                        .map(b => b.dataset.action),
                    vol: vol ? {type: vol.type, min: vol.min, max: vol.max} : null,
                    grip: !!document.querySelector('#controls #resize-grip'),
                    retired: !!document.querySelector(
                        'model-viewer, #mv, .hs-screen, #cornerGrip'),
                };
            }""")
        check("card renders the 2D Paper Negative DOM",
              dom["order"] == "screen,queue,controls" and dom["scr"]
              and dom["aux"] == ["thumb_up", "thumb_down", "history", "open", "close", "mute"]
              and dom["keys"] == ["prev", "play", "stop", "next", "queue"]
              and dom["vol"] == {"type": "range", "min": "0", "max": "100"}
              and dom["grip"] and not dom["retired"],
              str(dom))

        card.evaluate(
            """() => document.querySelector('#controls .hs-key[data-action="queue"]').click()""")
        try:
            card.wait_for_function(
                "() => document.getElementById('queue').classList.contains('on')", timeout=5000)
            opened = True
        except Exception:
            opened = False
        check("queue key opens the drawer on the card", opened,
              card.evaluate("() => document.getElementById('queue').className"))
        rows = card.locator("#qrows .row").count()
        check("queue panel shows upcoming rows", rows >= 1, f"rows={rows}")
        pg.wait_for_timeout(400)
        host = pg.evaluate(
            """() => {
                const w = document.querySelector('[x-data*="musicPlayerWidget"]');
                const d = Alpine.$data(w);
                return { open: d.walkmanOpen, base: d.walkmanBaseH, h: d.walkmanHeight,
                         width: w.getBoundingClientRect().width,
                         clientWidth: w.clientWidth, offsetWidth: w.offsetWidth,
                         clientHeight: w.clientHeight, offsetHeight: w.offsetHeight,
                         box: Math.round(w.getBoundingClientRect().height) };
            }""")
        check("the card tells the host the drawer opened",
              host["open"] is True and host["h"] == host["base"] + 148
              and abs(host["base"] - base_height(host)) <= 2
              and abs(host["box"] - host["h"]) <= 1, str(host))

        if rows >= 1:
            target = card.evaluate(
                """() => { const r = [...document.querySelectorAll('#qrows .row')]
                             .find(r => r.dataset.i === '1') || document.querySelector('#qrows .row');
                           return r ? r.dataset.i : null; }""")
            card.evaluate(
                """() => { const r = [...document.querySelectorAll('#qrows .row')]
                             .find(r => r.dataset.i === '1') || document.querySelector('#qrows .row');
                           r.click(); }""")
            pg.wait_for_timeout(800)
            after = pg.evaluate(
                """() => Alpine.$data(document.querySelector('[x-data*="musicPlayerWidget"]')).currentIndex""")
            check("clicking a queue row jumps the track", str(after) == str(target),
                  f"row {target} -> currentIndex {after}")

    # 4. The SSE stream must not linger: once done/playing, the EventSource is
    #    closed (reconnect-storm guard against the 10/min mix rate limit).
    pg.wait_for_timeout(1500)
    es_open = pg.evaluate(
        """() => { const d = Alpine.$data(document.querySelector('[x-data*="musicPlayerWidget"]'));
                   return d.es !== null && (!d.queue.length); }""")
    check("no orphaned EventSource after tracks landed", not es_open)

    b.close()

for ok, name, detail in results:
    print(f"  {'✓' if ok else '✗'} {name}" + (f"   [{detail}]" if not ok and detail else ""))
print(f"\n{'✗' if failures else '✓'} {len(results) - failures}/{len(results)} checks passed")
sys.exit(1 if failures else 0)
