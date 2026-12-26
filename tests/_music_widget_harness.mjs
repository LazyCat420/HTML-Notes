// Shared fake browser for running the REAL musicPlayerWidget from widgets.js
// in node: fake Alpine (captures the factory), Audio, EventSource,
// localStorage and a recording fetch. Used by the music widget behaviour tests.

import assert from "node:assert/strict";
import { mock } from "node:test";
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { dirname, join } from "node:path";

const here = dirname(fileURLToPath(import.meta.url));
const widgetsJs = readFileSync(join(here, "..", "app", "static", "js", "widgets.js"), "utf8");
const walkmanSizeJs = readFileSync(join(here, "..", "app", "static", "js", "walkman-size.js"), "utf8");

export class FakeAudio {
  constructor() { this.listeners = {}; this.paused = true; this._src = ""; this.volume = 1; this.currentTime = 0; }
  get src() { return this._src; }
  set src(v) { this._src = v; if (!v) this.paused = true; }
  addEventListener(t, f) { (this.listeners[t] ||= []).push(f); }
  emit(t) { (this.listeners[t] || []).forEach(f => f({})); }
  play() { this.paused = false; this.emit("play"); return Promise.resolve(); }
  pause() { if (!this.paused) { this.paused = true; this.emit("pause"); } }
}

export const streams = [];
export class FakeEventSource {
  constructor(url) { this.url = url; this.listeners = {}; this.closed = false; streams.push(this); }
  addEventListener(t, f) { (this.listeners[t] ||= []).push(f); }
  fire(t, data) { (this.listeners[t] || []).forEach(f => f({ data: JSON.stringify(data) })); }
  close() { this.closed = true; }
}

export function loadFactory(component = "musicPlayerWidget", { fetch: customFetch } = {}) {
  const registry = {};
  let onInit = null;
  const fakeDocument = {
    addEventListener(ev, cb) { if (ev === "alpine:init") onInit = cb; },
    createElement() { return {}; },
    head: { appendChild() {} },
  };
  const fakeAlpine = { data(name, factory) { registry[name] = factory; } };
  const store = new Map();
  const fetchCalls = [];
  const fakeWindow = {
    location: { hostname: "nas", href: "http://nas/" },
    open() { return null; },
    // The component listens for hn:mute / hn:theme on window since the
    // walkman card landed; without these every mount() threw. A real registry
    // (not no-ops) lets the CRT tests dispatch postMessage events.
    _listeners: {},
    addEventListener(t, f) { (this._listeners[t] ||= []).push(f); },
    removeEventListener(t, f) {
      const l = this._listeners[t];
      if (l) { const i = l.indexOf(f); if (i >= 0) l.splice(i, 1); }
    },
    emit(t, ev) { (this._listeners[t] || []).slice().forEach(f => f(ev)); },
    dispatchEvent() {},
  };
  const env = {
    document: fakeDocument, Alpine: fakeAlpine, window: fakeWindow,
    Audio: FakeAudio, EventSource: FakeEventSource,
    // init() starts the 250 ms walkman state push (setInterval). Tests never
    // destroy() the widget, so an un-unref'd interval kept node alive forever
    // once mount() stopped throwing. unref: the timer still fires, it just no
    // longer pins the process.
    setInterval: (fn, ms, ...args) => { const t = setInterval(fn, ms, ...args); t.unref?.(); return t; },
    localStorage: { getItem: k => store.get(k) ?? null, setItem: (k, v) => store.set(k, String(v)), removeItem: k => store.delete(k) },
    fetch: customFetch || (async (url, opts = {}) => {
      fetchCalls.push({ url, method: opts.method || "GET", body: opts.body ? JSON.parse(opts.body) : null });
      return { ok: false, json: async () => ({}) };
    }),
  };
  new Function("window", walkmanSizeJs)(fakeWindow);
  const run = new Function(...Object.keys(env), widgetsJs);
  run(...Object.values(env));
  onInit();
  return { factory: registry[component], registry, window: fakeWindow, fetchCalls, store };
}

export async function mount(factory, genre) {
  const w = factory({ genre, autoplay: true, base: "http://svc" });
  w.$el = { dataset: {} };
  await w.init();
  return w;
}

export function withTimers(fn) {
  return async () => {
    mock.timers.enable({ apis: ["setTimeout"] });
    try {
      await fn();
    } finally {
      mock.timers.reset();
    }
  };
}

export function extractObject(source, marker) {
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

