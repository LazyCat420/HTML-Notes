// Queue rows are keyboard buttons; playback progress must not rebuild them
// under a focused row, and a library rebuild must keep the same track focused.
import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";
import vm from "node:vm";

const here = dirname(fileURLToPath(import.meta.url));
const walkmanHtml = readFileSync(
  join(here, "..", "app", "static", "walkman", "player.html"), "utf8");

const queueStart = walkmanHtml.indexOf("function esc(x){");
const queueEnd = walkmanHtml.indexOf("function toggleQueue(", queueStart);
const keyStart = walkmanHtml.indexOf("$('qrows').addEventListener('keydown', e => {");
const keyEnd = walkmanHtml.indexOf("$('qshuffle').addEventListener", keyStart);
assert.ok(queueStart >= 0 && queueEnd > queueStart && keyStart >= 0 && keyEnd > keyStart,
  "queue rendering or keydown source missing");

function makeRowNode(html, doc) {
  const attr = (name) => (html.match(new RegExp(`${name}="([^"]*)"`)) || [])[1] || "";
  const classes = new Set((html.match(/class="([^"]*)"/) || ["", ""])[1].split(/\s+/).filter(Boolean));
  const mark = { textContent: (html.match(/<i>(.*?)<\/i>/) || ["", ""])[1] };
  const node = {
    dataset: { i: attr("data-i"), key: attr("data-key") },
    mark,
    classList: {
      toggle(cls, on) { on ? classes.add(cls) : classes.delete(cls); },
      contains: cls => classes.has(cls),
    },
    querySelector: sel => (sel === "i" ? mark : null),
    closest: sel => (sel === ".row" || sel === "#qrows .row" ? node : null),
    focus() { doc.activeElement = node; },
  };
  return node;
}

function makeQueueHarness(library, title, id = "") {
  const doc = { activeElement: null };
  const handlers = {};
  let rendered = "";
  let writes = 0;
  let nodes = [];
  const rows = {
    dataset: {},
    get innerHTML() { return rendered; },
    set innerHTML(value) {
      writes += 1;
      rendered = value;
      nodes = [...value.matchAll(/<div class="row[^"]*"[^>]*>.*?<\/div>/g)]
        .map(match => makeRowNode(match[0], doc));
    },
    querySelectorAll: sel => (sel === ".row" ? nodes : []),
    addEventListener(type, fn) { (handlers[type] ||= []).push(fn); },
  };
  const buttons = {
    qshuffle: { classList: { toggle() {} }, setAttribute() {} },
    qendless: { classList: { toggle() {} }, setAttribute() {} },
  };
  const qsearch = { value: "" };
  const loaded = [];
  const context = {
    released: false,
    document: doc,
    state: {
      library,
      id,
      title,
      shuffle: false,
      endless: false,
    },
    $: id => (id === "qrows" ? rows : id === "qsearch" ? qsearch : buttons[id]),
    click: () => {},
    load: i => loaded.push(i),
  };
  vm.runInNewContext(
    `${walkmanHtml.slice(queueStart, queueEnd)}\n${walkmanHtml.slice(keyStart, keyEnd)}\nthis.renderQueue = renderQueue;`,
    context,
  );
  return {
    context, doc, handlers, loaded,
    get nodes() { return nodes; },
    get writes() { return writes; },
  };
}

test("playback updates keep queue row focus and keyboard activation", () => {
  const h = makeQueueHarness([
    { artist: "Artist A", title: "Track 1" },
    { artist: "Artist B", title: "Track 2" },
  ], "Artist A — Track 1");
  h.context.renderQueue();
  assert.equal(h.writes, 1, "initial render writes the row list");
  assert.equal(h.nodes.length, 2);
  const focused = h.nodes[1];
  focused.focus();
  assert.equal(h.doc.activeElement, focused);

  h.context.state.title = "Artist B — Track 2";
  h.context.renderQueue();
  assert.equal(h.writes, 1, "a playback-only update must reuse row nodes");
  assert.equal(h.doc.activeElement, focused, "the focused row must survive the update");
  assert.equal(focused.classList.contains("cur"), true);
  assert.equal(focused.mark.textContent, ">");
  assert.equal(h.nodes[0].classList.contains("cur"), false);

  const ev = {
    key: "Enter", target: focused,
    preventDefault() {}, stopPropagation() {},
  };
  assert.equal(h.handlers.keydown.length, 1);
  h.handlers.keydown[0](ev);
  assert.deepEqual(h.loaded, [1], "keyboard activation selects the still-focused row");

  h.context.state.library = [
    { artist: "Artist N", title: "New" },
    { artist: "Artist A", title: "Track 1" },
    { artist: "Artist B", title: "Track 2" },
  ];
  h.context.renderQueue();
  assert.equal(h.writes, 2, "a library change rebuilds the row list");
  assert.ok(h.doc.activeElement && h.doc.activeElement !== focused, "focus moved to the rebuilt node");
  assert.equal(h.doc.activeElement.dataset.key, "Artist B — Track 2",
    "library rebuild keeps focus on the corresponding track");
});

test("library rebuild keeps focus on the same track id when labels match", () => {
  const sameLabel = { artist: "Same Artist", title: "Same Song" };
  const h = makeQueueHarness([
    { id: "a", ...sameLabel },
    { id: "b", ...sameLabel },
  ], "Same Artist — Same Song", "b");
  h.context.renderQueue();
  assert.equal(h.nodes[0].dataset.key, "id:a");
  assert.equal(h.nodes[1].dataset.key, "id:b");
  assert.equal(h.nodes[0].classList.contains("cur"), false,
    "the identically labelled non-playing row is not current");
  assert.equal(h.nodes[1].classList.contains("cur"), true,
    "only the playing recording is marked current");
  assert.equal(h.nodes[0].mark.textContent, "1");
  assert.equal(h.nodes[1].mark.textContent, ">");
  const focused = h.nodes[1];
  focused.focus();

  h.context.state.library = [
    { id: "z", ...sameLabel },
    { id: "a", ...sameLabel },
    { id: "b", ...sameLabel },
  ];
  h.context.renderQueue();
  assert.equal(h.doc.activeElement.dataset.key, "id:b",
    "focus stays on the second recording after the rebuild");
  assert.equal(h.nodes[0].classList.contains("cur"), false);
  assert.equal(h.nodes[1].classList.contains("cur"), false);
  assert.equal(h.nodes[2].classList.contains("cur"), true,
    "rebuilt duplicate label still highlights only the playing id");

  const ev = {
    key: "Enter", target: h.doc.activeElement,
    preventDefault() {}, stopPropagation() {},
  };
  h.handlers.keydown[0](ev);
  assert.deepEqual(h.loaded, [2], "Enter plays the originally focused recording");
});

test("load emits the selected track id with the displayed library mode", () => {
  const loadStart = walkmanHtml.indexOf("function load(i){");
  const loadEnd = walkmanHtml.indexOf("function press(i){", loadStart);
  assert.ok(loadStart >= 0 && loadEnd > loadStart, "load source missing");
  const emitted = [];
  const context = {
    released: false,
    queueOpen: false,
    DRIVEN: false,
    state: {
      library: [{ id: "b", artist: "Artist", title: "Song", duration: 120 }],
      libraryMode: "history",
      playing: false,
      id: "",
      title: "",
      artist: "",
      duration: 0,
      position: 0,
    },
    lampOn() {},
    drawScreen() {},
    ensureTick() {},
    renderQueue() {},
    trackId: t => (t && t.id != null ? String(t.id) : ""),
    emit: msg => emitted.push(msg),
  };
  vm.runInNewContext(`${walkmanHtml.slice(loadStart, loadEnd)}\nthis.load = load;`, context);
  context.load(0);
  assert.equal(emitted.length, 1);
  assert.equal(emitted[0].action, "select");
  assert.equal(emitted[0].index, 0);
  assert.equal(emitted[0].id, "b");
  assert.equal(emitted[0].libraryMode, "history");
  assert.equal(context.state.id, "b");
});
