import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { test } from "node:test";
import { fileURLToPath } from "node:url";
import { loadFactory } from "./_music_widget_harness.mjs";

const here = dirname(fileURLToPath(import.meta.url));
const rootDir = join(here, "..");
const staticDir = join(rootDir, "app", "static");

const walkmanHtml = readFileSync(join(staticDir, "walkman", "player.html"), "utf8");
const crtHtml = readFileSync(join(staticDir, "crt", "player.html"), "utf8");
const indexJs = readFileSync(join(staticDir, "index.js"), "utf8");
const indexHtml = readFileSync(join(staticDir, "index.html"), "utf8");
const railJs = readFileSync(join(staticDir, "js", "rail-3d-icons.js"), "utf8");

test("2D music and TV cards boot without model-viewer, posters or the 3D queue", () => {
  for (const [name, html] of [["music", walkmanHtml], ["TV", crtHtml]]) {
    assert.ok(!html.includes("<model-viewer"), `${name} card must not use model-viewer`);
    assert.ok(!html.includes("/static/vendor/model-viewer"), `${name} card must not load model-viewer`);
    assert.ok(!html.includes("poster.webp"), `${name} card must not depend on a 3D poster`);
    assert.ok(!html.includes("studio.hdr"), `${name} card must not load an HDR environment`);
    assert.ok(!html.includes("media3dQueue"), `${name} card must not queue behind 3D cards`);
    assert.ok(!html.includes(".glb"), `${name} card must not reference a retired GLB model`);
    assert.doesNotMatch(html, /\bTHREE\b|from\s+['"][^'"]*three|import\s*\(\s*['"][^'"]*three/i,
      `${name} card must not import Three.js`);
  }
  assert.ok(walkmanHtml.includes("id=\"controls\""), "2D music card keeps its control row");
  assert.ok(walkmanHtml.includes("id=\"resize-grip\""), "2D music card keeps its corner resize grip");
  assert.ok(crtHtml.includes("emit({ action: 'ready' })"), "2D TV card keeps the ready handshake");
  assert.ok(crtHtml.includes("id=\"controls\""), "2D TV card keeps its own control row");
  assert.ok(crtHtml.includes("id=\"resize-grip\""), "2D TV card keeps its corner resize grip");
  assert.ok(crtHtml.includes("id=\"nosig-link\""), "2D TV card keeps the watch-on-YouTube fallback link");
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

test("SpeechRecognition wake-word guards isSecureContext and backs off instead of tight onend restart loop", () => {
  assert.ok(indexJs.includes("SpeechRecognition && window.isSecureContext"), "must guard SpeechRecognition on isSecureContext");
  assert.ok(indexJs.includes("recognition.onerror"), "must stop on fatal SpeechRecognition errors");
  assert.ok(indexJs.includes("wakeWordRapidFails"), "must back off and cap rapid consecutive restarts");
});

test("media fixes: CRT error stops snow, volume drag skips library scan, history/shuffle mark dirty", async () => {
  assert.ok(crtHtml.includes("stopNoise();\n  $('nosig')"), "TV error state must stop snow before showing NO SIGNAL");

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
