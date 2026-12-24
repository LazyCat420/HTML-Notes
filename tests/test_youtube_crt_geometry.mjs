// The TV card is a plain 16:9 2D video window drawn in
// app/static/crt/player.html. The widget box must stay at that aspect —
// height DERIVED from width, never stored — and the card's own corner grip
// is the only resize surface. These tests run the real youtubePlayerWidget
// factory from widgets.js.
import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { dirname, join } from "node:path";
import { mountCrt, fromCard } from "./_crt_widget_harness.mjs";

const here = dirname(fileURLToPath(import.meta.url));
const indexCss = readFileSync(join(here, "..", "app", "static", "index.css"), "utf8");

const ASPECT = 16 / 9;
const CHROME_H = 34;

// The walkman deck paints itself and stays boxless; the TV is now a framed
// 2D paper widget. Both still suppress the HUD bracket/sweep pseudo-elements,
// and the TV must not keep the old boxless frame/hover reset.
test("index.css keeps the boxless deck and suppresses HUD pseudo-elements on both media cards", () => {
  const from = indexCss.indexOf("/* ─── BOXLESS WIDGETS");
  const to = indexCss.indexOf("/* ─── HOLOGRAPHIC WIDGET FRAMES");
  assert.ok(from > 0 && to > from, "the BOXLESS WIDGETS block must exist");
  const rules = indexCss.slice(from, to);
  assert.match(rules, /clip-path:\s*none\s*!important/, "the octagon clip would crop the walkman deck");
  assert.match(rules, /transform:\s*none\s*!important/, "the hover lift would slide the walkman deck");
  assert.ok(!/\.widget-container\.youtube-player,\s*\n\s*\.widget-container\.youtube-player:hover\s*\{/.test(rules),
    "the framed TV must not use the boxless frame reset");
  for (const sel of [".widget-container.youtube-player::before",
                     ".widget-container.music-widget-root::before"]) {
    const at = rules.indexOf(sel);
    assert.ok(at > 0, `${sel} must be suppressed`);
    const decl = rules.slice(at, rules.indexOf("}", at));
    assert.match(decl, /content:\s*none\s*!important/, `${sel} must not draw the cyan corner bracket`);
  }
});

test("height is the 16:9 video area plus the 34px control row", async () => {
  const { w } = await mountCrt(732);
  assert.equal(w.tvBaseH, Math.round(732 / ASPECT) + CHROME_H, "732 px wide TV window must be 446 px tall");
  assert.equal(w.tvHeight, 446, "tvHeight is the binding the template renders");
});

test("a distinct outer width and client width derive the 16:9 video area", async () => {
  // The paper frame is a non-layout shadow; clientWidth is the actual face.
  // A stale/scaled rect must not become the width used for the video area.
  const { w } = await mountCrt(712);
  w.$el.getBoundingClientRect = () => ({ width: 732, height: 435 });
  w.tvResizeListener();
  assert.equal(w.tvBaseH, Math.round(712 / ASPECT) + CHROME_H,
    "712 px client width must yield 401px video + 34px controls");
  const videoH = w.tvBaseH - CHROME_H;
  assert.ok(Math.abs(712 / videoH - ASPECT) < 0.01, "the resulting video area is 16:9");
});

test("a rect read mid entry animation does not shrink the TV window", async () => {
  // The widget fades in scaled to ~0.98, so getBoundingClientRect reports ~717
  // for a 732 px card. adopt() must read the layout width (clientWidth).
  const { w } = await mountCrt(732);
  w.$el.getBoundingClientRect = () => ({ width: 717, height: 437 });
  w.tvResizeListener();
  assert.equal(w.tvBaseH, 446, "the layout width, not the scaled rect");
});

test("a video id is tuned into the card with a zero-based channel", async () => {
  const { w, posted } = await mountCrt(732, { videoId: "abc123DEF45", title: "Test Channel" });
  const tune = posted.find(m => m.action === "tune");
  assert.deepEqual(tune, { type: "crt", action: "tune", video: "abc123DEF45",
                           title: "Test Channel", channel: 0 });
});

test("changing the channel increments the tune channel", async () => {
  const { w, posted } = await mountCrt(732, { videoId: "aaaaaaaaaaa", title: "T", candidates: ["bbbbbbbbbbb"] });
  w.playById("bbbbbbbbbbb");
  const tunes = posted.filter(m => m.action === "tune");
  assert.equal(tunes.length, 2);
  assert.equal(tunes[1].channel, 1, "second tune is channel 1 — the static burst is a channel change");
  assert.equal(tunes[1].video, "bbbbbbbbbbb");
});

test("the card's ready message re-sends the current tune", async () => {
  // A fresh mount: the initial tune goes out before the card has a listener,
  // so 'ready' is what actually starts playback.
  const ctx = await mountCrt(732, { videoId: "abc123DEF45", title: "T" });
  ctx.posted.length = 0;
  fromCard(ctx, { type: "crt", action: "ready" });
  assert.equal(ctx.posted.length, 1);
  assert.equal(ctx.posted[0].action, "tune");
  assert.equal(ctx.posted[0].video, "abc123DEF45");
});

test("messages from a foreign frame or missing source are ignored", async () => {
  const ctx = await mountCrt(732, { videoId: "abc123DEF45", title: "T", candidates: ["bbbbbbbbbbb"] });
  ctx.posted.length = 0;
  fromCard(ctx, { type: "crt", action: "channel-up" }, { other: "frame" });
  fromCard(ctx, { type: "crt", action: "channel-up" }, null);
  fromCard(ctx, { type: "crt", action: "channel-up" }, undefined);
  assert.equal(ctx.posted.filter(m => m.action === "tune").length, 0, "a foreign or missing source must not steer the TV");
});

test("ready mid-search does not tune a raw query:... string, and restores custom volume", async () => {
  const ctx = await mountCrt(732);
  ctx.w.videoId = "query:lofi beats";
  ctx.w.crtVolume = 55;
  ctx.posted.length = 0;
  fromCard(ctx, { type: "crt", action: "ready" });
  assert.equal(ctx.posted.filter(m => m.action === "tune").length, 0, "must not tune an un-resolved query string");
  assert.deepEqual(ctx.posted, [{ type: "crt", action: "state", volume: 55 }]);
});

test("an embed error falls back to the next candidate", async () => {
  const ctx = await mountCrt(732, { videoId: "abc123DEF45", title: "T", candidates: ["bbbbbbbbbbb"] });
  ctx.posted.length = 0;
  fromCard(ctx, { type: "crt", action: "embed-error", code: 101 });
  await new Promise(r => setTimeout(r, 0));
  const tune = ctx.posted.find(m => m.action === "tune");
  assert.ok(tune, "the fallback candidate must be tuned");
  assert.equal(tune.video, "bbbbbbbbbbb");
  assert.equal(tune.channel, 1);
});

test("a dead channel puts NO SIGNAL on the tube with the failed channel's watch url", async () => {
  const ctx = await mountCrt(732, { videoId: "abc123DEF45", title: "T", candidates: ["bbbbbbbbbbb"] });
  fromCard(ctx, { type: "crt", action: "channel-up" });
  await new Promise(r => setTimeout(r, 0));
  ctx.posted.length = 0;
  fromCard(ctx, { type: "crt", action: "embed-error", code: 150 });
  await new Promise(r => setTimeout(r, 0));
  const err = ctx.posted.find(m => m.action === "error");
  assert.ok(err, "the card must be told to draw the no-signal screen");
  assert.equal(err.watchUrl, "https://www.youtube.com/watch?v=bbbbbbbbbbb",
    "watchUrl must point to the channel that failed, not always channel 0");
  assert.equal(ctx.w.error, "This video blocks embedding.");
});

test("the channel knob advances to an unattempted candidate and wraps around without dead-ending", async () => {
  const ctx = await mountCrt(732, { videoId: "abc123DEF45", title: "T", candidates: ["bbbbbbbbbbb"] });
  ctx.posted.length = 0;
  fromCard(ctx, { type: "crt", action: "channel-up" });
  await new Promise(r => setTimeout(r, 0));
  assert.equal(ctx.posted.find(m => m.action === "tune").video, "bbbbbbbbbbb");
  // All candidates tried: next click wraps back to the first channel instead of dead-ending
  ctx.posted.length = 0;
  const candFetchesBefore = ctx.fetchCalls.filter(c => String(c.url || c).includes("/api/youtube/candidates")).length;
  fromCard(ctx, { type: "crt", action: "channel-up" });
  await new Promise(r => setTimeout(r, 0));
  assert.equal(ctx.posted.find(m => m.action === "tune").video, "abc123DEF45");
  const candFetchesAfter = ctx.fetchCalls.filter(c => String(c.url || c).includes("/api/youtube/candidates")).length;
  assert.equal(candFetchesAfter, candFetchesBefore + 1, "at most one re-search fetch");
  assert.ok(
    ctx.fetchCalls.some(c => String(c.url || c).includes("/api/hub/wallgarden/feedback")),
    "tuning a channel should sync watched state to Wallgarden proxy"
  );
});

test("the knobs' settings are remembered, not acted on", async () => {
  const ctx = await mountCrt(732);
  ctx.posted.length = 0;
  fromCard(ctx, { type: "crt", action: "volume", volume: 42 });
  fromCard(ctx, { type: "crt", action: "power", playing: false });
  assert.equal(ctx.w.crtVolume, 42);
  assert.equal(ctx.w.crtPowerOn, false);
  assert.equal(ctx.posted.length, 0, "the card handles volume/power locally; parent posts nothing back");
});

test("dragging the bezel sets a column span and saves only cols", async () => {
  const ctx = await mountCrt(732);
  fromCard(ctx, { type: "crt", action: "resize", phase: "start", x: 700, y: 200 });
  fromCard(ctx, { type: "crt", action: "resize", phase: "move", dx: 340, dy: 0, x: 1040, y: 200 });
  assert.equal(ctx.el.style.gridColumn, "span 3", "732 + 340 px at 340+20 px per column");
  fromCard(ctx, { type: "crt", action: "resize", phase: "end", dx: 340, dy: 0, x: 1040, y: 200 });
  assert.deepEqual(ctx.resizer.saved, [["yt-1", { cols: 3 }]], "a free height would distort the 16:9 window");
});

test("a stationary click on the bezel is not a resize", async () => {
  const ctx = await mountCrt(732);
  fromCard(ctx, { type: "crt", action: "resize", phase: "start", x: 300, y: 200 });
  fromCard(ctx, { type: "crt", action: "resize", phase: "end", dx: 1, dy: 1, x: 301, y: 201 });
  assert.equal(ctx.resizer.saved.length, 0);
  assert.equal(ctx.el.style.gridColumn, undefined);
});

test("dragging out and returning within 3 px of start still reconciles the final span", async () => {
  const ctx = await mountCrt(732);
  fromCard(ctx, { type: "crt", action: "resize", phase: "start", x: 700, y: 200 });
  fromCard(ctx, { type: "crt", action: "resize", phase: "move", dx: 340, dy: 0, x: 1040, y: 200, moved: true });
  assert.equal(ctx.el.style.gridColumn, "span 3");
  fromCard(ctx, { type: "crt", action: "resize", phase: "end", dx: 1, dy: 0, x: 701, y: 200, moved: true });
  assert.equal(ctx.el.style.gridColumn, "span 2", "returning to start restores the 2-column span");
  assert.deepEqual(ctx.resizer.saved, [["yt-1", { cols: 2 }]]);
});

test("a vertical grip drag snaps across the 16:9 column boundary", async () => {
  const small = await mountCrt(732);
  fromCard(small, { type: "crt", action: "resize", phase: "start", x: 700, y: 430 });
  // 83 px down = +147.6 px of width; 732+147.6+20 = 899.6 → span 2.
  // The old 0.6/0.33 cabinet ratio would round this to span 3.
  fromCard(small, { type: "crt", action: "resize", phase: "move", dx: 0, dy: 83, x: 700, y: 513 });
  assert.equal(small.el.style.gridColumn, "span 2", "83 px stays below the 16:9 boundary");

  const large = await mountCrt(732);
  fromCard(large, { type: "crt", action: "resize", phase: "start", x: 700, y: 430 });
  fromCard(large, { type: "crt", action: "resize", phase: "move", dx: 0, dy: 84, x: 700, y: 514 });
  assert.equal(large.el.style.gridColumn, "span 3", "84 px crosses to the 3-column span");
});

test("column snapping clamps the TV to the 356px minimum player width", async () => {
  const ctx = await mountCrt(732);
  fromCard(ctx, { type: "crt", action: "resize", phase: "start", x: 700, y: 430 });
  fromCard(ctx, { type: "crt", action: "resize", phase: "move", dx: -600, dy: 0, x: 100, y: 430 });
  assert.equal(ctx.el.style.gridColumn, "span 2", "one 340px column cannot meet the 356px minimum");
});

test("a top/left bezel drag outward grows the widget", async () => {
  const ctx = await mountCrt(732);
  fromCard(ctx, { type: "crt", action: "resize", phase: "start", x: 10, y: 10 });
  fromCard(ctx, { type: "crt", action: "resize", phase: "move", dx: -340, dy: 0, x: -330, y: 10 });
  assert.equal(ctx.el.style.gridColumn, "span 3");
});

test("a reset drops the saved size but never strips the derived height", async () => {
  const ctx = await mountCrt(732);
  ctx.el.style.gridColumn = "span 3";
  ctx.el.style.height = "446px";
  fromCard(ctx, { type: "crt", action: "resize", phase: "reset" });
  assert.deepEqual(ctx.resizer.saved, [["yt-1", null]]);
  assert.equal(ctx.el.style.gridColumn, undefined);
  assert.equal(ctx.el.style.height, "446px",
    "the Alpine :style binding owns the height; stripping it drops the TV window to auto");
});

test("destroy removes the card listener", async () => {
  const ctx = await mountCrt(732);
  ctx.w.destroy();
  ctx.posted.length = 0;
  fromCard(ctx, { type: "crt", action: "channel-up" });
  assert.equal(ctx.posted.length, 0);
});
