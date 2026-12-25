"""Shared frame-aware geometry checks for the music widget smoke scripts."""
from tv_geometry import _js_round

CHROME = 52          # 18 px drag header + 34 px card control strip
DRAWER = 148
BORDER = 10          # Paper Negative frame border on each side

MEASURE_RESOLVE = "document.querySelector('[x-data*=\"musicPlayerWidget\"]')"

MEASURE_BASE_JS = """
  const r = el.getBoundingClientRect();
  const cs = getComputedStyle(el);
  const ifr = el.querySelector('iframe');
  const ir = ifr ? ifr.getBoundingClientRect() : null;
  const head = el.querySelector(':scope > .widget-header.music-drag-bar');
  const hr = head ? head.getBoundingClientRect() : null;
  const base = {
    w: r.width, h: r.height,
    clientWidth: el.clientWidth, offsetWidth: el.offsetWidth,
    clientHeight: el.clientHeight, offsetHeight: el.offsetHeight,
    maxH: cs.maxHeight,
    iframeH: ir ? ir.height : 0,
    headerH: hr ? hr.height : 0,
    handle: !!el.querySelector(':scope > .widget-resize-handle'),
  };
"""


def measure_widget_js(resolve=MEASURE_RESOLVE, extra="", params=""):
    """Playwright evaluate expression for the shared music widget measurement.

    ``resolve`` is the JS expression yielding the widget element; ``params`` is
    the arrow-function parameter list (empty for none). ``extra`` is
    fixture-specific JS run after the shared measurement; it may read ``el``,
    ``cs`` and ``base`` and merge diagnostic fields into ``base``.
    """
    return f"""({params}) => {{
      const el = {resolve};
      {MEASURE_BASE_JS}
      {extra}
      return base;
    }}"""


def border_h(m):
    return max(0, m["offsetWidth"] - m["clientWidth"])


def border_v(m):
    return max(0, m["offsetHeight"] - m["clientHeight"])


def border_ok(m):
    return border_h(m) == 2 * BORDER and border_v(m) == 2 * BORDER


def base_height(m):
    return _js_round(m["clientWidth"] / 2) + CHROME + border_v(m)


def height_matches(m, extra=0):
    return abs(m["h"] - (base_height(m) + extra)) <= 2


def iframe_matches(m):
    return abs(m["iframeH"] - (m["h"] - m["headerH"] - border_v(m))) <= 2


def widget_frame(pg, selector, timeout_ms=15000):
    """Resolve the content frame from the matching iframe selector, waiting
    for it to attach. Callers scope the selector to their widget."""
    import time
    deadline = time.time() + timeout_ms / 1000.0
    while time.time() < deadline:
        iframe = pg.query_selector(selector)
        if iframe is not None:
            frame = iframe.content_frame()
            if frame is not None:
                return frame
        pg.wait_for_timeout(200)
    return None
