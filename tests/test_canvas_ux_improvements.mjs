// Tests for Wave 3 (TCK-1021..1031), Wave 4 (TCK-1036), and Wave 5 (I1/I2/I3).
import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { dirname, join } from "node:path";

const here = dirname(fileURLToPath(import.meta.url));
const staticDir = join(here, "..", "app", "static");
const indexJs = readFileSync(join(staticDir, "index.js"), "utf8");
const indexHtml = readFileSync(join(staticDir, "index.html"), "utf8");
const selfHealJs = readFileSync(join(staticDir, "js", "music-self-heal.js"), "utf8");

test("teardownWidget runs destroy() at most once per node/Alpine instance (TCK-1025)", () => {
  const from = indexJs.indexOf("function teardownWidget(");
  const to = indexJs.indexOf("window.teardownWidget = teardownWidget;");
  const src = indexJs.slice(from, to);
  let calls = 0;
  const fakeData = { destroy() { calls += 1; } };
  const fakeEl = {
    querySelectorAll: () => [],
  };
  const fn = new Function("window", `${src}; return teardownWidget;`);
  const teardown = fn({ Alpine: { $data: () => fakeData } });
  teardown(fakeEl);
  teardown(fakeEl);
  assert.equal(calls, 1, "destroy() must run once even when teardownWidget fires twice");
});

test("explicit removals and canvas reset mark widgets dismissed before teardown", () => {
  const from = indexJs.indexOf("function teardownWidget(");
  const to = indexJs.indexOf("window.teardownWidget = teardownWidget;");
  const src = indexJs.slice(from, to);
  let calls = 0;
  const el = { dataset: {}, querySelectorAll: () => [] };
  const teardown = new Function("window", `${src}; return teardownWidget;`)({
    Alpine: { $data: () => ({ destroy() { calls += 1; } }) },
  });
  teardown(el, { dismiss: true });
  assert.equal(el.dataset.userDismissed, "1", "explicit removal must stop, not park, music");
  assert.equal(calls, 1);
  assert.match(indexJs, /teardownWidget\(existing, \{ dismiss: true \}\)/, "server removal marks dismissed");
  assert.match(indexJs,
    /elements\.liveCanvas\.querySelectorAll\('[^']+'\)\s*\.forEach\(w => teardownWidget\(w, \{ dismiss: true \}\)\)/,
    "clear history tears down and marks every widget before replacing the canvas");
});

test("WidgetManager scopes dismissed widgets by session, caps at 100, and supports Undo stack (TCK-1022/1029/I1)", () => {
  const from = indexJs.indexOf("window.WidgetManager = {");
  const to = indexJs.indexOf("// ─── LEGO: WIDGET LAYOUT", from);
  const src = indexJs.slice(from, to);
  const store = new Map();
  const localStorageMock = {
    getItem: k => store.get(k) ?? null,
    setItem: (k, v) => store.set(k, String(v)),
  };
  const windowMock = { HN: { getSessionId: () => "sess-alpha" } };
  const docMock = { getElementById: () => null, querySelector: () => null };
  const fn = new Function("window", "localStorage", "document", "teardownWidget", "fetch", `${src}; return window.WidgetManager;`);
  const wm = fn(windowMock, localStorageMock, docMock, () => {}, null);

  for (let i = 0; i < 110; i++) {
    wm.dismiss({
      id: `w-${i}`,
      dataset: {},
      classList: { contains: () => false, remove() {}, add() {} },
      getAttribute: a => (a === "data-widget-title" ? `Title ${i}` : "note"),
      outerHTML: `<div id="w-${i}"></div>`,
      closest: () => null,
      addEventListener() {},
      removeEventListener() {},
      querySelector: () => null,
      querySelectorAll: () => [],
      remove() {},
    }, { skipServer: true });
  }
  assert.equal(wm.getDismissed().length, 100, "dismissed list must cap at 100 entries per session");
  assert.equal(wm.isDismissed("w-109"), true);
  assert.equal(wm.isDismissed("w-0"), false);
  assert.equal(wm.closedStack.length, 10, "closedStack must retain at most 10 entries");
  assert.equal(store.has("dismissed_widgets:sess-alpha"), true);

  windowMock.HN.getSessionId = () => "sess-beta";
  assert.equal(wm.isDismissed("w-109"), false, "session isolation must keep sess-beta clean");
});

test("reconcileCanvas skips dismissed widget ids so SSE frames never resurrect closed cards", () => {
  const start = indexJs.indexOf("function reconcileCanvas(container, rawHtml");
  const end = indexJs.indexOf("newWidgets.forEach(newWidget => {", start);
  assert.ok(start > 0 && end > start);
  const loopHead = indexJs.slice(end, end + 260);
  assert.match(loopHead, /WidgetManager\.isDismissed\(id\)\)\s*return;/);
});

test("Clear History stops turns, closes EventSource, and clears snapshots (TCK-1023)", () => {
  const start = indexJs.indexOf("// Clear history listener");
  const end = indexJs.indexOf("widget_order", start);
  const block = end > start ? indexJs.slice(start, end) : indexJs.slice(start, start + 2200);
  assert.match(block, /stopEverything\(\);/);
  assert.match(block, /closeEventStream\(\);/);
  assert.match(block, /widgetSourceSnapshots\.clear\(\);/);
  assert.match(block, /lastRenderedComponentHtml = "";/);
  assert.match(block, /openEventStream\(\);/);
});

test("component handler no longer fights top-scroll with scrollToBottom (TCK-1024)", () => {
  const s = indexJs.indexOf('} else if (data.type === "component") {');
  const e = indexJs.indexOf('} else if (data.type === "tool_call") {', s);
  const compBranch = indexJs.slice(s, e);
  assert.ok(!compBranch.includes("scrollToBottom()"), "component branch must not call scrollToBottom()");
});

test("self-heal matches server mini_music_player widgets and ignores id substrings (TCK-1021, claude R1-F1)", () => {
  const s = indexJs.indexOf("// ─── POST-PROCESS WIDGET CONSOLE / CONTROLS");
  const loopStart = indexJs.indexOf("widgets.forEach(origWidget => {", s);
  const e = indexJs.indexOf("// 3. Self-heal youtube player widgets", loopStart);
  const loopBody = indexJs.slice(loopStart + "widgets.forEach(origWidget => {".length, e);
  assert.ok(!loopBody.includes("id.includes('player')"), "must not guess music widget from 'player' in id");
  assert.ok(!loopBody.includes("id.includes('clock')"), "must not guess clock from id substring");
  assert.ok(!loopBody.includes("id.includes('video')"), "must not guess youtube from id substring");

  let replacedWith = null;
  const attrs = new Map([
    ["data-widget-type", "mini_music_player"],
    ["data-widget-title", "Walkman"],
    ["data-hn-config", '{"term":"jazz","kind":"genre"}'],
  ]);
  const brokenMusicNode = {
    id: "music-1",
    className: "widget-container is-entering crt-on",
    children: [],
    parentNode: { replaceChild(next) { replacedWith = next; } },
    hasAttribute: k => attrs.has(k),
    getAttribute: k => attrs.get(k) ?? null,
    querySelector: () => null,
    querySelectorAll: () => [],
  };
  const created = {
    id: "",
    className: "",
    _attrs: new Map(),
    innerHTML: "",
    hasAttribute(k) { return this._attrs.has(k); },
    getAttribute(k) { return this._attrs.get(k) ?? null; },
    setAttribute(k, v) { this._attrs.set(k, String(v)); },
  };
  const realSelfHeal = new Function(`${selfHealJs}\nreturn MusicSelfHeal;`)();
  const runSelfHeal = new Function(
    "origWidget", "document", "MusicSelfHeal",
    loopBody,
  );
  runSelfHeal(
    brokenMusicNode,
    { createElement: () => created },
    realSelfHeal,
  );
  assert.ok(replacedWith !== null, "broken mini_music_player node must be rebuilt");
  assert.equal(replacedWith.getAttribute("data-widget-type"), "mini_music_player");
  assert.match(replacedWith.getAttribute("x-data"), /^musicPlayerWidget\(/);
  assert.doesNotMatch(replacedWith.className, /\b(?:is-entering|crt-on)\b/,
    "replacement must not inherit animation classes whose cleanup stayed on the old node");
  for (const cls of ["flex", "flex-col", "overflow-hidden"]) {
    assert.match(replacedWith.className, new RegExp(`\\b${cls}\\b`),
      `rebuilt music card must include ${cls}`);
  }
  assert.match(indexHtml, /settleTries < 20/, "masonry's settle polling must be bounded");
});

test("runChatTurn cleans data-provisional in finally, distinguishes dropped streams, and attaches Retry (TCK-1027/I3)", () => {
  const s = indexJs.indexOf("async function runChatTurn(text, controller");
  const e = indexJs.indexOf("function hideLogWhenIdle()", s);
  assert.ok(s > 0 && e > s, "runChatTurn slice markers must exist");
  const src = indexJs.slice(s, e);
  assert.match(src, /let sawDoneEvent = false;/);
  assert.match(src, /Connection lost before response finished\./);
  assert.match(src, /finally\s*\{[\s\S]*?removeAttribute\(['"]data-provisional['"]\)/);
  assert.match(src, /renderError\("Connection lost before response finished\.", \{ retryText: text, retryOpts: turnOpts \}\)/);
  assert.match(indexJs, /retryBtn\.className = ['"]turn-retry-btn['"]/);
});

test("CanvasToolbar filters by query and type pill, manages Closed tray, and vendored static libs exist", () => {
  const from = indexJs.indexOf("window.CanvasToolbar = (function () {");
  const to = indexJs.indexOf("window.CanvasToolbar.init();", from);
  const src = indexJs.slice(from, to);

  function makeEl(tag, attrs = {}) {
    const classes = new Set((attrs.className || "").split(/\s+/).filter(Boolean));
    const listeners = {};
    const children = [];
    const el = {
      tagName: tag.toUpperCase(),
      dataset: {},
      attributes: new Map(Object.entries(attrs)),
      children,
      hidden: false,
      value: attrs.value || "",
      textContent: attrs.textContent || "",
      classList: {
        toggle: (c, force) => {
          if (force === undefined) { classes.has(c) ? classes.delete(c) : classes.add(c); return classes.has(c); }
          force ? classes.add(c) : classes.delete(c);
          return force;
        },
        contains: c => classes.has(c),
      },
      set className(v) { classes.clear(); String(v).split(/\s+/).filter(Boolean).forEach(c => classes.add(c)); },
      get className() { return Array.from(classes).join(" "); },
      getAttribute: k => el.attributes.get(k) ?? null,
      setAttribute: (k, v) => el.attributes.set(k, String(v)),
      hasAttribute: k => el.attributes.has(k),
      appendChild: c => { children.push(c); return c; },
      append: (...cs) => children.push(...cs),
      addEventListener: (ev, fn) => { (listeners[ev] ||= []).push(fn); },
      dispatch: (ev, eObj = {}) => (listeners[ev] || []).forEach(fn => fn({ target: el, stopPropagation() {}, preventDefault() {}, ...eObj })),
      contains: target => target === el || children.some(c => c === target || c.contains?.(target)),
      focus: () => { docMock.activeElement = el; },
      blur: () => { if (docMock.activeElement === el) docMock.activeElement = null; },
    };
    return el;
  }

  const card1 = makeEl("div", { "data-widget-type": "clock", "data-widget-title": "World Clock", textContent: "12:00 UTC" });
  const card2 = makeEl("div", { "data-widget-type": "stock_card", "data-widget-title": "NVDA Quote", textContent: "NVDA 140.00" });
  const grid = { querySelectorAll: () => [card1, card2] };
  const byId = {
    "canvas-toolbar": makeEl("div"),
    "canvas-search-input": makeEl("input"),
    "canvas-search-clear": makeEl("button"),
    "canvas-type-pills": makeEl("div"),
    "canvas-closed-btn": makeEl("button"),
    "closed-widgets-popover": makeEl("div"),
  };
  const docListeners = {};
  let restoredId = null;
  const windowMock = {
    WidgetManager: { closedStack: [{ id: "w-old", title: "Old Note", widget_type: "note" }], restore: id => { restoredId = id; } },
  };
  const docMock = {
    activeElement: null,
    getElementById: id => byId[id] || null,
    querySelector: sel => (sel === "#dashboard-grid" ? grid : null),
    createElement: tag => makeEl(tag),
    addEventListener: (ev, fn) => { (docListeners[ev] ||= []).push(fn); },
  };
  const fn = new Function("window", "document", "requestAnimationFrame", `${src}; return window.CanvasToolbar;`);
  const toolbar = fn(windowMock, docMock, cb => cb());
  toolbar.init();

  assert.equal(byId["canvas-toolbar"].hidden, false);
  assert.equal(byId["canvas-closed-btn"].textContent, "Closed (1)");
  toolbar.setQuery("nvda");
  assert.equal(card1.classList.contains("is-filtered-out"), true);
  assert.equal(card2.classList.contains("is-filtered-out"), false);
  toolbar.setQuery("");
  toolbar.setType("clock");
  assert.equal(card1.classList.contains("is-filtered-out"), false);
  assert.equal(card2.classList.contains("is-filtered-out"), true);

  byId["canvas-closed-btn"].dispatch("click");
  assert.equal(byId["closed-widgets-popover"].hidden, false);
  const restoreBtn = byId["closed-widgets-popover"].children[0].children[1];
  restoreBtn.dispatch("click");
  assert.equal(restoredId, "w-old");

  assert.ok(!indexHtml.includes("cdn.jsdelivr.net"), "external JS CDNs must be vendored (TCK-1036)");
  assert.match(indexHtml, /src="lib\/marked\.min\.js"/);
  assert.match(indexHtml, /src="lib\/chart\.umd\.min\.js"/);
  assert.match(indexHtml, /defer src="lib\/alpine\.min\.js"/);
});

test("keyboard data-ask handler enforces link/music/input guards (claude R1-F5)", () => {
  const from = indexJs.indexOf('canvas.addEventListener("keydown", (e) => {');
  const to = indexJs.indexOf("window.addEventListener(\"message\"", from);
  const keyBlock = indexJs.slice(from, to);
  let handler = null;
  const asks = [];
  const canvasMock = {
    contains: () => true,
    addEventListener: (ev, fn) => { if (ev === "keydown") handler = fn; },
  };
  const run = new Function("canvas", "window", "HN", keyBlock);
  const hnMock = { ask: (t, o) => asks.push([t, o]) };
  run(canvasMock, { HN: hnMock }, hnMock);
  assert.equal(typeof handler, "function");

  const askEl = { getAttribute: () => "Drill down", hasAttribute: () => false };
  // Link target must NOT trigger HN.ask unless inside .hn-ask-chip
  handler({
    key: "Enter",
    preventDefault() { throw new Error("should not preventDefault on a[href]"); },
    stopPropagation() {},
    target: { closest: s => (s === "a[href]" ? {} : s === "[data-ask]" ? askEl : null), matches: () => false },
  });
  assert.equal(asks.length, 0);

  // Input control inside [data-ask] must NOT trigger HN.ask on Space
  handler({
    key: " ",
    preventDefault() { throw new Error("should not hijack input Space"); },
    stopPropagation() {},
    target: { closest: s => (s === "[data-ask]" ? askEl : null), matches: s => s.includes("input") },
  });
  assert.equal(asks.length, 0);

  // Focusable [data-ask] non-link/non-input element MUST trigger HN.ask
  let prevented = false;
  handler({
    key: "Enter",
    preventDefault() { prevented = true; },
    stopPropagation() {},
    target: { closest: s => (s === "[data-ask]" ? askEl : null), matches: () => false },
  });
  assert.equal(prevented, true);
  assert.deepEqual(asks, [["Drill down", { keepFocus: false }]]);
});

test("dismiss migrates legacy storage, merges on empty server stack, clears pre-turn ids, and !res.ok has Retry", () => {
  const from = indexJs.indexOf("window.WidgetManager = {");
  const to = indexJs.indexOf("// ─── LEGO: WIDGET LAYOUT", from);
  const src = indexJs.slice(from, to);
  const store = new Map([["dismissed_widgets", JSON.stringify(["legacy-card-1"])]]);
  const localStorageMock = {
    getItem: k => store.get(k) ?? null,
    setItem: (k, v) => store.set(k, String(v)),
    removeItem: k => store.delete(k),
  };
  const windowMock = { HN: { getSessionId: () => "sess-mig" } };
  const docMock = { getElementById: () => null, querySelector: () => null };
  const fn = new Function("window", "localStorage", "document", "teardownWidget", "fetch", `${src}; return window.WidgetManager;`);
  const wm = fn(windowMock, localStorageMock, docMock, () => {}, null);

  assert.equal(wm.isDismissed("legacy-card-1"), true, "legacy dismissed_widgets must migrate");
  assert.equal(store.has("dismissed_widgets"), false, "legacy dismissed_widgets key must be removed");

  wm._dismissedTimes["pre-turn-id"] = 1000;
  wm._dismissedTimes["mid-turn-id"] = 3000;
  wm._saveDismissed(["pre-turn-id", "mid-turn-id"]);
  assert.equal(wm.unDismissIfBefore("pre-turn-id", 2000), true);
  assert.equal(wm.isDismissed("pre-turn-id"), false);
  assert.equal(wm.unDismissIfBefore("mid-turn-id", 2000), false);
  assert.equal(wm.isDismissed("mid-turn-id"), true);

  assert.match(indexJs, /if\s*\(!res\.ok\)\s*\{[\s\S]*?retryText:\s*text,\s*retryOpts:\s*turnOpts/);
  assert.match(indexJs, /addEventListener\("keydown",[\s\S]*?e\.target\.closest\?\.\("a\[href\]"\)[\s\S]*?e\.target\.matches\?\.\("input, textarea, select, button"\)/);
});

test("fast Undo awaits in-flight dismiss before POST restore and keeps closedStack clean (claude R3-F5)", async () => {
  const from = indexJs.indexOf("window.WidgetManager = {");
  const to = indexJs.indexOf("// ─── LEGO: WIDGET LAYOUT", from);
  const src = indexJs.slice(from, to);
  const store = new Map();
  const localStorageMock = {
    getItem: k => store.get(k) ?? null,
    setItem: (k, v) => store.set(k, String(v)),
    removeItem: k => store.delete(k),
  };
  let releaseDismiss = null;
  const calls = [];
  const fetchMock = (url) => {
    calls.push(url);
    if (url.endsWith("/canvas/dismiss")) {
      return new Promise(resolve => {
        releaseDismiss = () => resolve({
          ok: true,
          json: async () => ({
            ok: true,
            removed: true,
            version: 2,
            closed: [{ id: "race-w1", title: "Race Card", widget_type: "note" }],
          }),
        });
      });
    }
    return Promise.resolve({
      ok: true,
      json: async () => ({ ok: true, restored_id: "race-w1", content: '<div id="race-w1"></div>', version: 3, closed: [] }),
    });
  };
  const painted = [];
  const windowMock = {
    HN: {
      getSessionId: () => "sess-race",
      paintCanvas: (html, ver) => painted.push([html, ver]),
    },
  };
  const docMock = { getElementById: () => null, querySelector: () => null };
  const fn = new Function("window", "localStorage", "document", "teardownWidget", "fetch", `${src}; return window.WidgetManager;`);
  const wm = fn(windowMock, localStorageMock, docMock, () => {}, fetchMock);

  wm.dismiss({
    id: "race-w1",
    dataset: {},
    classList: { contains: () => false, remove() {}, add() {} },
    getAttribute: a => (a === "data-widget-title" ? "Race Card" : "note"),
    outerHTML: '<div id="race-w1"></div>',
    closest: () => null,
    addEventListener() {},
    removeEventListener() {},
    querySelector: () => null,
    querySelectorAll: () => [],
    remove() {},
  });
  const restorePromise = wm.restore("race-w1");
  // Restore must NOT issue /canvas/restore while /canvas/dismiss is still in flight
  assert.equal(calls.filter(u => u.endsWith("/canvas/restore")).length, 0);
  releaseDismiss();
  const ok = await restorePromise;
  assert.equal(ok, true);
  assert.deepEqual(calls, ["/api/session/sess-race/canvas/dismiss", "/api/session/sess-race/canvas/restore"]);
  assert.equal(wm.closedStack.length, 0);
  assert.equal(wm.isDismissed("race-w1"), false);
  assert.equal(painted.length, 1);
});

test("renderContent force repaints identical HTML while honoring the version guard (claude R1-F1)", () => {
  const from = indexJs.indexOf("function renderContent(");
  const to = indexJs.indexOf("// ─── HISTORY & PERSISTENCE LOGIC", from);
  assert.ok(from > 0 && to > from, "could not extract renderContent source");
  const src = indexJs.slice(from, to);
  const reconciled = [];
  const fn = new Function(
    "reconcileCanvas", "elements", "canvasVersion", "canvasVersionPainted",
    "lastRenderedComponentHtml", `${src}; return renderContent;`,
  );
  const renderContent = fn(
    (container, html, opts) => { reconciled.push([container, html, opts]); return true; },
    { liveCanvas: "live-canvas" },
    5,
    5,
    null,
  );
  const html = '<div id="same-widget">same</div>';
  assert.equal(renderContent("", html, 5), true);
  assert.equal(renderContent("", html, 5), false, "identical HTML without force must skip reconciliation");
  assert.equal(reconciled.length, 1);
  assert.equal(renderContent("", html, 5, { force: true }), true,
    "identical HTML with force must reconcile again");
  assert.equal(reconciled.length, 2);
  assert.equal(reconciled[1][0], "live-canvas");
  assert.equal(reconciled[1][1], html);
  assert.deepEqual(reconciled[1][2], { force: true });
  const stale = [];
  assert.equal(renderContent("", html, 4, { force: true, onStale: info => stale.push(info) }), false,
    "force must not bypass the monotonic version guard");
  assert.equal(stale.length, 1, "a rejected older version must notify restore");
  assert.equal(stale[0].versionOnly, false, "a painted canvas is not version-only");
  assert.equal(reconciled.length, 2);
});

test("immediate Undo forces a missing restored widget and falls back when paint returns false (claude R1-F1)", async () => {
  const from = indexJs.indexOf("window.WidgetManager = {");
  const to = indexJs.indexOf("// ─── LEGO: WIDGET LAYOUT", from);
  const src = indexJs.slice(from, to);
  const store = new Map();
  const localStorageMock = {
    getItem: k => store.get(k) ?? null,
    setItem: (k, v) => store.set(k, String(v)),
    removeItem: k => store.delete(k),
  };
  const sameHtml = '<div id="undo-w1" data-widget-type="note">Same Card</div>';
  const paintCalls = [];
  const reconciled = [];
  const windowMock = {
    HN: {
      getSessionId: () => "sess-undo",
      paintCanvas: (html, ver, opts) => {
        paintCalls.push([html, ver, opts]);
        return false;
      },
      reconcileCanvasHtml: html => reconciled.push(html),
    },
  };
  const staleClasses = new Set();
  let nodePresent = true;
  const stale = {
    id: "undo-w1",
    dataset: {},
    classList: {
      contains: c => staleClasses.has(c),
      add: c => staleClasses.add(c),
      remove: c => staleClasses.delete(c),
    },
    getAttribute: a => (a === "data-widget-title" ? "Same Card" : "note"),
    outerHTML: sameHtml,
    closest: () => null,
    addEventListener() {},
    removeEventListener() {},
    querySelector: () => null,
    querySelectorAll: () => [],
    remove() { nodePresent = false; },
  };
  const grid = { innerHTML: '<div id="keep"></div>' };
  const liveCanvas = {};
  const docMock = {
    getElementById: id => {
      if (id === "undo-w1") return nodePresent ? stale : null;
      if (id === "live-canvas") return liveCanvas;
      return null;
    },
    querySelector: sel => (sel === "#dashboard-grid" ? grid : null),
  };
  const fetchMock = url => Promise.resolve({
    ok: true,
    json: async () => url.endsWith("/canvas/dismiss")
      ? { ok: true, removed: true, version: 2, closed: [{ id: "undo-w1", title: "Same Card", widget_type: "note" }] }
      : { ok: true, restored_id: "undo-w1", content: sameHtml, version: 3, closed: [] },
  });
  const fn = new Function("window", "localStorage", "document", "teardownWidget", "fetch", `${src}; return window.WidgetManager;`);
  const wm = fn(windowMock, localStorageMock, docMock, () => {}, fetchMock);

  wm.dismiss(stale);
  assert.equal(staleClasses.has("crt-off"), true, "dismiss should stage the closing node");
  const ok = await wm.restore("undo-w1");
  assert.equal(ok, true);
  assert.equal(paintCalls.length, 1);
  assert.equal(paintCalls[0][0], sameHtml);
  assert.equal(paintCalls[0][2].force, true,
    "restore must force reconciliation after removing the stale close node");
  assert.equal(typeof paintCalls[0][2].onStale, "function",
    "restore must pass a stale-version callback");
  assert.equal(reconciled.length, 1, "a false paint result must run the local entry.html fallback");
  assert.match(reconciled[0], /id="undo-w1"/);

  // A dismissal can advance the version without painting; a stale restore must
  // still reconcile A while preserving B's newer dismissal and closed stack.
  reconciled.length = 0;
  paintCalls.length = 0;
  nodePresent = false;
  const newerClosed = { id: "newer-b", title: "B", widget_type: "note", html: "<div id=newer-b></div>" };
  wm.closedStack.push({ id: "undo-w1", title: "Same Card", widget_type: "note", html: sameHtml });
  wm.closedStack.unshift(newerClosed);
  windowMock.HN.paintCanvas = (html, ver, opts) => {
    paintCalls.push([html, ver, opts]);
    opts.onStale({ versionOnly: true, paintedVersion: 2 });
    return false;
  };
  const ok2 = await wm.restore("undo-w1");
  assert.equal(ok2, true);
  assert.equal(typeof paintCalls[0][2].onStale, "function", "restore must supply stale notification");
  assert.equal(reconciled.length, 1, "a dismissal-only version advance must reconcile the restored widget");
  assert.match(reconciled[0], /id="undo-w1"/);
  assert.ok(wm.closedStack.some(x => x.id === "newer-b"), "a newer dismissal must stay in the closed stack");

  // A stale snapshot rejected because a newer canvas was painted must skip.
  reconciled.length = 0;
  paintCalls.length = 0;
  wm.closedStack.unshift({ id: "undo-w1", title: "Same Card", widget_type: "note", html: sameHtml });
  windowMock.HN.paintCanvas = (html, ver, opts) => {
    paintCalls.push([html, ver, opts]);
    opts.onStale({ versionOnly: false });
    return false;
  };
  assert.equal(await wm.restore("undo-w1"), true);
  assert.equal(reconciled.length, 0, "a painted newer canvas must not trigger local fallback");

  // Even a version-only advance must not let an older restore overwrite a
  // canvas painted after the restore was committed.
  reconciled.length = 0;
  paintCalls.length = 0;
  wm.closedStack.unshift({ id: "undo-w1", title: "Same Card", widget_type: "note", html: sameHtml });
  windowMock.HN.paintCanvas = (html, ver, opts) => {
    paintCalls.push([html, ver, opts]);
    opts.onStale({ versionOnly: true, paintedVersion: 6 });
    return false;
  };
  assert.equal(await wm.restore("undo-w1"), true);
  assert.equal(reconciled.length, 0, "an older restore must not erase a newer painted widget");
});

test("overlapping restores exclude requested targets from older closed lists (claude R4-F2)", async () => {
  const from = indexJs.indexOf("window.WidgetManager = {");
  const to = indexJs.indexOf("// ─── LEGO: WIDGET LAYOUT", from);
  const src = indexJs.slice(from, to);
  const replies = {};
  const fetchMock = (url, opts) => new Promise(resolve => {
    const id = JSON.parse(opts.body).widget_id;
    replies[id] = resolve;
  });
  const store = new Map();
  const localStorageMock = {
    getItem: k => store.get(k) ?? null,
    setItem: (k, v) => store.set(k, String(v)),
    removeItem: k => store.delete(k),
  };
  const windowMock = {
    HN: {
      getSessionId: () => "sess-overlap",
      paintCanvas: () => true,
      reconcileCanvasHtml: () => true,
    },
    CanvasToolbar: { refresh() {} },
  };
  const docMock = {
    getElementById: () => null,
    querySelector: () => null,
  };
  const fn = new Function("window", "localStorage", "document", "teardownWidget", "fetch", `${src}; return window.WidgetManager;`);
  const wm = fn(windowMock, localStorageMock, docMock, () => {}, fetchMock);
  const item = id => ({ id, title: id, widget_type: "note", html: `<div id="${id}"></div>` });
  wm.closedStack = [item("a"), item("b"), item("c")];
  const restoreA = wm.restore("a");
  const restoreB = wm.restore("b");
  replies.a({ ok: true, json: async () => ({ restored_id: "a", content: item("a").html, version: 3, closed: [item("b"), item("c")] }) });
  await restoreA;
  assert.deepEqual(wm.closedStack.map(x => x.id), ["c"], "A reply must not resurrect pending restore B");
  replies.b({ ok: true, json: async () => ({ restored_id: "b", content: item("b").html, version: 4, closed: [item("c")] }) });
  await restoreB;
  assert.deepEqual(wm.closedStack.map(x => x.id), ["c"], "B reply must not list a restored widget as closed");

  // A delayed restore answer must not push newer local dismissals out of a full stack.
  wm.closedStack = Array.from({ length: 10 }, (_, i) => item(`old${i}`));
  const restoreOld = wm.restore("old0");
  wm.closedStack = [item("newB"), item("newC"), ...wm.closedStack];
  replies.old0({
    ok: true,
    json: async () => ({
      restored_id: "old0",
      content: item("old0").html,
      version: 5,
      closed: Array.from({ length: 9 }, (_, i) => item(`old${i + 1}`)),
    }),
  });
  await restoreOld;
  const mergedIds = wm.closedStack.map(x => x.id);
  assert.deepEqual(mergedIds.slice(0, 2), ["newB", "newC"],
    "newer local dismissals must stay ahead of older server entries");
  assert.equal(mergedIds.length, 10);
  assert.ok(mergedIds.includes("newB") && mergedIds.includes("newC"));
  assert.ok(!mergedIds.includes("old9"), "the oldest entry must be trimmed first");
});

test("reverse-order restore replies cannot overwrite a newer reconciled snapshot (R1-F1/F4)", async () => {
  const renderSrc = indexJs.slice(
    indexJs.indexOf("function renderContent("),
    indexJs.indexOf("// ─── HISTORY & PERSISTENCE LOGIC"),
  );
  const paintSrc = indexJs.slice(
    indexJs.indexOf("window.HN.paintCanvas = function"),
    indexJs.indexOf("// Re-pull ONE live widget"),
  );
  const reconcileSrc = indexJs.slice(
    indexJs.indexOf("window.HN.reconcileCanvasHtml = function"),
    indexJs.indexOf("window.HN.openEventStream = openEventStream;"),
  );
  const wmSrc = indexJs.slice(
    indexJs.indexOf("window.WidgetManager = {"),
    indexJs.indexOf("// ─── LEGO: WIDGET LAYOUT"),
  );
  assert.ok(renderSrc && paintSrc && reconcileSrc && wmSrc, "could not extract restore sources");
  const state = { html: "", reconciled: [] };
  const replies = {};
  const fetchMock = (url, opts) => new Promise(resolve => {
    replies[JSON.parse(opts.body).widget_id] = resolve;
  });
  const store = new Map();
  const localStorageMock = {
    getItem: k => store.get(k) ?? null,
    setItem: (k, v) => store.set(k, String(v)),
    removeItem: k => store.delete(k),
  };
  const windowMock = {
    HN: { getSessionId: () => "sess-restore" },
    CanvasToolbar: { refresh() {} },
  };
  const docMock = { getElementById: () => null, querySelector: () => null };
  const build = new Function(
    "window", "localStorage", "document", "teardownWidget", "fetch", "state",
    `let canvasVersion = 5, canvasVersionPainted = 2, lastRenderedComponentHtml = null;
     const elements = { liveCanvas: {} };
     function reconcileCanvas(container, html) { state.html = html; state.reconciled.push(html); return true; }
     function renderDynamicComponents() {}
     ${renderSrc}
     ${paintSrc}
     ${reconcileSrc}
     ${wmSrc}
     return window.WidgetManager;`,
  );
  const wm = build(windowMock, localStorageMock, docMock, () => {}, fetchMock, state);
  const item = id => ({ id, title: id, widget_type: "note", html: `<div id="${id}"></div>` });
  wm.closedStack = [item("a"), item("b")];
  const restoreA = wm.restore("a");
  const restoreB = wm.restore("b");
  replies.b({
    ok: true,
    json: async () => ({ restored_id: "b", content: '<div id="dashboard-grid"><div id="b"></div></div>', version: 4, closed: [] }),
  });
  await restoreB;
  replies.a({
    ok: true,
    json: async () => ({ restored_id: "a", content: '<div id="dashboard-grid"><div id="a"></div></div>', version: 3, closed: [] }),
  });
  await restoreA;
  assert.equal(state.reconciled.length, 1, "the older restore reply must not reconcile again");
  assert.match(state.html, /id="b"/, "the newer reconciled snapshot must survive");
  assert.doesNotMatch(state.html, /id="a"/, "the older reply must not resurrect its card");
});
