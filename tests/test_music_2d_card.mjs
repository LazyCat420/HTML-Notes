// Tests for the 2D Paper Negative music card, its host frame and fast close.
// These are TDD guards for the cutover away from the 3D model-viewer Walkman:
// the old card fails the structure tests until player.html is rewritten.
import assert from "node:assert/strict";
import { existsSync, readdirSync, readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { test } from "node:test";
import { fileURLToPath } from "node:url";
import vm from "node:vm";

const here = dirname(fileURLToPath(import.meta.url));
const rootDir = join(here, "..");
const appDir = join(rootDir, "app");
const staticDir = join(appDir, "static");
const read = (...parts) => readFileSync(join(staticDir, ...parts), "utf8");

const walkmanHtml = read("walkman", "player.html");
const crtHtml = read("crt", "player.html");
const widgetsJs = read("js", "widgets.js");
const indexJs = read("index.js");
const indexHtml = read("index.html");
const indexCss = read("index.css");
const hudThemeCss = read("hud-theme.css");
const factoryPy = readFileSync(join(appDir, "widgets", "factory.py"), "utf8");

function openTag(html, id) {
  const re = new RegExp(`<([a-zA-Z0-9]+)\\b[^>]*\\bid=["']${id}["'][^>]*>`, "i");
  const m = re.exec(html);
  assert.ok(m, `#${id} must exist`);
  return m;
}

function extractElement(html, id) {
  const m = openTag(html, id);
  const tag = m[1];
  const start = m.index;
  let depth = 0;
  const re = new RegExp(`<\\/?${tag}\\b[^>]*>`, "gi");
  re.lastIndex = start;
  let t;
  while ((t = re.exec(html))) {
    const token = t[0];
    if (token.startsWith("</")) depth--;
    else if (!/\/\s*>$/.test(token)) depth++;
    if (depth === 0) return html.slice(start, re.lastIndex);
  }
  throw new Error(`#${id} has no closing </${tag}>`);
}

function directChildOpeningTags(block) {
  const inner = block.replace(/^<[^>]+>/, "").replace(/<\/[^>]+>\s*$/, "")
    .replace(/<!--[\s\S]*?-->/g, "");
  const tokens = [...inner.matchAll(/<(\/?)([a-zA-Z0-9]+)([^>]*)>/g)];
  let depth = 0;
  const out = [];
  for (const [, closing, tag, attrs] of tokens) {
    const name = tag.toLowerCase();
    if (closing) { depth--; continue; }
    const selfClosing = /\/\s*$/.test(attrs) || ["input", "img", "br", "hr", "meta", "link"].includes(name);
    if (depth === 0) out.push({ tag: name, attrs });
    if (!selfClosing) depth++;
  }
  return out;
}

function buttonsWithClass(block, cls) {
  const re = new RegExp(`<button\\b[^>]*class=["'][^"']*\\b${cls}\\b[^"']*["'][^>]*>[\\s\\S]*?<\\/button>`, "gi");
  return [...block.matchAll(re)].map(m => m[0]);
}

function auxKind(snippet) {
  const s = snippet.toLowerCase();
  if (/dislike|thumb_down|thumb[-_ ]?down|downvote/.test(s)) return "thumb_down";
  if (/thumb_up|thumb[-_ ]?up|like this|aria-label=["']like\b|title=["']like\b|\bupvote\b/.test(s)) return "thumb_up";
  if (/history/.test(s)) return "history";
  if (/close/.test(s)) return "close";
  if (/\bopen\b|expand|full player/.test(s)) return "open";
  if (/mute/.test(s)) return "mute";
  return "?";
}

function keyKind(snippet) {
  const s = snippet.toLowerCase();
  if (/prev|previous|\bback\b/.test(s)) return "prev";
  if (/\bplay\b/.test(s)) return "play";
  if (/\bstop\b/.test(s)) return "stop";
  if (/\bnext\b/.test(s)) return "next";
  if (/queue|library|\blist\b/.test(s)) return "queue";
  return "?";
}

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

// ─── 2D card: no retired 3D stack ───────────────────────────────────────────

test("music card drops model-viewer, GLB, poster, HDR, 3D queue and Three.js", () => {
  for (const needle of [
    "<model-viewer", "/static/vendor/model-viewer.min.js", "model-viewer.min.js",
    "studio.hdr", ".glb", "poster.webp", "media3dQueue",
  ]) {
    assert.ok(!walkmanHtml.toLowerCase().includes(needle.toLowerCase()),
      `2D card must not reference ${needle}`);
  }
  assert.doesNotMatch(walkmanHtml, /\bTHREE\b|from\s+['"][^'"]*three|import\s*\(\s*['"][^'"]*three/i,
    "2D card must not import Three.js");
});

test("card is #card > #screen + #queue + #controls with LCD and keys in order", () => {
  const card = extractElement(walkmanHtml, "card");
  const children = directChildOpeningTags(card);
  const childIds = children.map(c => {
    const m = c.attrs.match(/\bid=["']([^"']+)["']/);
    return m ? m[1] : null;
  }).filter(Boolean);
  for (const id of ["screen", "queue", "controls"]) {
    assert.ok(childIds.includes(id), `#${id} must be a direct child of #card`);
  }
  assert.ok(childIds.indexOf("screen") < childIds.indexOf("queue")
    && childIds.indexOf("queue") < childIds.indexOf("controls"),
    "#card children must be ordered screen, queue, controls");
  assert.ok(!childIds.includes("stage"), "the old 3D #stage wrapper must be gone");

  const screen = extractElement(walkmanHtml, "screen");
  assert.match(screen, /<canvas\b[^>]*\bid=["']scr["']/, "#screen must hold canvas#scr");
  const aux = buttonsWithClass(screen, "hs-aux").map(auxKind);
  assert.deepEqual(aux, ["thumb_up", "thumb_down", "history", "open", "close", "mute"],
    "#screen .hs-aux order must be thumb_up, thumb_down, history, open, close, mute");

  const controls = extractElement(walkmanHtml, "controls");
  const keys = buttonsWithClass(controls, "hs-key").map(keyKind);
  assert.deepEqual(keys, ["prev", "play", "stop", "next", "queue"],
    "#controls .hs-key order must be prev, play, stop, next, queue");
  assert.match(controls, /<input\b[^>]*\bid=["']volTrack["']/, "#controls must hold input#volTrack");
  assert.match(controls, /\bid=["']resize-grip["']/, "#controls must hold #resize-grip");
});

test("queue drawer keeps every control id and toggles its 'on' class", () => {
  const queue = extractElement(walkmanHtml, "queue");
  for (const id of ["qsearch", "qmix", "qmore", "qendless", "qblock", "qshuffle", "qclose", "qrows"]) {
    assert.match(queue, new RegExp(`\\bid=["']${id}["']`), `#queue missing #${id}`);
  }
  assert.match(walkmanHtml, /classList\.toggle\(\s*["']on["']\s*,\s*(?:queueOpen|open|!!open)\s*\)/,
    "opening the drawer must toggle the queue's 'on' class");
});

test("window.walkmanPlayer keeps the full bridge API and adds release()", () => {
  const api = extractObject(walkmanHtml, "window.walkmanPlayer =");
  for (const name of [
    "setTrack", "setLibrary", "setVolume", "select", "toggleQueue", "openQueue",
    "closeQueue", "toggleShuffle", "press", "release",
  ]) {
    assert.match(api, new RegExp(`\\b${name}\\b`), `walkmanPlayer.${name} missing`);
  }
  assert.match(api, /\bget\s+state\s*\(/, "walkmanPlayer.state getter missing");
});

test("release message stops the tick rAF, timers and AudioContext", () => {
  assert.match(walkmanHtml, /action\s*===\s*["']release["']|case\s+["']release["']/,
    "message handler must handle {type:'walkman', action:'release'}");
  const handlerAt = walkmanHtml.indexOf("addEventListener('message'");
  assert.ok(handlerAt >= 0, "message listener missing");
  const handler = walkmanHtml.slice(handlerAt, handlerAt + 1200);
  assert.match(handler, /e\.source\s*!==\s*window\.parent/, "message handler must accept only its parent frame");
  assert.match(handler, /walkmanPlayer\.release\s*\(|\brelease\s*\(/, "release message must call release()");

  const releaseAt = walkmanHtml.search(
    /(?:function\s+release\s*\(|const\s+release\s*=|let\s+release\s*=|release\s*\(\)\s*\{|release\s*:\s*function)/);
  assert.ok(releaseAt >= 0, "a release() implementation must exist");
  const chunk = walkmanHtml.slice(releaseAt, releaseAt + 1600);
  assert.match(chunk, /cancelAnimationFrame\s*\(/, "release must cancel tick rAF");
  assert.match(chunk, /clearTimeout\s*\(|clearInterval\s*\(/, "release must clear timers");
  assert.match(chunk, /AudioContext|audioCtx|audioContext/i, "release must handle the AudioContext");
  assert.match(chunk, /\.close\s*\(/, "release must close the AudioContext");
});

test("driven card stays demand-driven: no 60fps render while idle", () => {
  const tickStart = walkmanHtml.indexOf("function tick(now){");
  assert.ok(tickStart >= 0, "demand-driven tick(now) must exist");
  const tickEnd = walkmanHtml.indexOf("document.addEventListener('visibilitychange'", tickStart);
  const tickBody = walkmanHtml.slice(tickStart, tickEnd > tickStart ? tickEnd : tickStart + 1600);
  assert.match(tickBody, /needsTick\s*\(/, "tick must check needsTick()");
  assert.match(tickBody, /if\s*\(\s*needsTick\s*\(\)\s*\)\s*tickRaf\s*=\s*requestAnimationFrame\(tick\)/,
    "tick may only schedule the next frame while needsTick() is true");
  const needsStart = walkmanHtml.indexOf("function needsTick()");
  assert.ok(needsStart >= 0, "needsTick() must exist");
  const needsBody = walkmanHtml.slice(needsStart, needsStart + 240);
  assert.match(needsBody, /document\.hidden/, "hidden cards must stop ticking");
  assert.match(needsBody, /DRIVEN/, "DRIVEN cards must stop ticking when idle");
});

// ─── Host template, Paper Negative frame and derived height ─────────────────

test("server and self-heal templates render a drag header above the same iframe", () => {
  const serverAt = factoryPy.indexOf("def render_mini_music_player");
  const serverEnd = factoryPy.indexOf("def render_youtube_player", serverAt);
  assert.ok(serverAt >= 0 && serverEnd > serverAt, "render_mini_music_player missing");
  const server = factoryPy.slice(serverAt, serverEnd);
  const header = server.match(/<div class="widget-header[^"]*"[^>]*title="Drag to move"/);
  assert.ok(header, "server template must add a widget-header drag bar");
  assert.ok(server.indexOf(header[0]) < server.indexOf("<iframe"), "drag bar must sit above the iframe");
  for (const attr of ['x-ref="walkman"', ':src="walkmanSrc"', '@load="onWalkmanLoad()"']) {
    assert.ok(server.includes(attr), `server template missing ${attr}`);
  }
  assert.match(server, /class="widget-container music-widget-root[^"]*"/,
    "root must keep music-widget-root and the widget-container Paper Negative shell");
  assert.ok(!server.includes("model-viewer"), "server template must not mention model-viewer");

  const twinAt = indexJs.indexOf("if (musicWidgetNeedsRebuild(widget))");
  const twinEnd = indexJs.indexOf("// 3. Self-heal youtube player widgets", twinAt);
  assert.ok(twinAt >= 0 && twinEnd > twinAt, "music self-heal twin missing");
  const twin = indexJs.slice(twinAt, twinEnd);
  const twinHeader = twin.match(/<div class="widget-header[^"]*"[^>]*title="Drag to move"/);
  assert.ok(twinHeader, "self-heal twin must add the same drag header");
  assert.ok(twin.indexOf(twinHeader[0]) < twin.indexOf("<iframe"), "twin drag bar must sit above the iframe");
  for (const attr of ['x-ref="walkman"', ':src="walkmanSrc"', '@load="onWalkmanLoad()"']) {
    assert.ok(twin.includes(attr), `self-heal twin missing ${attr}`);
  }
  assert.match(twin, /music-widget-root/, "twin must keep music-widget-root");
});

test("music root wears the Paper Negative frame and drops the boxless reset", () => {
  assert.ok(!/:not\(\.music-widget-root\)/.test(hudThemeCss),
    "hud-theme Paper Negative shell must not exclude the music widget");
  const shellAt = hudThemeCss.indexOf(":root body :is(.widget-container, .canvas-widget, .dashboard-grid .glass-card)[class] {");
  assert.ok(shellAt >= 0, "Paper Negative shell rule missing");
  const decl = hudThemeCss.slice(shellAt, hudThemeCss.indexOf("}", shellAt));
  assert.match(decl, /border:\s*10px solid var\(--pn-paper\)\s*!important/,
    "music root must get the 10px Paper Negative frame");
  assert.match(hudThemeCss, /\.widget-container\.music-widget-root\[class\]\s*>\s*\.widget-header/,
    "music drag header needs Paper Negative chrome sizing");
  assert.ok(!/\.widget-container\.music-widget-root,\s*\n\s*\.widget-container\.music-widget-root:hover\s*\{/.test(indexCss),
    "index.css must not keep the boxless music frame reset");
  assert.ok(!/\.widget-container\.music-widget-root\s+iframe\s*\{[^}]*background:\s*transparent/.test(indexCss),
    "music iframe must not stay a transparent boxless window");
});

test("musicPlayerWidget observes 2:1 + 52px chrome and bumps the card version past v=4", () => {
  const blockAt = widgetsJs.indexOf("heightProp: 'walkmanBaseH'");
  assert.ok(blockAt >= 0, "walkmanBaseH observer missing");
  const block = widgetsJs.slice(Math.max(0, blockAt - 180), blockAt + 220);
  assert.match(block, /aspectRatio:\s*2\b/, "music card aspect must stay 2:1");
  assert.match(block, /chromeHeight:\s*52\b/, "music card must reserve 52px for header/controls");

  const srcGet = widgetsJs.match(/get walkmanSrc\(\)[\s\S]*?return `([^`]+)`/);
  assert.ok(srcGet, "walkmanSrc getter missing");
  assert.match(srcGet[1], /driven=1/, "card URL keeps driven=1");
  assert.match(srcGet[1], /paused=1/, "card URL keeps paused=1");
  const version = srcGet[1].match(/v=(\d+)/);
  assert.ok(version && Number(version[1]) > 4, "card URL version must bump past v=4");
  assert.match(widgetsJs, /walkmanResize\s*\(/, "grip resize bridge must remain");
});

// ─── Fast close: WidgetManager.dismiss + media CSS + teardown release ───────

function loadWidgetManager() {
  const source = extractObject(indexJs, "window.WidgetManager =");
  const scheduled = [];
  const cleared = new Set();
  let nextTimer = 1;
  const teardownCalls = [];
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
  vm.runInNewContext(source, context);
  return { manager: context.window.WidgetManager, scheduled, cleared, teardownCalls };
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
  const { manager, scheduled, cleared, teardownCalls } = loadWidgetManager();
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
  w.el.dispatch("animationend", { target: w.el, animationName: "crt-power-off-media" });
  scheduled[0].fn();
  assert.equal(w.removed, 1, "a late timer firing must not detach twice");
});

test("media cards close without filter animation or scanline pseudo", () => {
  const mediaOff = cssRules(indexCss).filter(r =>
    /\.crt-off\b/.test(r.sel) && /(music-widget-root|youtube-player)/.test(r.sel));
  assert.ok(mediaOff.length > 0, "a media-scoped .crt-off rule must exist");
  const decl = mediaOff.map(r => r.body).join(";");
  assert.doesNotMatch(decl, /will-change\s*:[^;]*\bfilter\b/, "media close must not will-change filter");
  assert.doesNotMatch(decl, /\bfilter\s*:/, "media close must not animate filter");
  const anim = decl.match(/animation\s*:\s*([^;]+)/);
  assert.ok(anim, "media close needs a short animation");
  assert.ok(durationMs(anim[1]) <= 350, `media close animation must be <=350ms, got ${anim[1]}`);
  const name = anim[1].trim().split(/\s+/)[0];
  const frames = extractKeyframes(indexCss, name);
  assert.ok(frames, `@keyframes ${name} missing`);
  assert.doesNotMatch(frames, /\bfilter\s*:/, "media keyframes must not touch filter");

  const pseudo = cssRules(indexCss).filter(r =>
    /\.crt-off::before\b/.test(r.sel) && /(music-widget-root|youtube-player)/.test(r.sel));
  assert.ok(pseudo.length > 0, "media cards must hide the crt-off scanline pseudo");
  assert.match(pseudo.map(r => r.body).join(";"), /content\s*:\s*none|display\s*:\s*none|animation\s*:\s*none/,
    "scanline pseudo must be suppressed for media cards");
});

test("teardownWidget posts walkman/crt release messages before destroying iframes", () => {
  const fnSource = extractObject(indexJs, "function teardownWidget");
  const posted = [];
  const context = { console };
  context.window = context;
  const teardown = vm.runInNewContext(`(${fnSource})`, context);

  const makeRoot = classes => {
    const set = new Set(classes);
    const iframe = { contentWindow: { postMessage: (msg, target) => posted.push({ msg, target }) } };
    return {
      __hnDestroyed: false,
      matches: sel => set.has(sel.replace(/^\./, "")),
      querySelectorAll: sel => (sel === "iframe" ? [iframe] : []),
    };
  };

  teardown(makeRoot(["widget-container", "music-widget-root"]));
  teardown(makeRoot(["widget-container", "youtube-player"]));
  teardown(makeRoot(["widget-container"]));

  assert.deepEqual(JSON.parse(JSON.stringify(posted.map(p => p.msg))), [
    { type: "walkman", action: "release" },
    { type: "crt", action: "release" },
  ], "teardown must release both media cards and nothing else");
  assert.ok(posted.every(p => p.target === "*"));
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
  assert.match(chunk, /clearTimeout\s*\(|clearInterval\s*\(/, "TV release must clear timers");
});

// ─── Retired 3D assets, caches and layout scheduling ────────────────────────

test("retired 3D assets, orphaned themes/previews and sync script are removed", () => {
  const retired = [
    "app/static/vendor/model-viewer.min.js",
    "app/static/vendor/studio.hdr",
    "app/static/walkman/models",
    "app/static/walkman/poster.webp",
    "app/static/crt/models",
    "app/static/crt/poster.webp",
    "app/static/walkman/themes.html",
    "app/static/walkman/previews",
    "scripts/sync-walkman-card.sh",
  ];
  for (const rel of retired) {
    assert.ok(!existsSync(join(rootDir, rel)), `retired 3D asset must be deleted: ${rel}`);
  }
  const walkmanDir = join(staticDir, "walkman");
  for (const name of readdirSync(walkmanDir)) {
    assert.ok(!name.startsWith("pnw-theme"), `orphaned theme script must be removed: ${name}`);
  }
  for (const [label, text] of [
    ["static_perf.py", readFileSync(join(appDir, "static_perf.py"), "utf8")],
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
  assert.match(masonry, /window\.__masonryLayout\s*=\s*schedule/, "global layout handle must be the rAF scheduler");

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
  context.__masonryLayout();
  context.__masonryLayout();
  context.__masonryLayout();
  assert.equal(rafs.length - before, 1, "a burst of layout requests must schedule one rAF");
  rafs.at(-1)();
  context.__masonryLayout();
  assert.equal(rafs.length - before, 2, "a new request after the frame runs schedules again");
});

test("CanvasDensity.update skips redundant class writes and relayouts", () => {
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
  const context = {
    document: { createElement: () => ({}), querySelector: () => grid },
    requestAnimationFrame: fn => { fn(); return 1; },
    console, Array, Set, Object, String, Boolean, Number, Math,
  };
  context.window = context;
  context.__masonryLayout = () => { layouts++; };
  vm.runInNewContext(source, context);
  context.window.CanvasDensity.update(grid);
  assert.equal(layouts, 1, "first update lays out once");
  mutations.length = 0;
  layouts = 0;
  context.window.CanvasDensity.update(grid);
  assert.equal(layouts, 0, "unchanged density must not relayout");
  assert.deepEqual(mutations, [], "unchanged density must not rewrite classes");
});
