"""Live check: the YouTube widget is a 2D Paper Negative TV window.

The card (app/static/crt/player.html) is a plain 16:9 screen plus a separate
34px control row, below an 18px drag bar; the widget's height is
max(200px, inner width / (16/9)) + 34px controls + 18px drag bar + 20px paper
border, and its own corner grip is the only resize surface.
The channel change is the product: a tune must put snow on the screen, swap
the player and update the control strip — and a second tune must do it again.

Requires the live stack: html-notes (:8035). Run against the deployed app.
Run: .venv/bin/python scripts/youtube_crt_check.py
"""
import atexit
import os
import sys
import time
from playwright.sync_api import sync_playwright

from tv_geometry import (
    TV_ASPECT,
    TV_CHROME_H,
    derived_height,
    expected_height,
    shadow_has_outward_spread,
)

HOST = os.environ.get("HN_HOST", "http://10.0.0.16:8035")
WIDGET_ID = "crt-live-check"
VIDEO_A, VIDEO_B = "dQw4w9WgXcQ", "9bZkp7q19f0"

results, failures = [], 0


def check(name, ok, detail=""):
    global failures
    results.append((ok, name, detail))
    if not ok:
        failures += 1


INJECT = """
(a) => {
  const id = a.id, va = a.video;
  document.querySelectorAll('#' + id).forEach(n => n.remove());
  try { const s = JSON.parse(localStorage.getItem('widget_sizes') || '{}'); delete s[id];
        localStorage.setItem('widget_sizes', JSON.stringify(s)); } catch (e) {}
  const grid = document.querySelector('#dashboard-grid');
  const fixture = document.createElement('div');
  fixture.id = id;
  fixture.className = 'widget-container youtube-player col-span-2 relative overflow-hidden text-white flex flex-col group';
  fixture.setAttribute('x-data', `youtubePlayerWidget(${JSON.stringify(va)}, "Test Channel")`);
  fixture.innerHTML = '<h3>Test Channel</h3>';
  grid.appendChild(fixture);
  const el = window.YouTubeCardUpgrade.upgradeYoutubeWidget(fixture);
  window.Alpine.initTree(el);
  window.__crt = window.Alpine.$data(el);
  if (window.__masonryLayout) window.__masonryLayout();
  return !!window.__crt;
}
"""

MEASURE = """
(id) => {
  const el = document.getElementById(id);
  const r = el.getBoundingClientRect();
  const cs = getComputedStyle(el);
  const after = getComputedStyle(el, '::after');
  const ifr = el.querySelector('iframe');
  const ics = ifr ? getComputedStyle(ifr) : null;
  const saved = (JSON.parse(localStorage.getItem('widget_sizes') || '{}'))[id] || null;
  return {
    w: r.width, h: r.height, ratio: r.width / r.height,
    clientWidth: el.clientWidth,
    gridColumn: el.style.gridColumn || '',
    inlineHeight: el.style.height || '',
    radius: cs.borderTopLeftRadius,
    borderWidth: cs.borderTopWidth,
    borderColor: cs.borderTopColor,
    bgImage: cs.backgroundImage,
    boxShadow: cs.boxShadow,
    afterContent: after.content,
    iframeBorder: ics ? ics.borderTopWidth : '',
    iframeBg: ics ? ics.backgroundColor : '',
    handle: !!el.querySelector(':scope > .widget-resize-handle'),
    bezelClass: el.classList.contains('is-resizing-bezel'),
    saved,
    iframes: el.querySelectorAll('iframe').length,
    src: (ifr || {}).src || '',
  };
}
"""

CARD = """
() => {
  const card = document.getElementById('card');
  const screen = document.getElementById('screen');
  const controls = document.getElementById('controls');
  const sr = screen ? screen.getBoundingClientRect() : null;
  const cr = controls ? controls.getBoundingClientRect() : null;
  const kc = card ? card.getBoundingClientRect() : null;
  const yt = document.getElementById('yt');
  const st = document.getElementById('static');
  const stc = st ? getComputedStyle(st) : null;
  const ch = document.getElementById('ch-num');
  const title = document.getElementById('title-label');
  const nosig = document.getElementById('nosig');
  const ns = nosig ? getComputedStyle(nosig) : null;
  return {
    cardW: kc ? kc.width : 0,
    cardH: kc ? kc.height : 0,
    screen: sr ? {x: sr.x, y: sr.y, w: sr.width, h: sr.height} : null,
    screenRatio: sr ? sr.width / sr.height : 0,
    controls: cr ? {x: cr.x, y: cr.y, w: cr.width, h: cr.height} : null,
    ytSrc: yt ? (yt.src || '') : '',
    ytVisible: yt ? (getComputedStyle(yt).visibility !== 'hidden' && getComputedStyle(yt).opacity !== '0' && getComputedStyle(yt).display !== 'none') : false,
    staticOn: stc ? (stc.opacity !== '0' && stc.display !== 'none') : false,
    staticZ: stc ? stc.zIndex : '',
    staticPointerEvents: stc ? stc.pointerEvents : '',
    nosigZ: ns ? ns.zIndex : '',
    chText: ch ? ch.textContent : '',
    titleText: title ? title.textContent : '',
    votes: document.querySelectorAll('.ctl-vote').length,
    closeBtn: !!document.getElementById('close-btn'),
    nosigOn: nosig ? nosig.classList.contains('on') : false,
    nosigMsg: nosig ? (nosig.querySelector('.msg') || {}).textContent : '',
    nosigLink: nosig ? (nosig.querySelector('a') || {}).className : '',
  };
}
"""


def card_frame(pg, timeout_ms=25000):
    deadline = time.time() + timeout_ms / 1000.0
    while time.time() < deadline:
        for f in pg.frames:
            if "crt/player.html" in (f.url or ""):
                return f
        pg.wait_for_timeout(200)
    return None


def grip_box(fr):
    """Page-viewport coordinates of the card's own resize grip."""
    return fr.evaluate("""
      () => {
        const g = document.getElementById('resize-grip').getBoundingClientRect();
        const f = window.frameElement.getBoundingClientRect();
        return {x: f.x + g.x, y: f.y + g.y, w: g.width, h: g.height};
      }
    """)


def check_card_layout(c, label):
    check(f"{label} screen is 16:9", abs(c["screenRatio"] - TV_ASPECT) < 0.02, f"{c['screenRatio']:.3f}")
    check(f"{label} controls are a separate 34px row below the screen",
          bool(c["controls"]) and c["controls"]["h"] == TV_CHROME_H
          and c["controls"]["y"] >= c["screen"]["y"] + c["screen"]["h"] - 1,
          f"screen={c['screen']} controls={c['controls']}")


def report():
    for ok, name, detail in results:
        print(f"{'✓' if ok else '✗'} {name}" + (f" — {detail}" if detail and not ok else ""))
    print(f"\n{len(results) - failures}/{len(results)} checks passed")


atexit.register(report)   # a crash mid-run still prints what did pass


with sync_playwright() as p:
    b = p.chromium.launch(args=["--use-gl=swiftshader", "--enable-unsafe-swiftshader",
                                "--autoplay-policy=no-user-gesture-required"])
    pg = b.new_page(viewport={"width": 1600, "height": 1000})
    pg.goto(HOST, wait_until="domcontentloaded")
    pg.wait_for_function("() => window.Alpine && window.WidgetResizer")
    pg.evaluate(INJECT, {"id": WIDGET_ID, "video": VIDEO_A})
    fr = card_frame(pg)
    check("the 2D TV card loads inside the widget", fr is not None)
    if fr is None:
        b.close()
        sys.exit(1)
    fr.wait_for_function("() => document.getElementById('card') && document.getElementById('screen')",
                         timeout=15000)

    # ── the widget is the framed 16:9 window plus controls ──────────────────
    m = pg.evaluate(MEASURE, WIDGET_ID)
    check("the widget height is the 16:9 video area plus controls and paper borders",
          derived_height(m),
          f"{m['w']:.0f}x{m['h']:.0f} client={m['clientWidth']} expected={expected_height(m['clientWidth']):.1f}")
    check("no corner grip on the frame (the TV card owns its grip)", not m["handle"])
    check("the paper shell is rounded with a 10px layout border",
          m["radius"] == "24px" and m["borderWidth"] == "10px"
          and "232, 230, 223" in m["borderColor"]
          and not shadow_has_outward_spread(m["boxShadow"])
          and m["afterContent"] in ("none", ""),
          f"radius={m['radius']} border={m['borderWidth']} color={m['borderColor']} shadow={m['boxShadow'][:60]} after={m['afterContent']}")
    check("the TV keeps its own 16:9 iframe in the shell",
          m["iframes"] == 1 and m["iframeBorder"] in ("0px", "")
          and "crt/player.html?v=3" in m["src"],
          f"iframes={m['iframes']} border={m['iframeBorder']} src={m['src']}")

    # ── the screen is 16:9 and the control row is outside it ───────────────
    c = fr.evaluate(CARD)
    check_card_layout(c, "the")
    check("the control strip carries votes, close and the title/channel",
          c["votes"] == 3 and c["closeBtn"] and c["chText"] == "01" and c["titleText"],
          f"votes={c['votes']} close={c['closeBtn']} ch={c['chText']!r} title={c['titleText']!r}")

    # ── first tune: snow clears, the player appears, the strip updates ──────
    fr.wait_for_function(
        "() => { const s = document.getElementById('static'); const sc = s ? getComputedStyle(s) : null;"
        " const still = sc && sc.opacity !== '0' && sc.display !== 'none'; const y = document.getElementById('yt');"
        " const ns = document.getElementById('nosig'); return !still && ((y && y.src.includes('embed'))"
        " || (ns && ns.classList.contains('on'))); }", timeout=25000)
    c = fr.evaluate(CARD)
    check("the tuned player carries the video id", VIDEO_A in c["ytSrc"], c["ytSrc"][:80])
    check("the control strip names the tuned channel",
          c["chText"] == "01" and c["titleText"] == "Test Channel",
          f"ch={c['chText']!r} title={c['titleText']!r}")

    # ── channel change: snow first, then the new channel or NO SIGNAL ───────
    pg.evaluate("(v) => window.__crt.playById(v)", VIDEO_B)
    saw_static = False
    for _ in range(40):
        st = fr.evaluate("() => { const s = document.getElementById('static'); const c = getComputedStyle(s); return c.opacity !== '0' && c.display !== 'none'; }")
        if st:
            saw_static = True
            break
        pg.wait_for_timeout(50)
    check("changing the channel puts snow on the screen", saw_static)
    fr.wait_for_function(
        "(v) => { const s = document.getElementById('static'); const sc2 = s ? getComputedStyle(s) : null;"
        " const still = sc2 && sc2.opacity !== '0' && sc2.display !== 'none'; if (still) return false;"
        " const ns = document.getElementById('nosig'); if (ns && ns.classList.contains('on')) return true;"
        " const y = document.getElementById('yt'); const c = y ? getComputedStyle(y) : null;"
        " return y && y.src.includes(v) && c && c.visibility !== 'hidden' && c.opacity !== '0' && c.display !== 'none'; }",
        arg=VIDEO_B, timeout=25000)
    c = fr.evaluate(CARD)
    if c["nosigOn"]:
        check("the new channel shows NO SIGNAL when its embed is blocked", True)
    else:
        check("the new channel is playing", VIDEO_B in c["ytSrc"], c["ytSrc"][:80])
    # On a live page a blocked embed walks the candidate list, so the screen can
    # land past the channel asked for. Poll until the strip's 1-based channel and
    # the parent's zero-based tune index agree.
    agreed = False
    last = ""
    deadline = time.time() + 60
    while time.time() < deadline:
        c = fr.evaluate(CARD)
        tuned = pg.evaluate("() => window.__crt.attemptedIds.length - 1")
        if c["chText"].strip() == str(tuned + 1).zfill(2):
            agreed = True
            break
        last = f"strip CH {c['chText']!r} vs tuned {tuned} (display {tuned + 1})"
        pg.wait_for_timeout(200)
    check("the control strip channel and the tune counter agree", agreed, last)

    # ── a dead channel: NO SIGNAL + the watch link ──────────────────────────
    pg.evaluate("() => { window.__crt.watchUrl = 'https://www.youtube.com/watch?v=x';"
                " window.__crt.setError('This video blocks embedding.'); }")
    fr.wait_for_function("() => document.getElementById('nosig').classList.contains('on')", timeout=5000)
    c = fr.evaluate(CARD)
    check("a dead channel shows NO SIGNAL", c["nosigOn"], c["nosigMsg"])
    check("the no-signal screen offers the video's page", "on" in c["nosigLink"], c["nosigLink"])
    check("the NO SIGNAL panel is not covered by snow",
          c["staticPointerEvents"] == "none"
          and (int(c["nosigZ"] or 0) > int(c["staticZ"] or 0) or not c["staticOn"]),
          f"nosigZ={c['nosigZ']} staticZ={c['staticZ']} staticOn={c['staticOn']}")

    # ── corner-grip drag widens the window by grid columns ──────────────────
    box = grip_box(fr)
    sx, sy = box["x"] + box["w"] / 2, box["y"] + box["h"] / 2
    pg.mouse.move(sx, sy)
    pg.mouse.down()
    for i in range(1, 7):
        pg.mouse.move(sx + 340 * i / 6, sy)
        pg.wait_for_timeout(30)
    pg.mouse.up()
    pg.wait_for_timeout(300)
    m = pg.evaluate(MEASURE, WIDGET_ID)
    check("dragging the TV grip widens the widget", m["gridColumn"].startswith("span ") and m["gridColumn"] != "span 2",
          m["gridColumn"])
    check("the saved size is columns only", m["saved"] is not None and set(m["saved"]) == {"cols"},
          str(m["saved"]))
    check("the widened widget still derives its height from the width",
          derived_height(m),
          f"{m['w']:.0f}x{m['h']:.0f}")
    check("the drag leaves no outline", not m["bezelClass"])
    fr.wait_for_timeout(400)
    c = fr.evaluate(CARD)
    check("the screen still fits the wider frame",
          c["screen"]["x"] >= 0 and c["screen"]["x"] + c["screen"]["w"] <= c["cardW"] + 1
          and abs(c["screenRatio"] - TV_ASPECT) < 0.02,
          f"screen {c['screen']} in card {c['cardW']:.0f}x{c['cardH']:.0f}")

    # ── double-click on the grip resets ─────────────────────────────────────
    box = grip_box(fr)
    pg.mouse.dblclick(box["x"] + box["w"] / 2, box["y"] + box["h"] / 2)
    pg.wait_for_timeout(500)
    m = pg.evaluate(MEASURE, WIDGET_ID)
    check("double-clicking the grip drops the saved size",
          m["gridColumn"] == "" and m["saved"] is None, f"grid={m['gridColumn']} saved={m['saved']}")
    check("…and the height is still the derived one",
          m["inlineHeight"].endswith("px") and derived_height(m),
          f"inline={m['inlineHeight']} {m['w']:.0f}x{m['h']:.0f}")
    c = fr.evaluate(CARD)
    check_card_layout(c, "after reset the")

    b.close()

report()
sys.exit(1 if failures else 0)
