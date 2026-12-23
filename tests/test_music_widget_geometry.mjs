// The walkman deck is a 0.300 x 0.150 m object drawn edge to edge in its
// iframe, so the widget box must stay at the device's own 2:1 aspect: height
// is DERIVED from width, never stored. A saved height (from the retired corner
// grip) made the stage taller than 2:1, which shrinks the camera's horizontal
// span below the 0.300 m body and crops the deck on both sides. These tests run
// the real musicPlayerWidget factory from widgets.js.
import { test } from "node:test";
import assert from "node:assert/strict";
import { loadFactory } from "./_music_widget_harness.mjs";

function makeEl(width) {
  const classes = new Set(["widget-container", "music-widget-root"]);
  const grid = { id: "dashboard-grid" };
  const style = {};
  style.removeProperty = k => {
    delete style[k];
    delete style[k.replace(/-([a-z])/g, (_, c) => c.toUpperCase())];
  };
  return {
    id: "music-1",
    style,
    classList: {
      add: c => classes.add(c),
      remove: c => classes.delete(c),
      contains: c => classes.has(c),
      toggle: (c, on) => (on ? classes.add(c) : classes.delete(c)),
    },
    clientWidth: width,
    getBoundingClientRect: () => ({ width, height: Math.round(width / 2) }),
    closest: sel => (sel === ".dashboard-grid" ? grid : null),
    querySelector: () => null,
    appendChild() {},
    classes,
  };
}

async function mountAt(width, { saved } = {}) {
  const { factory, window: fakeWindow, store } = loadFactory();
  fakeWindow.dispatchEvent = () => {};
  if (saved) store.set("widget_sizes", JSON.stringify(saved));
  const w = factory({ genre: "", autoplay: false });
  w.$el = makeEl(width);
  await w.init();
  w.closeStream();
  return { w, window: fakeWindow };
}

function resizerStub() {
  const saved = [];
  return {
    MIN_COLS: 1,
    MAX_COLS: 4,
    // Live 1600 px layout: 356 px columns with a 20 px gap, so two columns
    // occupy 732 px.
    metrics: () => ({ colWidth: 356, gap: 20, trackCount: 4 }),
    saveSize: (id, size) => saved.push([id, size]),
    saved,
  };
}

test("height is the width over 2 (the device's own aspect)", async () => {
  const { w } = await mountAt(732);
  assert.equal(w.walkmanBaseH, 366, "732 px wide card must be 366 px tall");
  assert.equal(w.walkmanHeight, 366);
});

test("a rect read mid entry animation does not shrink the stage", async () => {
  // The widget fades in scaled to ~0.98, so getBoundingClientRect reports ~717
  // for a 732 px card. adopt() must read the layout width (clientWidth), else
  // the stage stays 361 px tall (2.03:1) for the rest of the session.
  const { w } = await mountAt(732);
  w.$el.getBoundingClientRect = () => ({ width: 717, height: 358 });
  w.walkmanResizeListener();
  assert.equal(w.walkmanBaseH, 366, "the layout width, not the scaled rect");
});

test("a height saved by the old corner grip is ignored, not applied", async () => {
  // 520 px on a 732 px card is a 1.4:1 stage: the old behaviour, which cropped
  // the deck. The width alone decides now. WidgetResizer is present here on
  // purpose — without it the old adopt() also fell back to width/2 and this
  // assertion would pass against the buggy code.
  const { factory, window: fakeWindow } = loadFactory();
  fakeWindow.dispatchEvent = () => {};
  fakeWindow.WidgetResizer = {
    getSizes: () => ({ "music-1": { cols: 2, height: 520 } }),
  };
  const w = factory({ genre: "", autoplay: false });
  w.$el = makeEl(732);
  await w.init();
  w.closeStream();
  assert.equal(w.walkmanBaseH, 366, "stored height must NOT win over width/2");
});

test("the library drawer adds its own band under a 2:1 stage", async () => {
  const { w } = await mountAt(732);
  w.walkmanOpen = true;
  assert.equal(w.walkmanHeight, 366 + 148, "drawer band is added, the stage stays 2:1");
});

test("a width change re-derives the height", async () => {
  const { w } = await mountAt(732);
  w.$el.clientWidth = 400;
  w.$el.getBoundingClientRect = () => ({ width: 400, height: 200 });
  w.walkmanResizeListener();
  assert.equal(w.walkmanBaseH, 200);
});

test("corner grip drag changes the width in pixels and stores {width}", async () => {
  const { w, window: fakeWindow } = await mountAt(732);
  const stub = resizerStub();
  fakeWindow.WidgetResizer = stub;

  w.walkmanResize({ phase: "start", dx: 0, dy: 0 });
  assert.ok(w.$el.classes.has("is-resizing-bezel"), "drag state must be marked");

  // 50 px right on a 732 px card is exactly 782 px, not a column multiple.
  w.walkmanResize({ phase: "move", dx: 50, dy: 0 });
  assert.equal(w.$el.style.width, "782px");
  assert.equal(w.$el.style.gridColumn, "span 3");

  w.walkmanResize({ phase: "end", dx: 50, dy: 0 });
  assert.deepEqual(stub.saved.at(-1), ["music-1", { width: 782 }],
                   "only the pixel width is stored; the height follows the width");
  assert.ok(!w.$el.classes.has("is-resizing-bezel"), "drag state must be cleared");
});

test("a small drag changes the width by exactly the pointer delta", async () => {
  const { w, window: fakeWindow } = await mountAt(732);
  fakeWindow.WidgetResizer = resizerStub();
  w.walkmanResize({ phase: "start", dx: 0, dy: 0 });
  w.walkmanResize({ phase: "move", dx: -30, dy: 0 });
  assert.equal(w.$el.style.width, "702px", "no snapping to a column width");
  assert.equal(w.$el.style.gridColumn, "span 2");
});

test("vertical drag maps to width through the 2:1 aspect ratio", async () => {
  const { w, window: fakeWindow } = await mountAt(732);
  fakeWindow.WidgetResizer = resizerStub();
  w.walkmanResize({ phase: "start", dx: 0, dy: 0 });
  // 37 px down = 74 px wider on the 2:1 body.
  w.walkmanResize({ phase: "move", dx: 0, dy: 37 });
  assert.equal(w.$el.style.width, "806px");
});

test("an opposing diagonal drag keeps the first axis and never flips sign", async () => {
  const { w, window: fakeWindow } = await mountAt(732);
  fakeWindow.WidgetResizer = resizerStub();
  w.walkmanResize({ phase: "start", dx: 0, dy: 0 });
  w.walkmanResize({ phase: "move", dx: 100, dy: -20 });
  assert.equal(w.$el.style.width, "832px");
  // Unlocked, |dy * 2| (120) would now exceed dx (100) and jump to 612 px.
  w.walkmanResize({ phase: "move", dx: 100, dy: -60 });
  assert.equal(w.$el.style.width, "832px", "axis stays locked for the drag");
});

test("width is clamped to 240 px minimum and the grid's maximum track span", async () => {
  const { w, window: fakeWindow } = await mountAt(732);
  const stub = resizerStub();
  stub.metrics = () => ({ colWidth: 356, gap: 20, trackCount: 2 });
  fakeWindow.WidgetResizer = stub;
  w.walkmanResize({ phase: "start", dx: 0, dy: 0 });
  w.walkmanResize({ phase: "move", dx: 2000, dy: 0 });
  assert.equal(w.$el.style.width, "732px", "clamped to two columns (732 px)");
  assert.equal(w.$el.style.gridColumn, "span 2", "clamped to the grid's 2 tracks");
  w.walkmanResize({ phase: "move", dx: -4000, dy: 0 });
  assert.equal(w.$el.style.width, "240px", "clamped to the 240 px minimum");
  assert.equal(w.$el.style.gridColumn, "span 1", "clamped to one column");
});

test("compact and single-track grids cap drags to available tracks", async () => {
  const { w, window: fakeWindow } = await mountAt(576);
  const stub = resizerStub();
  fakeWindow.WidgetResizer = stub;
  stub.metrics = () => ({ colWidth: 280, gap: 16, trackCount: 2 });
  w.walkmanResize({ phase: "start", dx: 0, dy: 0 });
  w.walkmanResize({ phase: "move", dx: 1000, dy: 0 });
  assert.equal(w.$el.style.width, "576px", "capped to two compact tracks");
  assert.equal(w.$el.style.gridColumn, "span 2");
  w.walkmanResize({ phase: "end", dx: 1000, dy: 0, moved: true });
  stub.metrics = () => ({ colWidth: 320, gap: 0, trackCount: 1 });
  w.walkmanResize({ phase: "start", dx: 0, dy: 0 });
  w.walkmanResize({ phase: "move", dx: 1000, dy: 0 });
  assert.equal(w.$el.style.width, "320px", "single track cannot overflow the grid");
  assert.equal(w.$el.style.gridColumn, "span 1");
});

test("a click that never moved stores nothing and writes no size", async () => {
  const { w, window: fakeWindow } = await mountAt(732);
  const stub = resizerStub();
  fakeWindow.WidgetResizer = stub;
  w.walkmanResize({ phase: "start", dx: 0, dy: 0 });
  w.walkmanResize({ phase: "move", dx: 2, dy: 1 });
  w.walkmanResize({ phase: "end", dx: 2, dy: 1, moved: false });
  assert.equal(stub.saved.length, 0, "a stationary click must not save a size");
  assert.equal(w.$el.style.gridColumn, undefined, "and must not write a span");
  assert.equal(w.$el.style.width, undefined, "and must not write a width");
  assert.ok(!w.$el.classes.has("is-resizing-bezel"), "drag state cleared");
});

test("double-click reset drops the saved size and inline width", async () => {
  const { w, window: fakeWindow } = await mountAt(732);
  const stub = resizerStub();
  fakeWindow.WidgetResizer = stub;
  w.$el.style.width = "782px";
  w.$el.style.gridColumn = "span 3";
  w.walkmanResize({ phase: "reset" });
  assert.deepEqual(stub.saved.at(-1), ["music-1", null]);
  assert.equal(w.$el.style.width, undefined, "inline width removed");
  assert.equal(w.$el.style.gridColumn, undefined, "inline grid-column removed");
});

test("resize messages reach the resizer without a state push per pointer move", async () => {
  const { w } = await mountAt(732);
  let pushes = 0;
  const calls = [];
  w.pushWalkmanState = () => { pushes++; };
  const f = { contentWindow: {} };
  w.$refs = { walkman: f };
  w.walkmanResize = m => calls.push(m);
  w.onWalkmanMessage({ data: { type: "walkman", action: "resize", phase: "move", dx: 40, dy: 0 },
                       source: f.contentWindow });
  assert.equal(calls.length, 1, "the resize message must reach walkmanResize");
  assert.equal(calls[0].dx, 40);
  assert.equal(pushes, 0, "a grip drag fires at pointer rate; it must not re-push state");
});

test("a saved pixel width restores without snapping to a column width", async () => {
  const { window: fakeWindow } = loadFactory();
  fakeWindow.WidgetResizer = resizerStub();
  const el = makeEl(732);
  const handled = fakeWindow.WalkmanSize.applySaved(el, { width: 733 });
  assert.equal(handled, true, "music widget width is handled as a pixel size");
  assert.equal(el.style.width, "733px");
  assert.equal(el.style.gridColumn, "span 3", "span still covers 733 px");
});

test("legacy column-only sizes clamp to the grid's available tracks", async () => {
  const { window: fakeWindow } = loadFactory();
  const stub = resizerStub();
  stub.metrics = () => ({ colWidth: 284, gap: 20, trackCount: 1 });
  fakeWindow.WidgetResizer = stub;
  const el = makeEl(284);
  el.style.gridColumn = "span 3";
  assert.equal(fakeWindow.WalkmanSize.applySaved(el, { cols: 3, height: 520 }), true);
  assert.equal(el.style.gridColumn, "span 1", "a legacy phone span must not create implicit columns");
  assert.equal(el.style.width, undefined, "legacy height/cols must not write a pixel width");
  stub.metrics = () => ({ colWidth: 356, gap: 20, trackCount: 4 });
  assert.equal(fakeWindow.WalkmanSize.applySaved(el, { cols: 3 }), true);
  assert.equal(el.style.gridColumn, "span 3", "the saved span returns when tracks are available");
});

test("dragging out and returning to the start reconciles the final width", async () => {
  const { w, window: fakeWindow } = await mountAt(732);
  const stub = resizerStub();
  fakeWindow.WidgetResizer = stub;
  w.walkmanResize({ phase: "start", dx: 0, dy: 0 });
  w.walkmanResize({ phase: "move", dx: 340, dy: 0, moved: true });
  assert.equal(w.$el.style.width, "1072px");
  assert.equal(w.$el.style.gridColumn, "span 3");
  w.walkmanResize({ phase: "end", dx: 1, dy: 0, moved: true });
  assert.equal(w.$el.style.width, "733px", "final pixel width follows the final pointer position");
  assert.equal(w.$el.style.gridColumn, "span 3", "733 px is just past the 732 px two-column span");
  assert.deepEqual(stub.saved, [["music-1", { width: 733 }]]);
});
