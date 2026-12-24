"""End-to-end: asking the LIVE app for a video spawns a 2D Paper Negative TV
window, and asking for a second video changes the channel — the screen goes to
snow and the new channel comes up.

This is the user-visible flow, not an injected widget: it drives the real chat
input and the real SSE turn, so it also proves the widget the server renders
carries the 2D TV card and the derived height (16:9 video, 200px floor,
18px drag bar, 34px controls, 20px paper border).

Requires the live stack: html-notes (:8035). Live check — not CI.

Run: .venv/bin/python scripts/youtube_crt_flow_check.py
"""
import re
import sys
import time
from playwright.sync_api import sync_playwright

from tv_geometry import derived_height

HOST = "http://10.0.0.16:8035"

results, failures = [], 0


def check(name, ok, detail=""):
    global failures
    results.append((ok, name, detail))
    if not ok:
        failures += 1


def report():
    for ok, name, detail in results:
        print(f"{'✓' if ok else '✗'} {name}" + (f" — {detail}" if detail and not ok else ""))
    print(f"\n{len(results) - failures}/{len(results)} checks passed")


def crt_frame(pg):
    """The card of the newest youtube widget, if its document is up."""
    for f in pg.frames:
        if "crt/player.html" in (f.url or ""):
            return f
    return None


def static_on(fr):
    try:
        return fr.evaluate("() => { const s = document.getElementById('static');"
                           " if (!s) return false; const c = getComputedStyle(s);"
                           " return c.opacity !== '0' && c.display !== 'none'; }")
    except Exception:
        return False


def video_id_from(url):
    match = re.search(r"/embed/([^?&/]+)", url or "") or re.search(r"[?&]v=([^&#]+)", url or "")
    return match.group(1) if match else ""


def card_state(fr):
    try:
        return fr.evaluate("""() => {
            const y = document.getElementById('yt'), ns = document.getElementById('nosig');
            const link = document.getElementById('nosig-link');
            const sc = y ? getComputedStyle(y) : null;
            return {src: y ? (y.src || '') : '', nosig: !!(ns && ns.classList.contains('on')),
                    watch: link ? (link.getAttribute('href') || '') : '',
                    visible: !!(y && sc && sc.visibility !== 'hidden' && sc.opacity !== '0' && sc.display !== 'none')};
        }""")
    except Exception:  # noqa: BLE001 — frame can navigate mid-poll
        return None


def widget_boxes(pg):
    return pg.evaluate("""() => [...document.querySelectorAll('.widget-container.youtube-player')].map(el => ({
        id: el.id, w: el.offsetWidth, h: el.offsetHeight, clientWidth: el.clientWidth,
        iframes: el.querySelectorAll('iframe').length,
        src: (el.querySelector('iframe') || {}).src || ''
    }))""")


with sync_playwright() as p:
    b = p.chromium.launch(args=["--use-gl=swiftshader", "--enable-unsafe-swiftshader"])
    pg = b.new_page(viewport={"width": 1600, "height": 1000})
    pg.goto(HOST, wait_until="domcontentloaded")
    pg.wait_for_selector("#chat-input", timeout=30000)

    # ── first ask: a video ──────────────────────────────────────────────────
    pg.fill("#chat-input", "play a video of a cat")
    pg.press("#chat-input", "Enter")
    try:
        pg.wait_for_function("() => document.querySelectorAll('.widget-container.youtube-player').length > 0",
                             timeout=180000)
        check("a video ask spawns a TV widget", True)
    except Exception:
        check("a video ask spawns a TV widget", False, "no .youtube-player appeared")

    # The card is a plain same-origin document; wait for its screen to mount.
    deadline = time.time() + 60
    fr = None
    mounted = False
    while time.time() < deadline:
        fr = crt_frame(pg)
        if fr is not None:
            try:
                fr.wait_for_function("() => document.getElementById('card') && document.getElementById('screen')",
                                     timeout=max(1000, min(20000, int((deadline - time.time()) * 1000))))
                mounted = True
                break
            except Exception:
                pass
        pg.wait_for_timeout(500)
    check("the spawned widget is the 2D TV card", mounted,
          (fr.url if fr else "no frame") if not mounted else "")

    boxes = widget_boxes(pg)
    check("the spawned widget derives its height from the 16:9 video area",
          any(derived_height(b) for b in boxes),
          str([(round(b["w"]), round(b["h"]), b["clientWidth"]) for b in boxes]))
    check("the spawned widget holds exactly one iframe (the card)",
          all(b["iframes"] == 1 for b in boxes), str([b["iframes"] for b in boxes]))

    first_video = ""
    tuned_ok = False
    if mounted and fr is not None:
        deadline = time.time() + 45
        while time.time() < deadline:
            state = card_state(fr) if not static_on(fr) else None
            if state and ((state["src"] and "embed" in state["src"]) or state["nosig"]):
                tuned_ok = True
                first_video = video_id_from(state["watch"] if state["nosig"] else state["src"])
                break
            pg.wait_for_timeout(150)
    check("the screen settles on the first video (or NO SIGNAL if it blocks embedding)", tuned_ok,
          f"first={first_video!r}")

    # ── second ask: the channel changes, and it looks like static ───────────
    pg.fill("#chat-input", "now play a video of a dog")
    pg.press("#chat-input", "Enter")
    saw_static = False
    deadline = time.time() + 180
    while time.time() < deadline and not saw_static:
        fr2 = crt_frame(pg)
        if fr2 is not None and static_on(fr2):
            saw_static = True
            break
        pg.wait_for_timeout(120)
    check("changing the video puts snow on the screen", saw_static)

    second_video = ""
    second_blocked = False
    deadline = time.time() + 180
    while time.time() < deadline and not second_video:
        fr2 = crt_frame(pg)
        if fr2 is not None and not static_on(fr2):
            state = card_state(fr2)
            if state:
                candidate = video_id_from(state["watch"] if state["nosig"] else state["src"])
                if state["nosig"]:
                    second_blocked = True
                    second_video = candidate
                    break
                if state["visible"] and candidate and candidate != first_video:
                    second_video = candidate
                    break
        pg.wait_for_timeout(150)
    check("the second turn clears snow and tunes a different video (or NO SIGNAL if it blocks embedding)",
          bool(second_video) and second_video != first_video,
          f"first={first_video!r} second={second_video!r} blocked={second_blocked}")

    boxes2 = widget_boxes(pg)
    check("every TV widget still derives height from its 16:9 video area after the second turn",
          all(derived_height(b) for b in boxes2),
          str([(round(b["w"]), round(b["h"]), b["clientWidth"]) for b in boxes2]))

    b.close()

report()
sys.exit(1 if failures else 0)
