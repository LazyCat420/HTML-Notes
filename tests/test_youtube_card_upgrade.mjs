import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { dirname, join } from "node:path";
import vm from "node:vm";

const here = dirname(fileURLToPath(import.meta.url));
const helperSource = readFileSync(join(here, "..", "app", "static", "js", "youtube-card-upgrade.js"), "utf8");

function makeElement(tag) {
  const attrs = new Map();
  const classes = new Set();
  return {
    tag,
    id: "",
    className: "",
    innerHTML: "",
    children: [],
    parentNode: null,
    attrs,
    classList: {
      add: name => classes.add(name),
      contains: name => classes.has(name),
    },
    getAttribute(name) { return attrs.has(name) ? attrs.get(name) : null; },
    setAttribute(name, value) { attrs.set(name, String(value)); },
    hasAttribute(name) { return attrs.has(name); },
    get src() { return attrs.get("src") || ""; },
  };
}

function loadHelper() {
  const window = {};
  const document = { createElement: makeElement };
  vm.runInNewContext(helperSource, { window, document });
  return window.YouTubeCardUpgrade;
}

function makeWidget(xdata, { iframe = true, titleChip = true } = {}) {
  const widget = makeElement("div");
  widget.id = "yt-1";
  widget.children = [{}, {}];
  widget.setAttribute("x-data", xdata);
  const iframeEl = iframe ? makeElement("iframe") : null;
  if (iframeEl) {
    iframeEl.setAttribute("x-ref", "crt");
    iframeEl.setAttribute(":src", "'/static/crt/player.html?v=2'");
    iframeEl.setAttribute("src", "/static/crt/player.html?v=2");
  }
  const chip = titleChip ? makeElement("div") : null;
  widget.querySelector = selector => {
    if (selector === 'iframe[x-ref="crt"]' || selector === "iframe") return iframeEl;
    if (selector === '[x-text="title"]') return chip;
    return null;
  };
  const parent = { replaced: null, replaceChild(newEl, oldEl) { this.replaced = { newEl, oldEl }; return oldEl; } };
  widget.parentNode = parent;
  return { widget, iframeEl, chip, parent };
}

test("saved v2 YouTube cards upgrade their iframe binding in place", () => {
  const helper = loadHelper();
  const xdata = 'youtubePlayerWidget("abc123DEF45", "T, x", ["bbbbbbbbbbb"], "lofi, beats")';
  const { widget, iframeEl, chip, parent } = makeWidget(xdata);
  const returned = helper.upgradeYoutubeWidget(widget);
  assert.equal(returned, widget, "in-place upgrade must keep the Alpine component");
  assert.equal(parent.replaced, null);
  assert.equal(iframeEl.getAttribute(":src"), "'/static/crt/player.html?v=3'");
  assert.equal(iframeEl.getAttribute("src"), "/static/crt/player.html?v=3");
  assert.equal(iframeEl.getAttribute("title"), "YouTube video widget");
  assert.ok(chip.classList.contains("tv-title-chip"));
});

test("legacy YouTube cards rebuild with candidates and search query preserved", () => {
  const helper = loadHelper();
  const xdata = "youtubePlayerWidget('old_video_id', 'Old Title')";
  const { widget, parent } = makeWidget(xdata);
  const result = helper.upgradeYoutubeWidget(widget);
  assert.equal(result, parent.replaced.newEl);
  assert.equal(parent.replaced.oldEl, widget);
  assert.equal(result.getAttribute("x-data"), 'youtubePlayerWidget("old_video_id", "Old Title", [], "")');
  assert.match(result.innerHTML, /\/static\/crt\/player\.html\?v=3/);
  assert.match(result.innerHTML, /tv-title-chip/);
  assert.equal(result.getAttribute(":style"), "{ height: tvHeight + 'px' }");
});

test("widget argument parsing keeps commas inside quoted strings and arrays", () => {
  const helper = loadHelper();
  const { widget } = makeWidget(
    'youtubePlayerWidget("abc123DEF45", "T, with comma", ["bbbbbbbbbbb", "ccccccccccc"], "lofi, beats")'
  );
  const args = JSON.parse(JSON.stringify(helper.readWidgetArgs(widget)));
  assert.deepEqual(args, {
    videoId: "abc123DEF45",
    title: "T, with comma",
    candidates: ["bbbbbbbbbbb", "ccccccccccc"],
    searchQuery: "lofi, beats",
  });
});
