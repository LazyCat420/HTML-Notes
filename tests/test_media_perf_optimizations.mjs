import assert from "node:assert/strict";
import { existsSync, readFileSync, statSync } from "node:fs";
import { dirname, join } from "node:path";
import { test } from "node:test";
import { fileURLToPath } from "node:url";
import vm from "node:vm";
import { loadFactory } from "./_music_widget_harness.mjs";

const here = dirname(fileURLToPath(import.meta.url));
const rootDir = join(here, "..");
const staticDir = join(rootDir, "app", "static");

const walkmanHtml = readFileSync(join(staticDir, "walkman", "player.html"), "utf8");
const crtHtml = readFileSync(join(staticDir, "crt", "player.html"), "utf8");
const indexJs = readFileSync(join(staticDir, "index.js"), "utf8");
const indexHtml = readFileSync(join(staticDir, "index.html"), "utf8");
const railJs = readFileSync(join(staticDir, "js", "rail-3d-icons.js"), "utf8");

test("Walkman uses the shared vendor model-viewer.min.js + studio.hdr with no duplicates", () => {
  assert.ok(existsSync(join(staticDir, "vendor", "model-viewer.min.js")));
  assert.ok(existsSync(join(staticDir, "vendor", "studio.hdr")));
  assert.ok(!existsSync(join(staticDir, "walkman", "model-viewer.min.js")), "duplicate walkman model-viewer must be removed");
  assert.ok(!existsSync(join(staticDir, "walkman", "models", "studio.hdr")), "duplicate walkman studio.hdr must be removed");
  assert.ok(!existsSync(join(staticDir, "crt", "model-viewer.min.js")), "duplicate crt model-viewer must be removed");
  assert.ok(!existsSync(join(staticDir, "crt", "models", "studio.hdr")), "duplicate crt studio.hdr must be removed");

  assert.ok(walkmanHtml.includes("/static/vendor/model-viewer.min.js"), "walkman must load shared vendor model-viewer.min.js");
  assert.ok(walkmanHtml.includes('environment-image="/static/vendor/studio.hdr"'), "walkman must use shared vendor studio.hdr");
  assert.ok(walkmanHtml.includes('shadow-intensity="0"'), "walkman must disable edge-on shadow pass");
  assert.ok(!walkmanHtml.includes('shadow-intensity="1"'), "walkman must not keep shadow-intensity=1");
  assert.ok(walkmanHtml.includes("data-src="), "walkman must defer model-viewer src via data-src");
  assert.ok(walkmanHtml.includes("media3dQueue"), "walkman must coordinate boot through parent media3dQueue");
});

test("2D TV card boots without model-viewer, poster or 3D queue", () => {
  assert.ok(!crtHtml.includes("<model-viewer") && !crtHtml.includes("/static/vendor/model-viewer"),
    "2D TV card must not load model-viewer");
  assert.ok(!crtHtml.includes("poster.webp"), "2D TV card must not depend on the 3D poster");
  assert.ok(!crtHtml.includes("media3dQueue"), "2D TV card must not queue behind the 3D cards");
  assert.ok(crtHtml.includes("emit({ action: 'ready' })"), "2D TV card keeps the ready handshake");
  assert.ok(crtHtml.includes("id=\"controls\""), "2D TV card keeps its own control row");
  assert.ok(crtHtml.includes("id=\"resize-grip\""), "2D TV card keeps its corner resize grip");
  assert.ok(crtHtml.includes("id=\"nosig-link\""), "2D TV card keeps the watch-on-YouTube fallback link");
});

test("Walkman ships a lightweight transparent WebP poster; the retired CRT poster is not referenced", () => {
  for (const rel of ["walkman/poster.webp", "crt/poster.webp"]) {
    const p = join(staticDir, rel);
    assert.ok(existsSync(p), `missing poster ${rel}`);
    const sz = statSync(p).size;
    assert.ok(sz > 4096 && sz < 100 * 1024, `poster ${rel} size ${sz}B out of expected range`);
  }
  assert.ok(walkmanHtml.includes('src="/static/walkman/poster.webp"'));
  assert.ok(!crtHtml.includes('src="/static/crt/poster.webp"'));
});

test("Walkman eliminates 60fps syncScreen thrashing, 4x backing store, and per-pixel shadowBlur", () => {
  assert.ok(!walkmanHtml.includes("BACKING = 4"), "4x LCD supersampling must be capped");
  assert.ok(!walkmanHtml.includes("ctx.shadowBlur"), "per-pixel Canvas2D shadowBlur must be removed");
  const tickStart = walkmanHtml.indexOf("function tick(now){");
  assert.ok(tickStart !== -1, "tick() must exist");
  const tickEnd = walkmanHtml.indexOf("document.addEventListener('visibilitychange'", tickStart);
  const tickBody = walkmanHtml.slice(tickStart, tickEnd);
  assert.ok(!tickBody.includes("syncScreen("), "tick() must never call syncScreen() on every animation frame");
  assert.ok(tickBody.includes("needsTick()"), "tick() must be demand-driven and stop when DRIVEN and idle");
});

test("CRT uses pre-baked noise frames with rAF and visibility gating instead of 40ms setInterval", () => {
  assert.ok(!crtHtml.includes("setInterval(drawNoise"), "CRT snow must not run an unconditional 40ms setInterval");
  assert.ok(crtHtml.includes("ensureNoiseFrames"), "CRT snow should pre-bake noise frames");
  assert.ok(crtHtml.includes("visibilitychange"), "CRT snow must pause when document is hidden");
  assert.ok(crtHtml.includes("IntersectionObserver"), "CRT snow must pause when scrolled offscreen");
});

test("rail-3d-icons exposes ref-counted setPaused and caches slot rects", () => {
  assert.ok(railJs.includes("setPaused(paused"), "Rail3DManager must support setPaused()");
  assert.ok(railJs.includes("_measureRects()"), "Rail3DManager must cache slot rects instead of per-tick getBoundingClientRect");
});

test("musicPlayerWidget skips walkmanLibrary() when walkmanLibDirty is false", async () => {
  const { factory } = loadFactory();
  const w = factory({ genre: "", autoplay: false });
  w.$el = { dataset: {} };
  await w.init();
  w.closeStream();
  const posted = [];
  w.$refs = { walkman: { contentWindow: { postMessage: (m) => posted.push(m) } } };
  w.onWalkmanLoad();

  let libCalls = 0;
  const origLib = w.walkmanLibrary.bind(w);
  w.walkmanLibrary = () => { libCalls++; return origLib(); };

  // Repeated state pushes without queue mutation must NOT re-scan the library
  w.pushWalkmanState();
  w.pushWalkmanState();
  assert.equal(libCalls, 0, "pushWalkmanLibrary must short-circuit when walkmanLibDirty is false");

  // Enqueuing a track marks dirty and pushes once
  w.enqueue([{ id: "abc12345678", title: "Test Song", artist: "Test Artist", duration: 180 }]);
  w.pushWalkmanState();
  assert.equal(libCalls, 1, "enqueue must mark walkmanLibDirty and push once");
  w.pushWalkmanState();
  assert.equal(libCalls, 1, "subsequent push must again skip library scan");
  w.destroy();
});

test("window.HN.media3dQueue serializes two concurrent 3D card boots and pauses/resumes Rail3D", async () => {
  const start = indexJs.indexOf("window.HN.media3dQueue = (function () {");
  assert.ok(start !== -1, "window.HN.media3dQueue missing in index.js");
  const end = indexJs.indexOf("})();", start) + 5;
  const snippet = indexJs.slice(start, end);

  const pauseLog = [];
  const sandbox = {
    window: {
      HN: {
        Rail3D: { setPaused: (paused, token) => pauseLog.push([paused, token]) },
      },
    },
    setTimeout,
    clearTimeout,
    requestAnimationFrame: (cb) => setTimeout(cb, 0),
  };
  vm.runInNewContext(snippet, sandbox);
  const q = sandbox.window.HN.media3dQueue;
  assert.ok(q && typeof q.enqueue === "function");

  let activeCount = 0;
  let maxConcurrent = 0;
  const order = [];
  let releaseFirst;

  const p1 = q.enqueue("walkman", (done) => {
    activeCount++;
    maxConcurrent = Math.max(maxConcurrent, activeCount);
    order.push("start:walkman");
    releaseFirst = () => { activeCount--; order.push("end:walkman"); done(); };
  });
  const p2 = q.enqueue("crt", (done) => {
    activeCount++;
    maxConcurrent = Math.max(maxConcurrent, activeCount);
    order.push("start:crt");
    setTimeout(() => { activeCount--; order.push("end:crt"); done(); }, 10);
  });

  // CRT must not start while Walkman is still booting
  assert.deepEqual(order, ["start:walkman"]);
  assert.deepEqual(pauseLog, [[true, "media3d"]]);

  releaseFirst();
  await Promise.all([p1, p2]);

  assert.equal(maxConcurrent, 1, "at most one 3D card may boot at a time");
  assert.deepEqual(order, ["start:walkman", "end:walkman", "start:crt", "end:crt"]);
  assert.deepEqual(pauseLog.at(-1), [false, "media3d"], "Rail3D must resume once queue drains");
});

test("SpeechRecognition wake-word guards isSecureContext and backs off instead of tight onend restart loop", () => {
  assert.ok(indexJs.includes("SpeechRecognition && window.isSecureContext"), "must guard SpeechRecognition on isSecureContext");
  assert.ok(indexJs.includes("recognition.onerror"), "must stop on fatal SpeechRecognition errors");
  assert.ok(indexJs.includes("wakeWordRapidFails"), "must back off and cap rapid consecutive restarts");
});

test("Round 1 cross-review fixes: lamps z-index, eager boot guard, CRT import fallback, volume push skips library scan", async () => {
  // R1-F3: Walkman lamps must sit above model-viewer (z-index:1)
  assert.match(walkmanHtml, /\.lamp\{[^}]*z-index:\s*2/, "Walkman .lamp overlays must paint above model-viewer");
  // R1-F4 & R2-F1: The Walkman sets loading=eager inside its boot slot, guards disconnect/pagehide, and re-enqueues on slow import
  for (const [name, html] of [["walkman", walkmanHtml]]) {
    assert.ok(html.includes("mv.setAttribute('loading', 'eager')"), `${name} must force eager load while owning boot slot`);
    assert.ok(html.includes("if (abandoned || !mv.isConnected) return;"), `${name} must ignore late import resolution after pagehide/disconnect`);
    assert.ok(html.includes("slotExpired && q"), `${name} must re-enqueue on late import after slot expiry instead of stranding on poster`);
  }
  // The 2D TV card has no model import path; errors still show NO SIGNAL and stop snow.
  assert.ok(crtHtml.includes("stopNoise();\n  $('nosig')"), "TV error state must stop snow before showing NO SIGNAL");
  // R1-F7: Walkman load() restarts standalone tick
  assert.match(walkmanHtml, /function load\(i\)\{[\s\S]*?ensureTick\(\);/, "Walkman load() must call ensureTick()");

  // R1-F2 & R1-F6: volume drag does NOT force library scan; recordPlayHistory & toggleShuffle DO mark dirty
  const { factory } = loadFactory();
  const w = factory({ genre: "", autoplay: false });
  w.$el = { dataset: {} };
  await w.init();
  w.closeStream();
  const win = { postMessage: () => {} };
  w.$refs = { walkman: { contentWindow: win } };
  w.enqueue([
    { id: "a1", title: "One", artist: "Art1", duration: 100 },
    { id: "a2", title: "Two", artist: "Art2", duration: 120 },
  ]);
  w.onWalkmanLoad();

  let libCalls = 0;
  const origLib = w.walkmanLibrary.bind(w);
  w.walkmanLibrary = () => { libCalls++; return origLib(); };

  // Volume drag calls pushWalkmanState(true) without forcing library scan
  w.onWalkmanMessage({ source: win, data: { type: "walkman", action: "volume", volume: 0.5 } });
  assert.equal(libCalls, 0, "volume drag must not force a full walkmanLibrary() scan");

  // recordPlayHistory marks dirty so history drawer updates
  w.recordPlayHistory({ id: "a1", title: "One", artist: "Art1", isYoutube: true });
  w.pushWalkmanState();
  assert.equal(libCalls, 1, "recordPlayHistory must invalidate walkmanLibDirty");

  // toggleShuffle marks dirty
  w.toggleShuffle();
  w.pushWalkmanState();
  assert.equal(libCalls, 2, "toggleShuffle must invalidate walkmanLibDirty");
  w.destroy();
});

test("frontend consolidation: single formatElapsedDuration and single theme-color meta", () => {
  assert.equal((indexJs.match(/function formatElapsedDuration\(/g) || []).length, 1, "formatElapsedDuration must be defined once");
  assert.equal((indexJs.match(/\bfmtElapsed\b/g) || []).length, 0, "duplicate fmtElapsed closures must be removed");
  assert.equal((indexHtml.match(/<meta\s+name="theme-color"/g) || []).length, 1, "index.html must not duplicate theme-color meta");
});
