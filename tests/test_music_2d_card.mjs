// Tests for the 2D Paper Negative music card, its host frame and fast close.
// These are TDD guards for the cutover away from the 3D model-viewer Walkman:
// the old card fails the structure tests until player.html is rewritten.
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
const widgetsJs = read("js", "widgets.js");
const indexJs = read("index.js");
const indexHtml = read("index.html");
const indexCss = read("index.css");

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

// ─── 2D card DOM, bridge and demand-driven clock ────────────────────────────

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
  assert.match(controls, /data-action="queue"[^>]*\baria-expanded="false"/,
    "Queue trigger must start with aria-expanded=false");
  assert.ok(!/data-action="queue"[^>]*\baria-pressed=/.test(controls),
    "Queue trigger must not use aria-pressed for its temporary lamp");
  assert.match(walkmanHtml, /querySelector\('#screen \.lcd'\)\.addEventListener\('click'/,
    "LCD click-to-toggle must bind to the LCD face, not the aux row's screen wrapper");
  assert.ok(!/\$\('screen'\)\.addEventListener\('click'/.test(walkmanHtml),
    "empty aux-row space must not toggle the queue");
  assert.match(walkmanHtml, /\baction\s*:\s*['"]volume['"]/,
    "volume slider must emit action:'volume' to the host");
  assert.ok(!walkmanHtml.includes("{{"), "unsubstituted f-string braces leaked into player.html");
});

test("queue drawer keeps every control id and toggles its 'on' class", () => {
  const queue = extractElement(walkmanHtml, "queue");
  for (const id of ["qsearch", "qmix", "qmore", "qendless", "qblock", "qshuffle", "qclose", "qrows"]) {
    assert.match(queue, new RegExp(`\\bid=["']${id}["']`), `#queue missing #${id}`);
  }
  assert.match(walkmanHtml, /classList\.toggle\(\s*["']on["']\s*,\s*(?:queueOpen|open|!!open)\s*\)/,
    "opening the drawer must toggle the queue's 'on' class");
});

test("closed queue is inert and closing from inside returns focus to its trigger", () => {
  const queueMatch = openTag(walkmanHtml, "queue");
  assert.equal(queueMatch[1].toLowerCase(), "div", "#queue must be a div");
  const queueOpenTag = queueMatch[0];
  assert.match(queueOpenTag, /\binert\b/, "closed queue must start inert in markup");
  assert.match(queueOpenTag, /aria-hidden=["']true["']/, "closed queue must be hidden from AT from boot");

  const start = walkmanHtml.indexOf("function toggleQueue(");
  const end = walkmanHtml.indexOf("function openQueue(", start);
  assert.ok(start >= 0 && end > start, "toggleQueue() missing");
  const fn = walkmanHtml.slice(start, end);
  const classes = new Set();
  let active = { id: "qsearch" };
  let triggerFocused = 0;
  let renders = 0;
  let emits = 0;
  const queue = {
    inert: false,
    attrs: {},
    classList: { toggle: (c, on) => (on ? classes.add(c) : classes.delete(c)) },
    contains: n => n === active,
    setAttribute(k, v) { this.attrs[k] = String(v); },
  };
  const trigger = {
    attrs: {},
    focus: () => { active = trigger; triggerFocused++; },
    setAttribute(k, v) { this.attrs[k] = String(v); },
  };
  const document = {
    get activeElement() { return active; },
    documentElement: { classList: { toggle() {} } },
    querySelector: sel => (sel.includes('data-action="queue"') ? trigger : null),
  };
  const context = {
    released: false, queueOpen: true, document, $: id => (id === "queue" ? queue : null),
    renderQueue: () => { renders++; }, emit: () => { emits++; },
  };
  vm.runInNewContext(`${fn}; toggleQueue(false);`, context);
  assert.equal(queue.inert, true, "closing must make the drawer inert");
  assert.equal(queue.attrs["aria-hidden"], "true", "closing must hide the drawer from AT");
  assert.equal(trigger.attrs["aria-expanded"], "false", "closing must clear the trigger's expanded state");
  assert.equal(triggerFocused, 1, "closing from inside must focus the queue trigger");
  assert.equal(active, trigger, "focus must move to the queue trigger");
  assert.ok(!classes.has("on"), "closed drawer must lose its 'on' class");
  assert.equal(renders, 0, "closed drawer must not render hidden rows");

  context.queueOpen = false;
  vm.runInNewContext(`${fn}; toggleQueue(true);`, context);
  assert.equal(queue.inert, false, "opening must clear inert");
  assert.equal(queue.attrs["aria-hidden"], "false");
  assert.equal(trigger.attrs["aria-expanded"], "true", "opening must expose the trigger's expanded state");
  assert.ok(classes.has("on"), "opening must add 'on'");
  assert.equal(renders, 1, "opening renders the queue");
  assert.ok(emits >= 1, "toggling must still emit host state");
});

test("LCD fitScale constrains shared rows across card widths and states", () => {
  const cw = walkmanHtml.match(/const CW = \d+(?:, CH = \d+)?;/)[0];
  const margin = walkmanHtml.match(/const MARGIN = \d+;/)[0];
  const gap = walkmanHtml.match(/const ROW_GAP = \d+;/)[0];
  const textFn = walkmanHtml.match(/function textWidth\([^)]*\)\{[^\n]*\}/)[0];
  const fitFn = walkmanHtml.match(/function fitScale[\s\S]*?\n\}/)[0];
  const context = {};
  vm.runInNewContext(`${cw}; ${margin}; ${gap}; ${textFn}; ${fitFn}; this.fitScale = fitScale; this.textWidth = textWidth;`, context);
  const { fitScale, textWidth } = context;
  for (const width of [240, 300, 360, 480, 712]) {
    const W = Math.round((width - 16) * 2);
    const H = Math.max(60, Math.round((width / 2 - 37) * 2));
    for (const playing of [true, false]) {
      const time = "0:00 / 0:00";
      const st = playing ? "PLAY" : "PAUSE";
      const bottom = "VOL 78%";
      const s = fitScale(W, H, ["A", time, st, "SIDE A", bottom],
        [[time, st], ["SIDE A", bottom]]);
      assert.ok(textWidth(time, s) + 8 * s + textWidth(st, s) <= W - 12,
        `${width}px ${st}: time/status row overflows at scale ${s}`);
      assert.ok(textWidth("SIDE A", s) + 8 * s + textWidth(bottom, s) <= W - 12,
        `${width}px ${st}: volume row overflows at scale ${s}`);
    }
  }
  const W300 = Math.round((300 - 16) * 2);
  const short = fitScale(W300, 400, ["A", "0:00 / 0:00", "PAUSE", "SIDE A", "VOL 78%"],
    [["0:00 / 0:00", "PAUSE"], ["SIDE A", "VOL 78%"]]);
  assert.ok(short < 6, "shared row must lower scale below the longest-string-only ceiling");
});

test("long-to-short title scramble stays inside the LCD", () => {
  const functions = [
    "function glyphs(", "function textWidth(", "function drawText(", "function fitScale(",
    "function scrambleHash(", "function drawScramble(", "function drawScreen(",
  ].map(marker => extractObject(walkmanHtml, marker)).join("\n");
  const row = ["11111", "10001", "11111", "10001", "11111", "10001", "11111"];
  const glyphPool = new Proxy({}, { get: () => row });
  const scramblePool = [row];
  const W = 320, H = 400;
  let now = 0;
  const fills = [];
  const ctx = {
    fillStyle: "",
    fillRect(x, y, w, h) { fills.push({ x, y, w, h }); },
  };
  const scr = { width: W, height: H, getContext: () => ctx };
  const title = "X".repeat(90);
  const context = {
    CW: 6, CH: 7, MARGIN: 6, ROW_GAP: 8, SCRAMBLE_MS: 620, BG: "0,0,0", INK: "0,0,0",
    FONT_ROWS: glyphPool, SCRAMBLE_POOL: scramblePool,
    released: false, lastDrawKey: "", lastLabel: title, scramble: null,
    state: { title: "A", position: 0, duration: 1, playing: false, muted: false, volume: 0.78 },
    performance: { now: () => now }, $: id => (id === "scr" ? scr : null),
    ensureTick() {},
    Math, String, Array, Number,
  };
  vm.runInNewContext(`${functions}; this.drawScreen = drawScreen; this.fitScale = fitScale; drawScreen(true);`, context);
  assert.ok(context.scramble, "title change must start a scramble transition");
  fills.length = 0;
  now = 400;
  context.drawScreen(true);
  const time = "0:00 / 0:01";
  const st = "PAUSE";
  const bottom = "VOL 78%";
  const s = context.fitScale(W, H, [title, "A", time, st, "SIDE A", bottom],
    [[time, st], ["SIDE A", bottom]]);
  const top = Math.floor((H - 33 * s) / 2);
  const titleFills = fills.filter(f => f.y >= top && f.y < top + 7 * s && !(f.w === W && f.h === H));
  assert.ok(titleFills.length > 0, "the outgoing long title must draw title-band pixels during scramble");
  const maxRight = Math.max(...titleFills.map(f => f.x + f.w));
  assert.ok(maxRight > W / 2, "the outgoing long title must actually draw during scramble");
  assert.ok(maxRight <= W - 6 + 0.01,
    `outgoing title must stay within the LCD (max right ${maxRight}, W ${W})`);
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

test("narrow card keeps the 34px control strip for an exact 2:1 LCD", () => {
  const start = walkmanHtml.indexOf("@media (max-width: 280px)");
  const end = walkmanHtml.indexOf("/* Opened directly", start);
  const media = walkmanHtml.slice(start, end);
  assert.ok(start >= 0 && end > start, "narrow media query missing");
  assert.match(media, /#controls\s*\{[^}]*flex-basis:\s*34px[^}]*height:\s*34px/,
    "narrow control strip must stay 34px tall");
});

test("keydown Space ignores focused buttons and keeps background play toggle", () => {
  const block = extractObject(walkmanHtml, "addEventListener('keydown', e => {\n  if (e.target.tagName === 'INPUT'");
  const arrowAt = block.indexOf("e =>");
  assert.ok(arrowAt >= 0, "keydown handler arrow missing");
  const calls = [];
  const context = {
    released: false,
    volTrack: {},
    press: n => calls.push(["press", n]),
    pressAux: n => calls.push(["pressAux", n]),
    openQueue: () => calls.push(["openQueue"]),
    toggleQueue: on => calls.push(["toggleQueue", on]),
    $: () => ({ focus: () => calls.push(["focus"]) }),
    queueOpen: false,
    state: { playing: false },
    lampOn: () => {},
  };
  const handler = vm.runInNewContext(`(${block.slice(arrowAt)})`, context);

  const buttons = ["close", "queue", "mute", "transport"].map(label => ({
    label,
    target: {
      tagName: "BUTTON",
      closest: sel => (sel === "button" ? { tagName: "BUTTON" } : null),
    },
  }));
  buttons.push({
    label: "close-child",
    target: {
      tagName: "SPAN",
      closest: sel => (sel === "button" ? { tagName: "BUTTON" } : null),
    },
  });
  for (const { label, target } of buttons) {
    const before = calls.length;
    let prevented = 0;
    handler({ key: " ", target, preventDefault: () => { prevented++; } });
    assert.equal(prevented, 0, `Space on ${label} button must not call preventDefault`);
    assert.equal(calls.length, before, `Space on ${label} button must not toggle playback`);
  }

  calls.length = 0;
  let prevented = 0;
  handler({ key: " ", target: { tagName: "CANVAS", closest: () => null },
    preventDefault: () => { prevented++; } });
  assert.equal(prevented, 1, "Space on card background must prevent scrolling");
  assert.deepEqual(calls, [["press", 1]], "Space on card background must toggle playback");
});

test("release message stops the tick rAF, timers and AudioContext", () => {
  assert.match(walkmanHtml, /action\s*===\s*["']release["']|case\s+["']release["']/,
    "message handler must handle {type:'walkman', action:'release'}");
  const handlerAt = walkmanHtml.indexOf("addEventListener('message'");
  assert.ok(handlerAt >= 0, "message listener missing");
  const handler = walkmanHtml.slice(handlerAt, handlerAt + 1200);
  assert.match(handler, /e\.source\s*!==\s*window\.parent/, "message handler must accept only its parent frame");
  assert.match(handler, /walkmanPlayer\.release\s*\(|\brelease\s*\(/, "release message must call release()");

  const releaseFn = extractObject(walkmanHtml, "function release()");
  assert.match(releaseFn, /stopTick\s*\(/, "release must stop the shared tick animation frame");
  const stopFn = extractObject(walkmanHtml, "function stopTick()");
  assert.match(stopFn, /cancelAnimationFrame\s*\(/, "stopping the tick must cancel its rAF");
  assert.match(releaseFn, /clearTimeout\s*\(|clearInterval\s*\(/, "release must clear timers");
  assert.match(releaseFn, /AudioContext|audioCtx|audioContext/i, "release must handle the AudioContext");
  assert.match(releaseFn, /\.close\s*\(/, "release must close the AudioContext");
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

// ─── Host frame sizing and card version ─────────────────────────────────────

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
