// The TV card is a plain 16:9 2D video window drawn in
// app/static/crt/player.html. The widget box must stay at that aspect —
// height DERIVED from width, never stored — and the card's own corner grip
// is the only resize surface. These tests run the real youtubePlayerWidget
// factory from widgets.js.
import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import vm from "node:vm";
import { dirname, join } from "node:path";
import { mountCrt, fromCard, TV_FRAME_BORDER } from "./_crt_widget_harness.mjs";

const here = dirname(fileURLToPath(import.meta.url));
const indexCss = readFileSync(join(here, "..", "app", "static", "index.css"), "utf8");
const hudThemeCss = readFileSync(join(here, "..", "app", "static", "hud-theme.css"), "utf8");

const ASPECT = 16 / 9;
const CHROME_H = 34;
const MOVE_BAR_H = 18;
const FRAME_Y = TV_FRAME_BORDER * 2;

// Both media cards now wear the Paper Negative frame in hud-theme.css. They
// still suppress the HUD bracket/sweep pseudo-elements, and neither may keep
// the retired boxless frame/hover reset.
test("index.css keeps media cards framed and suppresses HUD pseudo-elements", () => {
  assert.ok(!/\.widget-container\.music-widget-root,\s*\n\s*\.widget-container\.music-widget-root:hover\s*\{/.test(indexCss),
    "the framed music card must not use the boxless frame reset");
  assert.ok(!/\.widget-container\.youtube-player,\s*\n\s*\.widget-container\.youtube-player:hover\s*\{/.test(indexCss),
    "the framed TV must not use the boxless frame reset");
  for (const sel of [".widget-container.youtube-player::before",
                     ".widget-container.music-widget-root::before"]) {
    const at = indexCss.indexOf(sel);
    assert.ok(at > 0, `${sel} must be suppressed`);
    const decl = indexCss.slice(at, indexCss.indexOf("}", at));
    assert.match(decl, /content:\s*none\s*!important/, `${sel} must not draw the cyan corner bracket`);
  }
});

test("Paper Negative shell uses a layout border so adjacent frames keep their gutter", () => {
  const selector = ":root body :is(.widget-container, .canvas-widget, .dashboard-grid .glass-card)[class] {";
  const at = hudThemeCss.indexOf(selector);
  assert.ok(at >= 0, "the common [class] shell rule must exist so it outranks Brute Ink/light themes");
  const decl = hudThemeCss.slice(at, hudThemeCss.indexOf("}", at));
  assert.match(decl, /border:\s*10px solid var\(--pn-paper\)\s*!important/,
    "the 10px paper frame must participate in layout");
  assert.ok(!/0 0 0 10px/.test(decl), "an outward shadow ring would fuse across grid gaps");
  const hoverAt = hudThemeCss.indexOf(selector.replace(" {", ":hover {"));
  assert.ok(hoverAt > at, "hover rule must exist");
  const hoverDecl = hudThemeCss.slice(hoverAt, hudThemeCss.indexOf("}", hoverAt));
  assert.match(hoverDecl, /border-color:\s*var\(--pn-bone\)\s*!important/,
    "hover may change frame color, never frame geometry");
  assert.match(hudThemeCss, /\[class\]\s*\[class\*="text-white\/"\]\s*\{/,
    "light-theme opacity text overrides must be answered on the carbon face");
  assert.match(hudThemeCss, /\.widget-container\.music-widget-root\[class\]\s*>\s*\.widget-header/,
    "music drag header needs Paper Negative chrome sizing");
  const tvRuleAt = hudThemeCss.indexOf(":root body .widget-container.youtube-player {");
  assert.ok(tvRuleAt > 0, "TV shell rule must exist");
  const tvDecl = hudThemeCss.slice(tvRuleAt, hudThemeCss.indexOf("}", tvRuleAt));
  assert.match(tvDecl, /min-width:\s*0\s*!important/,
    "the TV must be allowed to fit narrow tracks");
  assert.ok(!/min-width:\s*356px/.test(hudThemeCss), "no restored 356px TV minimum width");
});

test("Paper Negative keeps content media colour while the TV card owns its strip", () => {
  const shell = ":root body :is(.widget-container, .canvas-widget, .dashboard-grid .glass-card)[class] {";
  const shellAt = hudThemeCss.indexOf(shell);
  assert.ok(shellAt >= 0);
  const decl = hudThemeCss.slice(shellAt, hudThemeCss.indexOf("}", shellAt));
  assert.doesNotMatch(decl, /filter:\s*grayscale/,
    "a fleet-wide grayscale filter would desaturate user photos and charts");
  assert.ok(!/data-card-figure img\s*\{[^}]*grayscale/.test(hudThemeCss),
    "news figures must keep their colour");
  assert.ok(!/item-thumb\s*\{[^}]*grayscale/.test(hudThemeCss),
    "item thumbnails must keep their colour");
  const owner = readFileSync(join(here, "..", "app", "static", "crt", "player.html"), "utf8");
  assert.match(owner, /class="ctl-btn ctl-vote" data-feedback="like"[^>]*aria-pressed="false">LIKE</);
  assert.match(owner, /class="ctl-btn ctl-vote" data-feedback="dislike"[^>]*aria-pressed="false">DISLIKE</);
  assert.match(owner, /class="ctl-btn ctl-vote" data-feedback="queue_add"/);
  assert.match(owner, /<button id="close-btn"/);
  assert.match(owner, /\.ctl-vote\[aria-pressed="true"\]\s*\{\s*background:\s*#111;\s*color:\s*#f1f0ea;/,
    "pressed feedback must invert to a visible monochrome state");
});

test("Paper Negative keeps notes, header toggles and glass chrome readable", () => {
  const owner = readFileSync(join(here, "..", "app", "static", "crt", "player.html"), "utf8");
  assert.match(owner, /\.ctl-btn\s*\{[^}]*white-space:\s*nowrap/);
  assert.match(owner, /@media \(max-width: 340px\)[\s\S]*?\.ctl-ch-label \{ display: none; \}/,
    "narrow tracks must compact the channel prefix and slider");
  assert.match(owner, /@media \(max-width: 260px\)[\s\S]*?\.ctl-btn \{ padding: 0 2px; font-size: 9px; \}[\s\S]*?#resize-grip \{ width: 20px; height: 22px; \}/,
    "the 224px track must fit every control without horizontal overflow");
  assert.match(hudThemeCss, /live-chrome button\[aria-pressed="false"\][\s\S]*?color:\s*var\(--pn-ash\)/);
  assert.match(hudThemeCss, /live-chrome button\[aria-pressed="true"\][\s\S]*?background:\s*var\(--pn-bone\)/);
  assert.match(hudThemeCss, /\.notes-preview\s*\{[\s\S]*?color:\s*var\(--pn-bone\)\s*!important/,
    "notes preview text must switch to bone on the carbon widget face");
  assert.match(hudThemeCss, /\.glass-card-header\s*\{[\s\S]*?background:\s*var\(--pn-paper\)/);
  assert.match(hudThemeCss, /\.glass-card \.widget-expand-toggle/);
  const frameAt = hudThemeCss.indexOf(":root body :is(.widget-container, .canvas-widget, .dashboard-grid .glass-card)[class] iframe {");
  assert.ok(frameAt > 0);
  const frameDecl = hudThemeCss.slice(frameAt, hudThemeCss.indexOf("}", frameAt));
  assert.match(frameDecl, /box-shadow:\s*none\s*!important/);
});

test("TV chrome CSS override and embedded radii stay single-source", () => {
  const owner = readFileSync(join(here, "..", "app", "static", "crt", "player.html"), "utf8");
  assert.match(owner, /html:not\(\.standalone\) #card,\s*html:not\(\.standalone\) #screen \{ border-radius: 0; \}/,
    "embedded screen corners must sit flush under the drag bar");
  assert.match(hudThemeCss,
    /\.widget-container\.youtube-player\[class\] > \.widget-header,[\s\S]{0,140}\.widget-container\.music-widget-root\[class\] > \.widget-header\s*\{[\s\S]*?flex:\s*0 0 18px[\s\S]*?height:\s*18px/,
    "TV and music cards share one drag-bar rule");
  assert.match(hudThemeCss,
    /\.widget-container\.youtube-player\[class\] iframe,[\s\S]{0,140}\.widget-container\.music-widget-root\[class\] iframe\s*\{[\s\S]*?border:\s*0\s*!important/,
    "the shared media iframe override must outrank the generic frame border");
  const headerHover = hudThemeCss.match(/\.widget-header \.close-widget-btn:hover/g) || [];
  assert.equal(headerHover.length, 1, "the header close-hover rule must be defined once");
});

test("glass titles outside paper headers stay legible on carbon", () => {
  assert.match(hudThemeCss, /\.glass-card-header \.glass-card-title\s*\{[\s\S]*?color:\s*var\(--pn-carbon\)/);
  assert.doesNotMatch(hudThemeCss, /\[class\] \.glass-card-title\s*\{/, "titles outside the paper header must stay bone on carbon");
});

test("canvas decoration skips the TV close button and leaves drag chrome to its header", () => {
  const indexJs = readFileSync(join(here, "..", "app", "static", "index.js"), "utf8");
  assert.match(indexJs, /widget\.classList\.contains\('music-widget-root'\) \|\| widget\.classList\.contains\('youtube-player'\)/,
    "canvas fallback close-button injection must skip the TV");
  const factoryPy = readFileSync(join(here, "..", "app", "widgets", "factory.py"), "utf8");
  const markup = factoryPy.match(/<div class="widget-header tv-drag-bar"[\s\S]*?<iframe x-ref="crt"[\s\S]*?<\/iframe>/)[0];
  assert.ok(!markup.includes("button") && !markup.includes("close-widget-btn"),
    "the TV header must be a drag surface with no injected buttons over the player");
});

test("embedded chart labels use the Paper Negative face while page charts keep the theme", () => {
  const indexJs = readFileSync(join(here, "..", "app", "static", "index.js"), "utf8");
  const source = indexJs.match(/window\.HN\.chartColors = function[\s\S]*?\n    };/)[0];
  const vars = { "--hud-ink": "#123456", "--hud-ink-dim": "#abcdef", "--hud-line-rgb": "1,2,3" };
  const context = {
    window: { HN: {} }, document: { documentElement: {} },
    getComputedStyle: () => ({ getPropertyValue: name => vars[name] || "" }),
  };
  vm.runInNewContext(source, context);
  const embedded = JSON.parse(JSON.stringify(context.window.HN.chartColors({ closest: () => ({}) })));
  assert.deepEqual(embedded, { tick: "#b9b7ae", grid: "rgba(241, 240, 234, 0.12)", ink: "#f1f0ea" });
  const standalone = JSON.parse(JSON.stringify(context.window.HN.chartColors({ closest: () => null })));
  assert.equal(standalone.ink, "#123456");
  assert.equal(standalone.tick, "#abcdef");
});

test("height is the 16:9 inner video area plus drag bar, controls and the 20px vertical paper border", async () => {
  const { w } = await mountCrt(732);
  assert.equal(w.$el.clientWidth, 712, "732px outer width minus two 10px paper borders");
  assert.equal(w.tvBaseH, Math.round(712 / ASPECT) + MOVE_BAR_H + CHROME_H + FRAME_Y,
    "712px inner width yields 401px video + 18px drag bar + 34px controls + 20px border = 473px");
  assert.equal(w.tvHeight, 473, "tvHeight is the binding the template renders");
});

test("a distinct outer width and client width derive the 16:9 video area", async () => {
  // Outer width includes the 10px borders; clientWidth is the face. A stale
  // scaled rect must not become either measure.
  const { w } = await mountCrt(732);
  w.$el.getBoundingClientRect = () => ({ width: 780, height: 500 });
  w.tvResizeListener();
  assert.equal(w.$el.offsetWidth, 732);
  assert.equal(w.$el.clientWidth, 712);
  const videoH = w.tvBaseH - MOVE_BAR_H - CHROME_H - FRAME_Y;
  assert.equal(videoH, Math.round(712 / ASPECT), "video area follows the inner width");
  assert.ok(Math.abs(712 / videoH - ASPECT) < 0.01, "the resulting video area is 16:9");
});

test("a rect read mid entry animation does not shrink the TV window", async () => {
  // The widget fades in scaled to ~0.98, so getBoundingClientRect reports ~717
  // for a 732 px card. adopt() must read the layout widths (client/offset).
  const { w } = await mountCrt(732);
  w.$el.getBoundingClientRect = () => ({ width: 717, height: 437 });
  w.tvResizeListener();
  assert.equal(w.tvBaseH, 473, "the layout width, not the scaled rect");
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

test("column snapping can collapse the TV to one narrow column", async () => {
  const ctx = await mountCrt(732);
  fromCard(ctx, { type: "crt", action: "resize", phase: "start", x: 700, y: 430 });
  fromCard(ctx, { type: "crt", action: "resize", phase: "move", dx: -600, dy: 0, x: 100, y: 430 });
  assert.equal(ctx.el.style.gridColumn, "span 1", "a single narrow track is allowed; the screen height floors at 200px");
});

test("narrow mobile tracks fit the TV and floor the video area at 200px", async () => {
  // A 390px phone with the navigation rail leaves ~314px for the canvas;
  // subtract two 10px paper borders to get the 294px inner face.
  const { w, el } = await mountCrt(314);
  assert.equal(el.clientWidth, 294);
  assert.equal(w.tvBaseH, 200 + MOVE_BAR_H + CHROME_H + FRAME_Y,
    "294px inner width would be 165px at 16:9, so the 200px floor applies -> 272px outer height");
  assert.equal(w.tvBaseH - MOVE_BAR_H - CHROME_H - FRAME_Y, 200, "the iframe screen keeps the 200px YouTube minimum");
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
  ctx.el.style.height = "473px";
  fromCard(ctx, { type: "crt", action: "resize", phase: "reset" });
  assert.deepEqual(ctx.resizer.saved, [["yt-1", null]]);
  assert.equal(ctx.el.style.gridColumn, undefined);
  assert.equal(ctx.el.style.height, "473px",
    "the Alpine :style binding owns the height; stripping it drops the TV window to auto");
});

test("tuning another video clears the selected feedback buttons", () => {
  const html = readFileSync(join(here, "..", "app", "static", "crt", "player.html"), "utf8");
  const script = html.match(/<script>([\s\S]*?)<\/script>/)[1];
  const listeners = new Map();
  const ctx2d = { createImageData: (w, h) => ({ data: new Uint8ClampedArray(w * h * 4) }), putImageData() {}, fillRect() {} };
  const makeEl = (id, dataset = {}) => {
    const attrs = new Map();
    const events = new Map();
    const classes = new Set();
    return {
      id, dataset, textContent: "", value: "100", href: "", style: {}, width: 160, height: 90,
      classList: { add: c => classes.add(c), remove: c => classes.delete(c), contains: c => classes.has(c) },
      addEventListener: (type, fn) => events.set(type, fn),
      events,
      setAttribute: (key, value) => attrs.set(key, String(value)),
      getAttribute: key => attrs.has(key) ? attrs.get(key) : null,
      removeAttribute: key => attrs.delete(key),
      getContext: () => ctx2d,
    };
  };
  const like = makeEl("vote-like", { feedback: "like" });
  const dislike = makeEl("vote-dislike", { feedback: "dislike" });
  const queue = makeEl("vote-queue", { feedback: "queue_add" });
  for (const vote of [like, dislike, queue]) vote.setAttribute("aria-pressed", "false");
  const votes = [like, dislike, queue];
  const msg = makeEl("msg");
  const elements = new Map([
    ["screen", makeEl("screen")], ["static", makeEl("static")], ["nosig", makeEl("nosig")],
    ["nosig-link", makeEl("nosig-link")], ["controls", makeEl("controls")],
    ["ch-btn", makeEl("ch-btn")], ["ch-num", makeEl("ch-num")], ["title-label", makeEl("title-label")],
    ["vol", makeEl("vol")], ["close-btn", makeEl("close-btn")], ["resize-grip", makeEl("resize-grip")],
  ]);
  elements.get("nosig").querySelector = selector => selector === ".msg" ? msg : null;
  const messageListeners = [];
  const parent = { postMessage() {} };
  const document = {
    hidden: false,
    documentElement: makeEl("html"),
    getElementById: id => elements.get(id) || null,
    querySelectorAll: selector => {
      if (selector === ".ctl-vote") return votes;
      if (selector.includes('data-feedback="like"') && selector.includes('data-feedback="dislike"')) return [like, dislike];
      return [];
    },
    addEventListener() {},
    createElement: tag => makeEl(tag),
    head: { appendChild() {} },
  };
  const context = {
    document, parent,
    setTimeout: () => 1, clearTimeout() {},
    requestAnimationFrame: () => 1, cancelAnimationFrame() {},
    performance: { now: () => 0 }, location: { search: "" }, URLSearchParams,
    addEventListener: (type, fn) => { if (type === "message") messageListeners.push(fn); },
  };
  context.window = context;
  context.self = context;
  context.top = {};
  vm.runInNewContext(script, context);

  like.events.get("click")({ stopPropagation() {} });
  assert.equal(like.getAttribute("aria-pressed"), "true");
  assert.equal(dislike.getAttribute("aria-pressed"), "false");
  for (const fn of messageListeners) {
    fn({ data: { type: "crt", action: "tune", video: "bbbbbbbbbbb", title: "Next", channel: 1 }, source: parent });
  }
  assert.equal(elements.get("ch-num").textContent, "02");
  assert.equal(like.getAttribute("aria-pressed"), "false", "the old video's like must not carry over");
  assert.equal(dislike.getAttribute("aria-pressed"), "false", "the old video's dislike must not carry over");
});

test("feedback and close actions from the strip reach the parent", async () => {
  const ctx = await mountCrt(732, { videoId: "abc123DEF45", title: "T" });
  const choices = [];
  ctx.w.wallgardenFeedback = choice => { choices.push(choice); return Promise.resolve(); };
  const closed = [];
  ctx.window.WidgetManager = { dismiss: el => closed.push(el) };
  fromCard(ctx, { type: "crt", action: "wallgarden", choice: "like" });
  fromCard(ctx, { type: "crt", action: "close" });
  assert.deepEqual(choices, ["like"]);
  assert.deepEqual(closed, [ctx.el]);
});

test("destroy removes the card listener", async () => {
  const ctx = await mountCrt(732);
  ctx.w.destroy();
  ctx.posted.length = 0;
  fromCard(ctx, { type: "crt", action: "channel-up" });
  assert.equal(ctx.posted.length, 0);
});
