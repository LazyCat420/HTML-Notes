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
    title: "",
    innerHTML: "",
    get outerHTML() { return `<${this.tag} class="${this.className}" title="${this.title}">${this.innerHTML}</${this.tag}>`; },
    textContent: "",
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
    remove() {},
    get src() { return attrs.get("src") || ""; },
  };
}

function loadHelper() {
  const window = {};
  const document = { createElement: makeElement };
  vm.runInNewContext(helperSource, { window, document });
  return window.YouTubeCardUpgrade;
}

function makeWidget(xdata, { iframe = true, heading = "", iframeSrc = "/static/crt/player.html?v=2" } = {}) {
  const widget = makeElement("div");
  widget.id = "yt-1";
  widget.setAttribute("x-data", xdata);
  const nodes = [];
  if (heading) {
    const h3 = makeElement("h3");
    h3.textContent = heading;
    nodes.push(h3);
  }
  const iframeEl = iframe ? makeElement("iframe") : null;
  if (iframeEl) {
    iframeEl.setAttribute("x-ref", "crt");
    iframeEl.setAttribute(":src", "'/static/crt/player.html?v=2'");
    iframeEl.setAttribute("src", iframeSrc);
    nodes.push(iframeEl);
  }
  if (iframeEl) {
    const chip = makeElement("div");
    nodes.push(chip);
  }
  widget.children = nodes;
  for (const node of nodes) {
    node.remove = () => {
      const index = widget.children.indexOf(node);
      if (index >= 0) widget.children.splice(index, 1);
    };
  }
  widget.querySelector = selector => {
    if (selector === 'iframe[x-ref="crt"]' || selector === "iframe") return iframeEl;
    if (selector === "h3") return nodes.find(node => node.tag === "h3") || null;
    return null;
  };
  widget.insertBefore = (newEl, refEl) => {
    const index = widget.children.indexOf(refEl);
    if (index < 0) widget.children.push(newEl);
    else widget.children.splice(index, 0, newEl);
    newEl.parentNode = widget;
    return newEl;
  };
  const parent = { replaced: null, replaceChild(newEl, oldEl) { this.replaced = { newEl, oldEl }; return oldEl; } };
  widget.parentNode = parent;
  return { widget, iframeEl, parent };
}

test("saved v2 cards keep their iframe and drop old overlay children in place", () => {
  const helper = loadHelper();
  const xdata = 'youtubePlayerWidget("abc123DEF45", "T, x", ["bbbbbbbbbbb"], "lofi, beats")';
  const { widget, iframeEl, parent } = makeWidget(xdata);
  const returned = helper.upgradeYoutubeWidget(widget);
  assert.equal(returned, widget, "in-place upgrade must keep the Alpine component");
  assert.equal(parent.replaced, null);
  assert.equal(iframeEl.getAttribute(":src"), "'/static/crt/player.html?v=3'");
  assert.equal(iframeEl.getAttribute("src"), "/static/crt/player.html?v=3");
  assert.equal(iframeEl.getAttribute("title"), "YouTube video widget");
  assert.equal(iframeEl.className, "w-full flex-1 min-h-0 border-none block");
  assert.equal(widget.children.length, 2, "only the drag bar and player iframe remain");
  assert.ok(widget.children[0].className.includes("tv-drag-bar"));
  assert.equal(widget.children[1], iframeEl);
});

test("in-place upgrades and legacy rebuilds share one TV drag header", () => {
  const helper = loadHelper();
  const saved = makeWidget('youtubePlayerWidget("abc123DEF45", "T")');
  helper.upgradeYoutubeWidget(saved.widget);
  const inPlaceHeader = saved.widget.children[0];
  const legacy = makeWidget("youtubePlayerWidget('old', 'Old')");
  const rebuilt = helper.upgradeYoutubeWidget(legacy.widget);
  const rebuiltHeader = rebuilt.innerHTML.match(/<div class="widget-header tv-drag-bar"[\s\S]*?<\/div>/)[0];
  assert.equal(inPlaceHeader.outerHTML, rebuiltHeader, "both recovery paths must emit the same header");
});

test("legacy rebuilds preserve candidates, search query and drop overlays", () => {
  const helper = loadHelper();
  const xdata = "youtubePlayerWidget('old_video_id', 'Old Title', ['bbbbbbbbbbb', 'ccccccccccc'], 'lofi, beats')";
  const { widget, parent } = makeWidget(xdata);
  const result = helper.upgradeYoutubeWidget(widget);
  assert.equal(result, parent.replaced.newEl);
  assert.equal(parent.replaced.oldEl, widget);
  assert.equal(result.getAttribute("x-data"),
    'youtubePlayerWidget("old_video_id", "Old Title", ["bbbbbbbbbbb","ccccccccccc"], "lofi, beats")');
  assert.match(result.innerHTML, /widget-header tv-drag-bar/);
  assert.match(result.innerHTML, /tv-drag-label">TV/);
  assert.match(result.innerHTML, /\/static\/crt\/player\.html\?v=3/);
  assert.equal((result.innerHTML.match(/<iframe\b/g) || []).length, 1);
  assert.doesNotMatch(result.innerHTML, /x-text="title"|close-widget-btn|<button|ctl-vote/,
    "legacy title, close and feedback overlays must not be rebuilt over the video");
  assert.equal(result.getAttribute(":style"), "{ height: tvHeight + 'px' }");
});

test("stripped x-data rebuilds from the embed URL and heading", () => {
  const helper = loadHelper();
  const { widget, parent } = makeWidget("", {
    heading: "Concert",
    iframeSrc: "https://www.youtube.com/embed/abc123DEF45?autoplay=1",
  });
  const result = helper.upgradeYoutubeWidget(widget);
  assert.equal(result, parent.replaced.newEl);
  assert.equal(result.getAttribute("x-data"),
    'youtubePlayerWidget("abc123DEF45", "Concert", [], "")');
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
