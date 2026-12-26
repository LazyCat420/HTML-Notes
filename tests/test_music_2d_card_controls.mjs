// Tests for 2D Paper Negative music card close/teardown, TV card release,
// bfcache suspend/restore, retired 3D assets, masonry coalescing and density.
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { test } from "node:test";
import { fileURLToPath } from "node:url";
import vm from "node:vm";

const here = dirname(fileURLToPath(import.meta.url));
const rootDir = join(here, "..");
const staticDir = join(rootDir, "app", "static");
const read = (...parts) => readFileSync(join(staticDir, ...parts), "utf8");

const walkmanHtml = read("walkman", "player.html");
const crtHtml = read("crt", "player.html");
const indexJs = read("index.js");
const indexHtml = read("index.html");
const indexCss = read("index.css");

function cssRules(css) {
  const clean = css.replace(/\/\*[\s\S]*?\*\//g, "");
  const rules = [];
  const re = /([^{}]+)\{([^{}]*)\}/g;
  let m;
  while ((m = re.exec(clean))) rules.push({ sel: m[1].trim(), body: m[2] });
  return rules;
}

function extractKeyframes(css, name) {
  const clean = css.replace(/\/\*[\s\S]*?\*\//g, "");
  const marker = `@keyframes ${name}`;
  const at = clean.indexOf(marker);
  if (at < 0) return null;
  const open = clean.indexOf("{", at);
  let depth = 0;
  for (let i = open; i < clean.length; i++) {
    if (clean[i] === "{") depth++;
    else if (clean[i] === "}") {
      depth--;
      if (depth === 0) return clean.slice(open + 1, i);
    }
  }
  return null;
}

function durationMs(shorthand) {
  const m = shorthand.match(/(\d*\.?\d+)(ms|s)\b/);
  if (!m) return NaN;
  return m[2] === "ms" ? Number(m[1]) : Number(m[1]) * 1000;
}

function extractObject(source, marker) {
  const start = source.indexOf(marker);
  assert.ok(start >= 0, `${marker} must exist`);
  const open = source.indexOf("{", start);
  let depth = 0;
  let quote = null;
  for (let i = open; i < source.length; i++) {
    const ch = source[i];
    if (quote) {
      if (ch === "\\") { i++; continue; }
      if (ch === quote) quote = null;
      continue;
    }
    if (ch === "'" || ch === '"' || ch === "`") { quote = ch; continue; }
    if (ch === "/" && source[i + 1] === "/") { i = source.indexOf("\n", i); if (i < 0) break; continue; }
    if (ch === "/" && source[i + 1] === "*") { i = source.indexOf("*/", i + 2) + 1; if (i <= 0) break; continue; }
    if (ch === "{") depth++;
    else if (ch === "}") {
      depth--;
      if (depth === 0) return source.slice(start, i + 1);
    }
  }
  throw new Error(`unbalanced object after ${marker}`);
}

// ─── Fast close: WidgetManager.dismiss + media CSS + teardown release ───────

function loadWidgetManager() {
  const helper = extractObject(indexJs, "function scheduleMasonry()");
  const source = extractObject(indexJs, "window.WidgetManager =");
  const scheduled = [];
  const cleared = new Set();
  let nextTimer = 1;
  const teardownCalls = [];
  const layoutSchedules = [];
  const syncLayouts = [];
  const context = {
    localStorage: { getItem: () => null, setItem() {}, removeItem() {} },
    document: { getElementById: () => null, querySelector: () => null, createElement: () => ({}) },
    fetch: () => Promise.resolve({ ok: false, json: async () => ({}) }),
    teardownWidget: el => { teardownCalls.push(el); },
    setTimeout: (fn, ms) => { const id = nextTimer++; scheduled.push({ id, fn, ms }); return id; },
    clearTimeout: id => { cleared.add(id); },
    requestAnimationFrame: fn => { fn(); return 1; },
    console, Date, JSON, Array, Map, Set, Promise, Object, String, Number, Math,
  };
  context.window = context;
  context.__scheduleMasonryLayout = () => layoutSchedules.push(1);
  context.__masonryLayout = () => syncLayouts.push(1);
  vm.runInNewContext(`${helper}\n${source}`, context);
  return { manager: context.window.WidgetManager, scheduled, cleared, teardownCalls, layoutSchedules, syncLayouts };
}

function fakeWidget(extraClasses = []) {
  const classes = new Set(["widget-container", ...extraClasses]);
  const listeners = new Map();
  let removed = 0;
  let removeListenerCalls = 0;
  const el = {
    id: "w-1",
    dataset: {},
    outerHTML: "<div></div>",
    classList: {
      contains: c => classes.has(c),
      add: c => classes.add(c),
      remove: c => classes.delete(c),
      toggle: (c, on) => (on ? classes.add(c) : classes.delete(c)),
    },
    getAttribute: () => null,
    querySelector: () => null,
    querySelectorAll: () => [],
    closest: () => null,
    addEventListener: (t, fn) => { listeners.set(t, [...(listeners.get(t) || []), fn]); },
    removeEventListener: (t, fn) => {
      removeListenerCalls++;
      listeners.set(t, (listeners.get(t) || []).filter(x => x !== fn));
    },
    dispatch: (t, ev) => { for (const fn of (listeners.get(t) || []).slice()) fn(ev); },
    animationListeners: () => listeners.get("animationend") || [],
    remove() { removed++; },
  };
  return {
    el,
    get removed() { return removed; },
    get removeListenerCalls() { return removeListenerCalls; },
  };
}

test("dismiss guards duplicate closes and filters bubbled/wrong animationend events", () => {
  const { manager, scheduled, cleared, teardownCalls, layoutSchedules, syncLayouts } = loadWidgetManager();
  const w = fakeWidget(["music-widget-root"]);
  manager.dismiss(w.el);
  assert.equal(teardownCalls.length, 1, "teardown runs once");
  assert.equal(w.el.__hnClosing, true, "duplicate close guard must be set");
  assert.equal(scheduled.length, 1, "one fallback timer");
  assert.ok(scheduled[0].ms <= 350, `media cards must detach in <=350ms, got ${scheduled[0].ms}`);
  assert.equal(w.el.animationListeners().length, 1, "one animationend listener");

  manager.dismiss(w.el);
  assert.equal(teardownCalls.length, 1, "second dismiss must be ignored");
  assert.equal(scheduled.length, 1, "second dismiss must not arm another timer");
  assert.equal(w.el.animationListeners().length, 1, "second dismiss must not add a listener");

  // A child's animation event bubbles up; it must not close the card.
  w.el.dispatch("animationend", { target: {}, animationName: "crt-power-off" });
  assert.equal(w.removed, 0, "bubbled animationend must be ignored");
  w.el.dispatch("animationend", { target: w.el, animationName: "fade-out" });
  assert.equal(w.removed, 0, "unrelated animation must be ignored");

  w.el.dispatch("animationend", { target: w.el, animationName: "crt-power-off-media" });
  assert.equal(w.removed, 1, "the card's own crt-power-off animation detaches");
  assert.ok(cleared.has(scheduled[0].id), "detach must clear the fallback timer");
  assert.ok(w.removeListenerCalls >= 1, "detach must remove the animation listener");
  assert.equal(layoutSchedules.length, 1, "close detach must request one coalesced layout");
  assert.equal(syncLayouts.length, 0, "close detach must not force a second synchronous layout");
  w.el.dispatch("animationend", { target: w.el, animationName: "crt-power-off-media" });
  scheduled[0].fn();
  assert.equal(w.removed, 1, "a late timer firing must not detach twice");
});

test("media cards close without filter animation or scanline pseudo", () => {
  for (const root of ["music-widget-root", "youtube-player"]) {
    const mediaOff = cssRules(indexCss).filter(r =>
      r.sel.includes(`.${root}.crt-off`) && !r.sel.includes("::before"));
    assert.ok(mediaOff.length > 0, `${root} must keep its fast .crt-off rule`);
    const decl = mediaOff.map(r => r.body).join(";");
    assert.doesNotMatch(decl, /will-change\s*:[^;]*\bfilter\b/, `${root} close must not will-change filter`);
    assert.doesNotMatch(decl, /\bfilter\s*:/, `${root} close must not animate filter`);
    const anim = decl.match(/animation\s*:\s*([^;]+)/);
    assert.ok(anim, `${root} close needs a short animation`);
    assert.ok(durationMs(anim[1]) <= 350, `${root} close animation must be <=350ms, got ${anim[1]}`);
    const name = anim[1].trim().split(/\s+/)[0];
    const frames = extractKeyframes(indexCss, name);
    assert.ok(frames, `@keyframes ${name} missing`);
    assert.doesNotMatch(frames, /\bfilter\s*:/, `${root} media keyframes must not touch filter`);

    const pseudo = cssRules(indexCss).filter(r =>
      r.sel.includes(`.${root}.crt-off::before`));
    assert.ok(pseudo.length > 0, `${root} must hide the crt-off scanline pseudo`);
    assert.match(pseudo.map(r => r.body).join(";"), /content\s*:\s*none|display\s*:\s*none|animation\s*:\s*none/,
      `${root} scanline pseudo must be suppressed`);
  }
});

test("media card dismiss releases, destroys Alpine, then removes iframes in order", () => {
  const helper = extractObject(indexJs, "function scheduleMasonry()");
  const teardownSource = extractObject(indexJs, "function teardownWidget");
  const managerSource = extractObject(indexJs, "window.WidgetManager =");
  const scheduled = [];
  let nextTimer = 1;
  const context = {
    localStorage: { getItem: () => null, setItem() {}, removeItem() {} },
    document: { getElementById: () => null, querySelector: () => null, createElement: () => ({}) },
    fetch: () => Promise.resolve({ ok: false, json: async () => ({}) }),
    setTimeout: (fn, ms) => { const id = nextTimer++; scheduled.push({ id, fn, ms }); return id; },
    clearTimeout() {},
    requestAnimationFrame: fn => { fn(); return 1; },
    Alpine: { $data: node => (node && node.__data ? node.__data : null) },
    console, Date, JSON, Array, Map, Set, Promise, Object, String, Number, Math,
  };
  context.window = context;
  context.__scheduleMasonryLayout = () => {};
  context.__masonryLayout = () => {};
  vm.runInNewContext(`${helper}\n${teardownSource}\n${managerSource}`, context);
  const manager = context.window.WidgetManager;

  const log = [];
  const makeRoot = (label, rootClass, action) => {
    const classes = new Set(["widget-container", rootClass]);
    const listeners = new Map();
    const iframe = {
      contentWindow: { postMessage: (msg, target) => log.push({ kind: "release", label, msg, target }) },
      set src(v) { log.push({ kind: "iframe-src", label, src: v }); },
      remove() { log.push({ kind: "iframe-remove", label }); },
    };
    const data = {
      __hnDestroyed: false,
      destroy() { log.push({ kind: "alpine-destroy", label }); },
    };
    const root = {
      id: "",
      dataset: {},
      __data: data,
      classList: {
        contains: c => classes.has(c),
        add: c => classes.add(c),
        remove: c => classes.delete(c),
      },
      getAttribute: () => null,
      querySelector: () => null,
      querySelectorAll: sel => (sel === "iframe" ? [iframe] : []),
      closest: () => null,
      matches: sel => classes.has(sel.replace(/^\./, "")),
      addEventListener: (t, fn) => listeners.set(t, [...(listeners.get(t) || []), fn]),
      removeEventListener: (t, fn) => listeners.set(t, (listeners.get(t) || []).filter(x => x !== fn)),
      dispatch: (t, ev) => { for (const fn of (listeners.get(t) || []).slice()) fn(ev); },
      remove() { log.push({ kind: "root-remove", label }); },
    };
    return { label, action, root };
  };

  const roots = [
    makeRoot("music", "music-widget-root", { type: "walkman", action: "release" }),
    makeRoot("tv", "youtube-player", { type: "crt", action: "release" }),
  ];
  for (const { root } of roots) manager.dismiss(root);
  for (const { root } of roots) {
    root.dispatch("animationend", { target: root, animationName: "crt-power-off-media" });
  }

  for (const { label, action } of roots) {
    const events = log.filter(e => e.label === label);
    const kinds = events.map(e => e.kind);
    const releaseAt = kinds.indexOf("release");
    const alpineAt = kinds.indexOf("alpine-destroy");
    const iframeAt = kinds.indexOf("iframe-remove");
    const rootAt = kinds.indexOf("root-remove");
    assert.ok(releaseAt >= 0, `${label} must post a release message`);
    assert.ok(alpineAt >= 0, `${label} must destroy Alpine data`);
    assert.ok(iframeAt >= 0, `${label} must remove its iframe`);
    assert.ok(releaseAt < alpineAt, `${label}: release must precede Alpine destroy`);
    assert.ok(alpineAt < iframeAt, `${label}: Alpine destroy must precede iframe removal`);
    assert.ok(kinds.includes("iframe-src"), `${label} must blank the iframe src before removal`);
    assert.ok(iframeAt < rootAt, `${label}: iframe removal must precede root removal`);
    const release = events[releaseAt];
    assert.deepEqual(JSON.parse(JSON.stringify(release.msg)), action,
      `${label} must release with the right card message`);
    assert.equal(release.target, "*", `${label} release must post to '*'`);
  }
  assert.equal(log.filter(e => e.kind === "release").length, 2,
    "teardown must release exactly the two media cards");
});

test("TV card release stops snow, timers and rAF", () => {
  assert.match(crtHtml, /action\s*===\s*["']release["']|case\s+["']release["']/,
    "TV card must handle {type:'crt', action:'release'}");
  const releaseAt = crtHtml.search(
    /(?:function\s+release\s*\(|const\s+release\s*=|let\s+release\s*=|release\s*\(\)\s*\{)/);
  assert.ok(releaseAt >= 0, "TV card needs a release() implementation");
  const chunk = crtHtml.slice(releaseAt, releaseAt + 1400);
  assert.match(chunk, /stopNoise\s*\(/, "TV release must stop snow");
  const stopAt = crtHtml.indexOf("function stopNoise()");
  assert.ok(stopAt >= 0, "stopNoise() missing");
  const stopBody = crtHtml.slice(stopAt, stopAt + 400);
  assert.match(stopBody, /cancelAnimationFrame\s*\(/, "stopping snow must cancel its rAF");
  assert.match(chunk, /clearTuneTimers\s*\(/, "TV release must clear tune timers");
  const timerAt = crtHtml.indexOf("function clearTuneTimers()");
  assert.ok(timerAt >= 0, "clearTuneTimers() missing");
  const timerBody = crtHtml.slice(timerAt, timerAt + 300);
  assert.match(timerBody, /clearTimeout\s*\(|clearInterval\s*\(/, "clearing tune timers must clear timeouts");
});

test("persisted pagehide suspends music card and pageshow restores it", () => {
  const hideAt = walkmanHtml.indexOf("addEventListener('pagehide'");
  assert.ok(hideAt >= 0, "pagehide handler missing");
  const hide = walkmanHtml.slice(hideAt, hideAt + 260);
  assert.match(hide, /e\.persisted/, "pagehide must branch on persisted");
  assert.match(hide, /suspend\s*\(/, "persisted pages suspend rather than destroy");
  assert.match(hide, /release\s*\(/, "non-persisted pages release permanently");

  const suspendAt = walkmanHtml.indexOf("function suspend()");
  assert.ok(suspendAt >= 0, "reversible suspend() missing");
  const suspend = walkmanHtml.slice(suspendAt, suspendAt + 360);
  assert.match(suspend, /stopTick\s*\(/, "suspend must pause the tick clock");
  assert.doesNotMatch(suspend, /released\s*=/, "suspend must not set the irreversible released state");

  const showAt = walkmanHtml.indexOf("addEventListener('pageshow'");
  assert.ok(showAt >= 0, "pageshow handler missing");
  const show = walkmanHtml.slice(showAt, showAt + 420);
  assert.match(show, /e\.persisted/, "pageshow must only restore persisted pages");
  assert.match(show, /ensureTick\s*\(/, "pageshow must restart the demand-driven clock");
  assert.match(show, /drawScreen\s*\(/, "pageshow must repaint the restored LCD");
});

// ─── Retired 3D assets, caches and layout scheduling ────────────────────────

test("static cache and Tailwind config stop referencing retired media assets", () => {
  for (const [label, text] of [
    ["static_perf.py", readFileSync(join(rootDir, "app", "static_perf.py"), "utf8")],
    ["sw.js", read("sw.js")],
    ["tailwind.config.js", readFileSync(join(rootDir, "tailwind.config.js"), "utf8")],
  ]) {
    for (const dead of ["model-viewer", "studio.hdr", "walkman/models", "crt/models", "poster.webp"]) {
      assert.ok(!text.includes(dead), `${label} must stop referencing ${dead}`);
    }
  }
});

test("masonry layout coalesces repeated schedules into one animation frame", () => {
  const scripts = [...indexHtml.matchAll(/<script>([\s\S]*?)<\/script>/g)].map(m => m[1]);
  const masonry = scripts.find(s => s.includes("window.__masonryLayout"));
  assert.ok(masonry, "masonry script missing from index.html");
  assert.match(masonry, /window\.__masonryLayout\s*=\s*layout/,
    "public masonry handle must stay synchronous for callers that read gridRowEnd immediately");
  assert.match(masonry, /window\.__scheduleMasonryLayout\s*=\s*schedule/,
    "bursty UI callers use the rAF-coalesced scheduler");

  const rafs = [];
  const grid = {
    querySelectorAll: () => [],
    querySelector: () => null,
    addEventListener() {},
  };
  const lc = {};
  const context = {
    document: {
      readyState: "complete",
      querySelector: sel => (sel === "#dashboard-grid" ? grid : sel === "#live-canvas" ? lc : null),
      addEventListener() {},
    },
    MutationObserver: class { observe() {} disconnect() {} },
    ResizeObserver: class { observe() {} disconnect() {} },
    requestAnimationFrame: fn => { rafs.push(fn); return rafs.length; },
    clearTimeout() {},
    setTimeout() { return 1; },
    console,
  };
  context.window = context;
  context.addEventListener = () => {};
  vm.runInNewContext(masonry, context);
  const before = rafs.length;
  context.__scheduleMasonryLayout();
  context.__scheduleMasonryLayout();
  context.__scheduleMasonryLayout();
  assert.equal(rafs.length - before, 1, "a burst of layout requests must schedule one rAF");
  rafs.at(-1)();
  context.__scheduleMasonryLayout();
  assert.equal(rafs.length - before, 2, "a new request after the frame runs schedules again");
});

test("CanvasDensity.update skips redundant class writes and relayouts", () => {
  const helper = extractObject(indexJs, "function scheduleMasonry()");
  const source = extractObject(indexJs, "window.CanvasDensity =");
  const mutations = [];
  const makeClassList = (set, prefix) => ({
    contains: c => set.has(c),
    add: c => { mutations.push(`${prefix}:add:${c}`); set.add(c); },
    remove: c => { mutations.push(`${prefix}:remove:${c}`); set.delete(c); },
    toggle: (c, on) => {
      mutations.push(`${prefix}:toggle:${c}:${on}`);
      if (on) set.add(c); else set.delete(c);
    },
  });
  const gridClasses = new Set();
  const widgets = [0, 1, 2].map(i => {
    const classes = new Set(["widget-container"]);
    return {
      classList: makeClassList(classes, `w${i}`),
      querySelector: sel => (sel === ".widget-expand-toggle" ? {} : null),
    };
  });
  const grid = {
    classList: makeClassList(gridClasses, "grid"),
    querySelectorAll: () => widgets,
  };
  let layouts = 0;
  let schedules = 0;
  const context = {
    document: { createElement: () => ({}), querySelector: () => grid },
    requestAnimationFrame: fn => { fn(); return 1; },
    console, Array, Set, Object, String, Boolean, Number, Math,
  };
  context.window = context;
  context.__scheduleMasonryLayout = () => { schedules++; };
  context.__masonryLayout = () => { layouts++; };
  vm.runInNewContext(`${helper}\n${source}`, context);
  context.window.CanvasDensity.update(grid);
  assert.equal(schedules, 1, "first update requests one coalesced layout");
  assert.equal(layouts, 0, "density update must not also force a synchronous layout");
  mutations.length = 0;
  schedules = 0;
  layouts = 0;
  context.window.CanvasDensity.update(grid);
  assert.equal(schedules, 0, "unchanged density must not request layout");
  assert.equal(layouts, 0, "unchanged density must not lay out");
  assert.deepEqual(mutations, [], "unchanged density must not rewrite classes");
});
