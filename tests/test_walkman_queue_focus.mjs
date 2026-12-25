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

test("playback updates keep queue row focus and keyboard activation", () => {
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
      library: [
        { artist: "Artist A", title: "Track 1" },
        { artist: "Artist B", title: "Track 2" },
      ],
      title: "Artist A — Track 1",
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
  context.renderQueue();
  assert.equal(writes, 1, "initial render writes the row list");
  assert.equal(nodes.length, 2);
  const focused = nodes[1];
  focused.focus();
  assert.equal(doc.activeElement, focused);

  context.state.title = "Artist B — Track 2";
  context.renderQueue();
  assert.equal(writes, 1, "a playback-only update must reuse row nodes");
  assert.equal(doc.activeElement, focused, "the focused row must survive the update");
  assert.equal(focused.classList.contains("cur"), true);
  assert.equal(focused.mark.textContent, ">");
  assert.equal(nodes[0].classList.contains("cur"), false);

  const ev = {
    key: "Enter", target: focused,
    preventDefault() {}, stopPropagation() {},
  };
  assert.equal(handlers.keydown.length, 1);
  handlers.keydown[0](ev);
  assert.deepEqual(loaded, [1], "keyboard activation selects the still-focused row");

  context.state.library = [
    { artist: "Artist N", title: "New" },
    { artist: "Artist A", title: "Track 1" },
    { artist: "Artist B", title: "Track 2" },
  ];
  context.renderQueue();
  assert.equal(writes, 2, "a library change rebuilds the row list");
  assert.ok(doc.activeElement && doc.activeElement !== focused, "focus moved to the rebuilt node");
  assert.equal(doc.activeElement.dataset.key, "Artist B — Track 2",
    "library rebuild keeps focus on the corresponding track");
});
