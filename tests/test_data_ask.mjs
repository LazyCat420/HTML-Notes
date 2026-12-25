// The canvas as an input device: any element carrying data-ask="<utterance>"
// is a one-click follow-up. ONE capture-phase handler on #live-canvas turns
// the click into HN.ask(); a sandboxed map iframe reaches the same entry via
// postMessage({type:'hn-ask'}). Source-level pins, like test_envelope.mjs.
import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { dirname, join } from "node:path";

const here = dirname(fileURLToPath(import.meta.url));
const staticDir = join(here, "..", "app", "static");
const indexJs = readFileSync(join(staticDir, "index.js"), "utf8");
const indexCss = readFileSync(join(staticDir, "index.css"), "utf8");

test("one delegated capture-phase click handler resolves [data-ask]", () => {
  const i = indexJs.indexOf('closest?.("[data-ask]")');
  assert.ok(i > 0, "no [data-ask] resolver");
  const around = indexJs.slice(Math.max(0, i - 600), i + 900);
  assert.match(around, /addEventListener\("click",[\s\S]*?,\s*true\)/, "must be capture phase");
  assert.match(around, /HN\.ask\(/, "the click must go through HN.ask");
  assert.match(around, /preventDefault\(\)/, "a data-ask on a link must not navigate");
});

test("HN.ask takes options and only clears focus when not asked to keep it", () => {
  assert.match(indexJs, /window\.HN\.ask = function \(text, opts\)/);
  assert.match(indexJs, /if \(!opts\.keepFocus\) state\.focusWidgetId = null;/);
});

test("the sandboxed-iframe ask is accepted only from a canvas frame with an opaque origin", () => {
  const i = indexJs.indexOf('"hn-ask"');
  assert.ok(i > 0, "no hn-ask message listener");
  const around = indexJs.slice(Math.max(0, i - 400), i + 800);
  assert.match(around, /e\.origin !== "null"/, "must require the opaque sandbox origin");
  assert.match(around, /contentWindow === e\.source/, "must require a canvas iframe as the source");
});

test("Alpine-bound :data-ask survives DOMPurify", () => {
  const cfg = indexJs.slice(indexJs.indexOf("CANVAS_DOMPURIFY_CONFIG = {"), indexJs.indexOf("FORCE_BODY: true"));
  assert.ok(cfg.includes("':data-ask'"), "':data-ask' must be in ADD_ATTR");
});

test("asks look clickable", () => {
  assert.match(indexCss, /\[data-ask\]\s*\{[^}]*cursor:\s*pointer/);
});

const LEGACY_LINKED_ROW = [
  '<li class="data-card-item flex items-start gap-3">',
  '  <div class="flex-grow min-w-0">',
  '    <span class="text-sm font-semibold text-white leading-snug" data-ask="tell me more about Fed holds rates" data-ask-focus="1" tabindex="0" role="button" title="Ask about this">Fed holds rates</span>',
  '    <p class="text-xs text-slate-300 leading-relaxed mt-0.5 line-clamp-6">d</p>',
  '    <a href="https://r.com/a" target="_blank" rel="noopener" class="item-source text-[0.65rem] text-purple-300/70 hover:text-purple-200 hover:underline truncate">r.com ↗</a>',
  '  </div>',
  '</li>',
].join("\n");

const LEGACY_UNLINKED_ROW = [
  '<li class="data-card-item flex items-start gap-3">',
  '  <div class="flex-grow min-w-0">',
  '    <span class="text-sm font-semibold text-white leading-snug" data-ask="tell me more about No source" data-ask-focus="1" tabindex="0" role="button" title="Ask about this">No source</span>',
  '  </div>',
  '</li>',
].join("\n");

function loadNormalizeLegacyCardTitles() {
  const start = indexJs.indexOf("function normalizeLegacyCardTitles(");
  assert.ok(start > 0, "normalizeLegacyCardTitles helper missing");
  const end = indexJs.indexOf("window.WidgetManager = {", start);
  assert.ok(end > start, "could not find end of normalizeLegacyCardTitles");
  return new Function(`${indexJs.slice(start, end)}; return normalizeLegacyCardTitles;`)();
}

test("legacy linked data-card title spans restore as source anchors; unlinked rows keep data-ask", () => {
  const normalize = loadNormalizeLegacyCardTitles();
  const linked = normalize(LEGACY_LINKED_ROW);
  assert.match(
    linked,
    /<a href="https:\/\/r\.com\/a" target="_blank" rel="noopener" class="text-sm font-semibold text-white leading-snug hover:text-purple-200 hover:underline">Fed holds rates<\/a>/,
    "linked title must become the same source anchor the server renders",
  );
  assert.doesNotMatch(linked, /data-ask/, "linked title must not keep data-ask");
  assert.match(linked, /class="item-source/, "the source affordance should remain in the row");

  const unlinked = normalize(LEGACY_UNLINKED_ROW);
  assert.match(
    unlinked,
    /<span[^>]*data-ask="tell me more about No source"[^>]*data-ask-focus="1"[^>]*>No source<\/span>/,
    "genuinely unlinked titles must keep their follow-up ask",
  );

  const mixed = normalize(LEGACY_LINKED_ROW + LEGACY_UNLINKED_ROW);
  assert.equal((mixed.match(/data-ask="/g) || []).length, 1, "only the unlinked row should retain data-ask");

  const dollarTitle = normalize(LEGACY_LINKED_ROW.replaceAll("Fed holds rates", () => "Price $&amp; fees"));
  assert.match(dollarTitle, /<a href="https:\/\/r\.com\/a"[^>]*>Price \$&amp; fees<\/a>/, "title text must be inserted literally");
});

test("dismissed-widget local restoration normalizes legacy linked card titles", async () => {
  const normalize = loadNormalizeLegacyCardTitles();
  const wmStart = indexJs.indexOf("window.WidgetManager = {");
  const wmEnd = indexJs.indexOf("// ─── LEGO: WIDGET LAYOUT", wmStart);
  assert.ok(wmStart > 0 && wmEnd > wmStart, "WidgetManager block missing");
  const wmSrc = indexJs.slice(wmStart, wmEnd);

  const store = new Map();
  const localStorageMock = {
    getItem: (k) => store.get(k) ?? null,
    setItem: (k, v) => store.set(k, String(v)),
    removeItem: (k) => store.delete(k),
  };
  let parsedHtml = null;
  const restoredNode = { id: "widget-restored" };
  class FakeDOMParser {
    parseFromString(html) {
      parsedHtml = html;
      return { body: { firstElementChild: restoredNode } };
    }
  }
  const grid = { prepended: null, prepend(node) { this.prepended = node; } };
  const documentMock = {
    getElementById: () => null,
    querySelector: (sel) => (sel === "#dashboard-grid" ? grid : null),
  };
  const windowMock = { HN: { getSessionId: () => "" } };
  const makeWm = new Function(
    "window", "localStorage", "document", "DOMParser", "requestAnimationFrame",
    "teardownWidget", "fetch", "normalizeLegacyCardTitles",
    `${wmSrc}; return window.WidgetManager;`,
  );
  const wm = makeWm(windowMock, localStorageMock, documentMock, FakeDOMParser,
    (cb) => cb(), () => {}, undefined, normalize);
  wm.closedStack = [{
    id: "widget-restored",
    title: "Legacy card",
    widget_type: "data_card",
    html: LEGACY_LINKED_ROW,
  }];

  const ok = await wm.restore("widget-restored");
  assert.equal(ok, true);
  assert.equal(grid.prepended, restoredNode, "local restore must prepend the parsed widget");
  assert.match(
    parsedHtml,
    /<a href="https:\/\/r\.com\/a" target="_blank" rel="noopener" class="text-sm font-semibold text-white leading-snug hover:text-purple-200 hover:underline">Fed holds rates<\/a>/,
    "dismissed-widget restore must pass normalized HTML to the parser",
  );
  assert.doesNotMatch(parsedHtml, /data-ask=/, "restored linked title must not keep data-ask");
});

test("history and server-restored canvases normalize legacy titles through sanitizeCanvasHtml", () => {
  const sanitizeAt = indexJs.indexOf("function sanitizeCanvasHtml(");
  assert.ok(sanitizeAt > 0, "sanitizeCanvasHtml missing");
  const sanitizeSrc = indexJs.slice(sanitizeAt, indexJs.indexOf("window.__hnSanitizeCanvasHtml", sanitizeAt));
  assert.match(sanitizeSrc, /normalizeLegacyCardTitles\(dirty \|\| ""\)/);
  assert.match(sanitizeSrc, /DOMPurify\.sanitize\(normalizeLegacyCardTitles\(dirty \|\| ""\), CANVAS_DOMPURIFY_CONFIG\)/);

  const reconcileAt = indexJs.indexOf("function reconcileCanvas(");
  assert.ok(reconcileAt > 0, "reconcileCanvas missing");
  assert.match(indexJs.slice(reconcileAt, reconcileAt + 250), /sanitizeCanvasHtml\(rawHtml\)/);

  const historyAt = indexJs.indexOf("async function loadHistory()");
  const historySrc = indexJs.slice(historyAt, indexJs.indexOf("function getCleanedCanvasHtml", historyAt));
  assert.match(historySrc, /sanitizeCanvasHtml\(gridElement\.outerHTML\)/);
  assert.match(historySrc, /sanitizeCanvasHtml\(htmlOnly\)/);

  const wmAt = indexJs.indexOf("window.WidgetManager = {");
  const wmSrc = indexJs.slice(wmAt, indexJs.indexOf("// ─── LEGO: WIDGET LAYOUT", wmAt));
  assert.match(wmSrc, /window\.HN\.paintCanvas\(data\.content, data\.version(?:\s*,|\s*\))/);
  assert.match(wmSrc, /normalizeLegacyCardTitles\(entry\.html\)/);
});

test("delegated data-ask click and keyboard handlers ignore explicit anchors", () => {
  const clickAt = indexJs.indexOf('canvas.addEventListener("click", (e) => {');
  const clickEnd = indexJs.indexOf('canvas.addEventListener("keydown"', clickAt);
  assert.ok(clickAt > 0 && clickEnd > clickAt, "click handler block missing");
  assert.match(
    indexJs.slice(clickAt, clickEnd),
    /e\.target\.closest\?\.\("a\[href\]"\) && !e\.target\.closest\?\.\("\.hn-ask-chip"\)\) return;/,
  );

  const keyAt = indexJs.indexOf('canvas.addEventListener("keydown", (e) => {');
  const keyEnd = indexJs.indexOf('window.addEventListener("message"', keyAt);
  assert.ok(keyAt > 0 && keyEnd > keyAt, "keydown handler block missing");
  assert.match(
    indexJs.slice(keyAt, keyEnd),
    /e\.target\.closest\?\.\("a\[href\]"\) && !e\.target\.closest\?\.\("\.hn-ask-chip"\)\) return;/,
  );
});
