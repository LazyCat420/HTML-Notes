"""Live check: the music widget's box tracks the 2D Paper Negative card 1:1,
and only the card's bottom-right #resize-grip resizes it.

The card fills its iframe: a 2:1 #screen (LCD + six utility keys), an optional
148 px #queue drawer and a 34 px #controls strip. The parent adds the 18 px
.music-drag-bar header and wraps the card in the 10 px Paper Negative border, so
the outer height is content width/2 + 52 px + 20 px border (plus 148 px while
the drawer is open), never stored. Dragging #screen is ignored; dragging
#resize-grip changes the width in continuous pixels while the height is derived.

Requires the live stack: html-notes (:8035). Run against the deployed app.
Run: .venv/bin/python scripts/music_widget_resize_check.py
"""
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.widgets.factory import render_mini_music_player
from playwright.sync_api import sync_playwright

# Live app by default; HN_HOST lets the same checks run against a local static
# server while iterating on the frontend.
HOST = os.environ.get("HN_HOST", "http://10.0.0.16:8035")
WIDGET_ID = "music-resize-check"
CHROME = 52          # 18 px drag header + 34 px card control strip
DRAWER = 148
WIDGET_HTML = render_mini_music_player(WIDGET_ID, {"autoplay": False})

results, failures = [], 0


def check(name, ok, detail=""):
    global failures
    results.append((ok, name, detail))
    if not ok:
        failures += 1


def height_matches(m, extra=0):
    border_v = max(0, m["offsetHeight"] - m["clientHeight"])
    want = round(m["clientWidth"] / 2) + CHROME + border_v + extra
    return abs(m["h"] - want) <= 2


def iframe_matches(m):
    border_v = max(0, m["offsetHeight"] - m["clientHeight"])
    return abs(m["iframeH"] - (m["h"] - m["headerH"] - border_v)) <= 2


def screen_fills(inner):
    return (abs(inner["screen"]["ratio"] - 0.5) < 0.02
            and abs(inner["screen"]["w"] - inner["frame"]["w"]) <= 1)


INJECT = """
({ id, saved, html }) => {
  document.querySelectorAll('#' + id).forEach(n => n.remove());
  try { const s = JSON.parse(localStorage.getItem('widget_sizes') || '{}');
        if (saved === null) delete s[id]; else s[id] = saved;
        localStorage.setItem('widget_sizes', JSON.stringify(s)); } catch (e) {}
  const grid = document.querySelector('#dashboard-grid');
  const tpl = document.createElement('template');
  tpl.innerHTML = html.trim();
  const el = tpl.content.firstElementChild;
  grid.appendChild(el);
  window.Alpine.initTree(el);
  if (window.WidgetResizer) { window.WidgetResizer.apply(el); window.WidgetResizer.decorate(el); }
  if (window.__masonryLayout) window.__masonryLayout();
  return true;
}
"""

MEASURE = """
(id) => {
  const el = document.getElementById(id);
  const r = el.getBoundingClientRect();
  const cs = getComputedStyle(el);
  const size = (JSON.parse(localStorage.getItem('widget_sizes') || '{}'))[id] || null;
  const ifr = el.querySelector('iframe');
  const ir = ifr ? ifr.getBoundingClientRect() : null;
  const head = el.querySelector(':scope > .widget-header.music-drag-bar');
  const hr = head ? head.getBoundingClientRect() : null;
  return {
    w: r.width, h: r.height, ratio: r.height / r.width,
    clientWidth: el.clientWidth, offsetWidth: el.offsetWidth,
    clientHeight: el.clientHeight, offsetHeight: el.offsetHeight,
    iframeH: ir ? ir.height : 0,
    headerH: hr ? hr.height : 0,
    gridColumn: el.style.gridColumn || '',
    widthStyle: el.style.width || '',
    outlineStyle: cs.outlineStyle,
    handle: !!el.querySelector(':scope > .widget-resize-handle'),
    bezelClass: el.classList.contains('is-resizing-bezel'),
    saved: size,
  };
}
"""

INNER = """
() => {
  const card = document.getElementById('card');
  const screen = document.getElementById('screen');
  const scr = document.getElementById('scr');
  const controls = document.getElementById('controls');
  const fr = card.getBoundingClientRect();
  const sr = screen.getBoundingClientRect();
  const cr = controls.getBoundingClientRect();
  return {
    frame: {w: fr.width, h: fr.height},
    screen: {x: sr.x, y: sr.y, w: sr.width, h: sr.height, ratio: sr.height / sr.width},
    controlsH: cr.height,
    loaded: !!window.walkmanPlayer && !!scr,
    hasGrip: !!document.getElementById('resize-grip'),
    auxCount: document.querySelectorAll('#screen .hs-aux').length,
    keyCount: document.querySelectorAll('#controls .hs-key').length,
    retired: !!document.querySelector('model-viewer, #mv, .hs-screen, #cornerGrip'),
  };
}
"""


def grip_center(pg, fr):
    """Viewport coordinates of the card's bottom-right #resize-grip."""
    ibox = pg.locator("#" + WIDGET_ID + " iframe").bounding_box()
    grip = fr.evaluate("""() => {
      const r = document.getElementById('resize-grip').getBoundingClientRect();
      return {x: r.x + r.width / 2, y: r.y + r.height / 2, w: r.width, h: r.height};
    }""")
    return ibox["x"] + grip["x"], ibox["y"] + grip["y"], grip


def widget_frame(pg, timeout_ms=15000):
    """The card iframe is created before its document loads, so pg.frames only
    lists it once the document starts; poll instead of reading one snapshot."""
    import time
    deadline = time.time() + timeout_ms / 1000.0
    while time.time() < deadline:
        for f in pg.frames:
            if "player.html" in (f.url or ""):
                return f
        pg.wait_for_timeout(200)
    return None


with sync_playwright() as p:
    b = p.chromium.launch()
    pg = b.new_page(viewport={"width": 1600, "height": 1000})
    pg.goto(HOST, wait_until="domcontentloaded")
    pg.wait_for_function("() => window.Alpine && window.WidgetResizer")
    pg.evaluate(INJECT, {"id": WIDGET_ID, "saved": None, "html": WIDGET_HTML})
    fr = widget_frame(pg)
    if fr is None:
        print("✗ the widget iframe never appeared")
        sys.exit(1)
    try:
        fr.wait_for_function("() => !!window.walkmanPlayer && !!document.getElementById('scr')",
                             timeout=15000)
    except Exception:
        pass
    pg.wait_for_timeout(600)
    initial = pg.evaluate(MEASURE, WIDGET_ID)
    initial_inner = fr.evaluate(INNER)
    check("default widget height is content width/2 + 52px chrome + frame borders",
          height_matches(initial),
          f"w={initial['clientWidth']:.0f} h={initial['h']:.0f} frame={initial['offsetWidth'] - initial['clientWidth']}")
    check("default card iframe height is width/2 + 34px controls",
          abs(initial_inner["frame"]["h"] - (initial_inner["frame"]["w"] / 2 + 34)) <= 2,
          f"w={initial_inner['frame']['w']:.0f} h={initial_inner['frame']['h']:.0f}")
    check("default 2:1 screen fills the card width", screen_fills(initial_inner),
          f"screen={initial_inner['screen']} frame={initial_inner['frame']}")

    # A height saved by the retired corner grip (520 px on a 732 px card, a
    # 1.4:1 stage) must be ignored: WidgetResizer.apply and the widget itself
    # both derive the height from the width now.
    pg.evaluate("""(id) => {
      const s = JSON.parse(localStorage.getItem('widget_sizes') || '{}');
      s[id] = { cols: 2, height: 520 };
      localStorage.setItem('widget_sizes', JSON.stringify(s));
      const el = document.getElementById(id);
      window.WidgetResizer.apply(el);
    }""", WIDGET_ID)
    pg.wait_for_timeout(600)

    m = pg.evaluate(MEASURE, WIDGET_ID)
    inner = fr.evaluate(INNER)
    check("a saved 520 px height is ignored (no crop from an old session)",
          height_matches(m), f"w={m['w']:.0f} h={m['h']:.0f}")
    check("drag header is 18px and the iframe gets the content-box remainder",
          abs(m["headerH"] - 18) <= 1 and iframe_matches(m),
          f"header={m['headerH']:.0f} iframe={m['iframeH']:.0f} contentH={m['clientHeight']}")
    check("no frame corner grip on the music widget", not m["handle"], str(m))
    check("no outline box while idle", m["outlineStyle"] == "none", m["outlineStyle"])
    check("card iframe exposes the 2D Paper Negative DOM",
          inner["loaded"] and inner["hasGrip"]
          and inner["auxCount"] == 6 and inner["keyCount"] == 5
          and not inner["retired"],
          str(inner))
    check("card iframe height is width/2 + 34px controls",
          abs(inner["frame"]["h"] - (inner["frame"]["w"] / 2 + 34)) <= 2,
          f"w={inner['frame']['w']:.0f} h={inner['frame']['h']:.0f}")
    check("the 2:1 screen fills the card width", screen_fills(inner),
          f"screen={inner['screen']} frame={inner['frame']}")
    check("control strip is 34px tall", abs(inner["controlsH"] - 34) <= 1,
          f"controls={inner['controlsH']:.0f}")

    # Dragging the screen (LCD face) must NOT resize the widget.
    ibox = pg.locator("#" + WIDGET_ID + " iframe").bounding_box()
    scr = inner["screen"]
    sx, sy = ibox["x"] + scr["x"] + scr["w"] / 2, ibox["y"] + scr["y"] + scr["h"] / 2
    before_screen = pg.evaluate(MEASURE, WIDGET_ID)
    pg.mouse.move(sx, sy)
    pg.mouse.down()
    for i in range(1, 9):
        pg.mouse.move(sx + i * 20, sy + i * 10)
    pg.mouse.up()
    pg.wait_for_timeout(300)
    # Clicking/dragging the screen may toggle the queue; normalise, then assert
    # the pointer drag never resized the widget.
    fr.evaluate("() => window.walkmanPlayer.closeQueue()")
    pg.wait_for_timeout(600)
    drag_on_screen = pg.evaluate(MEASURE, WIDGET_ID)
    check("dragging the screen does not resize the widget",
          drag_on_screen["w"] == before_screen["w"]
          and drag_on_screen["h"] == before_screen["h"]
          and drag_on_screen["widthStyle"] == before_screen["widthStyle"]
          and drag_on_screen["gridColumn"] == before_screen["gridColumn"]
          and drag_on_screen["saved"] == before_screen["saved"]
          and not drag_on_screen["bezelClass"],
          f"{before_screen['w']:.0f}x{before_screen['h']:.0f} -> "
          f"{drag_on_screen['w']:.0f}x{drag_on_screen['h']:.0f}")

    # Drag the bottom-right grip 40 px right: the width grows by 40 px
    # (continuous pixels, not a 376 px grid-column jump) and the height follows
    # width/2 + 52.
    gx, gy, grip = grip_center(pg, fr)
    before = pg.evaluate(MEASURE, WIDGET_ID)
    pg.mouse.move(gx, gy)
    pg.mouse.down()
    mid = None
    for i in range(1, 9):
        pg.mouse.move(gx + i * 5, gy)
        if i == 4:
            pg.wait_for_timeout(120)
            mid = pg.evaluate(MEASURE, WIDGET_ID)
    pg.mouse.up()
    pg.wait_for_timeout(600)

    check("resize-grip drag marks the widget without drawing a box",
          mid is not None and mid["bezelClass"] and mid["outlineStyle"] == "none",
          str(mid))
    check("width tracks the pointer while the drag is still active",
          mid is not None and 15 <= mid["w"] - before["w"] <= 25
          and mid["widthStyle"].endswith("px"),
          f"{before['w']:.0f} -> mid {mid['w']:.0f} ({mid['widthStyle']})" if mid else "no midpoint")
    after = pg.evaluate(MEASURE, WIDGET_ID)
    delta = after["w"] - before["w"]
    check("resize-grip drag changes width by continuous pixels, not columns",
          30 <= delta <= 50 and after["widthStyle"].endswith("px"),
          f"{before['w']:.0f} -> {after['w']:.0f} (delta {delta:.1f}, {after['widthStyle']})")
    check("height follows content width/2 + 52px + frame after the drag",
          height_matches(after),
          f"w={after['clientWidth']:.0f} h={after['h']:.0f} frame={after['offsetWidth'] - after['clientWidth']}")
    saved = after["saved"] if isinstance(after["saved"], dict) else {}
    check("only the pixel width is saved (height is derived)",
          set(saved.keys()) == {"width"} and abs(saved["width"] - after["w"]) <= 1,
          str(after["saved"]))
    inner = fr.evaluate(INNER)
    check("2:1 screen still fills the card after enlarging",
          screen_fills(inner), str(inner["screen"]))

    # A click on the grip that never moves must not resize anything.
    gx, gy, _ = grip_center(pg, fr)
    before_click = pg.evaluate(MEASURE, WIDGET_ID)
    pg.mouse.click(gx, gy)
    pg.wait_for_timeout(500)
    after_click = pg.evaluate(MEASURE, WIDGET_ID)
    check("a stationary click on the resize grip changes nothing",
          after_click["w"] == before_click["w"] and after_click["h"] == before_click["h"]
          and after_click["gridColumn"] == before_click["gridColumn"]
          and after_click["widthStyle"] == before_click["widthStyle"]
          and after_click["saved"] == before_click["saved"],
          f"{before_click['w']:.0f}x{before_click['h']:.0f} -> {after_click['w']:.0f}x{after_click['h']:.0f}")

    # The drawer adds its own 148 px band under the 2:1 screen, never squeezing it.
    fr.evaluate("() => window.walkmanPlayer.openQueue()")
    pg.wait_for_timeout(900)
    opened = pg.evaluate(MEASURE, WIDGET_ID)
    check("the drawer adds 148 px on top of content width/2 + 52px + frame",
          height_matches(opened, DRAWER),
          f"w={opened['clientWidth']:.0f} h={opened['h']:.0f} frame={opened['offsetWidth'] - opened['clientWidth']}")
    inner = fr.evaluate(INNER)
    check("2:1 screen still fills the card with the drawer open",
          screen_fills(inner), str(inner["screen"]))
    fr.evaluate("() => window.walkmanPlayer.closeQueue()")
    pg.wait_for_timeout(600)

    # Double-click the resize grip drops the saved size and inline width.
    gx, gy, _ = grip_center(pg, fr)
    pg.mouse.move(gx, gy)
    pg.mouse.dblclick(gx, gy)
    pg.wait_for_timeout(600)
    reset = pg.evaluate(MEASURE, WIDGET_ID)
    check("double-click on the resize grip resets the size",
          reset["saved"] is None and reset["gridColumn"] == ""
          and reset["widthStyle"] == ""
          and height_matches(reset),
          str(reset))

    # A legacy cols-only record must collapse to the single available phone
    # track instead of creating implicit columns.
    pg.set_viewport_size({"width": 360, "height": 800})
    pg.wait_for_timeout(200)
    pg.evaluate(INJECT, {"id": WIDGET_ID, "saved": {"cols": 3, "height": 520}, "html": WIDGET_HTML})
    pg.wait_for_timeout(700)
    legacy = pg.evaluate("""(id) => {
      const el = document.getElementById(id);
      const grid = document.querySelector('#dashboard-grid');
      const gr = grid.getBoundingClientRect();
      const r = el.getBoundingClientRect();
      const tracks = getComputedStyle(grid).gridTemplateColumns.split(' ').filter(t => parseFloat(t) > 0);
      return { computedCol: getComputedStyle(el).gridColumn, tracks: tracks.length,
               w: r.width, gridW: gr.width, overflow: r.right > gr.right + 1 };
    }""", WIDGET_ID)
    check("a legacy saved three-column span collapses on a single-track phone dashboard",
          legacy["tracks"] == 1 and legacy["computedCol"] == "span 1"
          and legacy["w"] <= legacy["gridW"] + 1 and not legacy["overflow"],
          str(legacy))

    b.close()

for ok, name, detail in results:
    print(f"  {'✓' if ok else '✗'} {name}" + (f"   [{detail}]" if not ok and detail else ""))
print(f"\n{'✗' if failures else '✓'} {len(results) - failures}/{len(results)} checks passed")
sys.exit(1 if failures else 0)
