// Dismissing the music widget must stop pending host requests and timers, not
// only the currently loaded audio element.
//
// Run: `node --test tests/test_music_close_cleanup.mjs`.

import { test, mock } from "node:test";
import assert from "node:assert/strict";

import { loadFactory, mount, withTimers } from "./_music_widget_harness.mjs";

const track = (id) => ({ id, title: `T ${id}`, artist: "A", isYoutube: true });

function deferredFetch() {
  const pending = [];
  const fetch = (url, opts = {}) => new Promise(resolve => {
    pending.push({ url, method: opts.method || "GET", signal: opts.signal, resolve });
  });
  return { fetch, pending };
}

const response = body => ({ ok: true, json: async () => body });

async function flush() {
  for (let i = 0; i < 12; i++) await Promise.resolve();
}

test("a delayed fallback search cannot restart playback after dismissal", async () => {
  const fetcher = deferredFetch();
  const { factory } = loadFactory("musicPlayerWidget", { fetch: fetcher.fetch });
  const w = await mount(factory, "jazz");
  const audio = w.audio;
  const pending = w.failover("jazz", "artist", { errorCode: "empty" });
  await flush();
  assert.equal(fetcher.pending.length, 1, "fallback search must be in flight");

  w.$el.dataset.userDismissed = "1";
  w.destroy();
  fetcher.pending.shift().resolve(response({ id: "late1", title: "Late", artist: "A" }));
  await pending;
  await flush();

  assert.equal(w.audio, null, "a destroyed host must not create a new audio element");
  assert.equal(w.queue.length, 0, "a late search result must not enqueue after dismissal");
  assert.equal(audio.paused, true, "the dismissed audio stays stopped");
});

test("a delayed endless refill cannot enqueue after dismissal", async () => {
  const fetcher = deferredFetch();
  const { factory } = loadFactory("musicPlayerWidget", { fetch: fetcher.fetch });
  const w = await mount(factory, "jazz");
  w.isEndless = true;
  w.genreFilter = "jazz";
  w.resolvedType = "genre";
  w.queue = [track("seed")];
  w.currentIndex = 0;
  w.lastRefillAt = 0;

  w.maybeRefill();
  await flush();
  assert.equal(fetcher.pending.length, 1, "refill request must be in flight");
  w.$el.dataset.userDismissed = "1";
  w.destroy();
  fetcher.pending.shift().resolve(response({ tracks: [track("late-refill")] }));
  await flush();

  assert.deepEqual(w.queue.map(t => t.id), ["seed"], "late refill tracks must be dropped");
  assert.equal(w.audio, null, "dismissal must not recreate audio");
});

test("a delayed endless-queue advance cannot recreate audio after dismissal", async () => {
  const fetcher = deferredFetch();
  const { factory } = loadFactory("musicPlayerWidget", { fetch: fetcher.fetch });
  const w = await mount(factory, "jazz");
  w.isEndless = true;
  w.genreFilter = "jazz";
  w.resolvedType = "genre";
  w.queue = [track("seed")];
  w.currentIndex = 0;
  w.nextTrack({ auto: true });
  await flush();
  assert.equal(fetcher.pending.length, 1, "next-batch advance must be in flight");

  w.$el.dataset.userDismissed = "1";
  w.destroy();
  fetcher.pending.shift().resolve(response({ tracks: [track("late-next")] }));
  await flush();

  assert.deepEqual(w.queue.map(t => t.id), ["seed"], "late advance tracks must be dropped");
  assert.equal(w.audio, null, "dismissal must not recreate audio");
});

test("destroy clears all scheduled stream prefetch timers", withTimers(async () => {
  const calls = [];
  const fetch = async (url) => {
    calls.push(url);
    return { ok: false, json: async () => ({}) };
  };
  const { factory } = loadFactory("musicPlayerWidget", { fetch });
  const w = await mount(factory, "jazz");
  w.queue = [track("a"), track("b")];
  w.currentIndex = 0;
  w.audio.emit("playing");
  assert.equal(w.prefetchTimers.length, 4, "playing schedules four staggered prefetches");
  assert.ok(w.prefetchTimer, "playing schedules the 30s prefetch timer");
  w.showThumbStatus("Song saved to favorites.");
  assert.ok(w.thumbStatusTimer, "showThumbStatus schedules a clearing timer");
  const before = calls.length;
  const audio = w.audio;

  w.$el.dataset.userDismissed = "1";
  w.destroy();
  assert.equal(w.prefetchTimers.length, 0, "destroy cancels staggered prefetches");
  assert.equal(w.prefetchTimer, null, "destroy cancels the 30s prefetch timer");
  assert.equal(w.thumbStatusTimer, null, "destroy clears the thumb status timer");
  mock.timers.tick(60000);
  assert.equal(calls.length, before, "no prefetch may fire after dismissal");
  assert.equal(w.thumbStatus, "Song saved to favorites.", "no late thumb status reset after dismissal");
  audio.emit("playing");
  w.notePlaybackStarted();
  w.prefetchUpcoming(1);
  assert.equal(w.prefetchTimers.length, 0, "a late playing event must not schedule prefetches");
  assert.equal(w.prefetchTimer, null, "a late playing event must not schedule the 30s prefetch");
  assert.equal(calls.length, before, "a destroyed widget must not fetch prefetches");
}));

test("destroy aborts an in-flight probe and stops pruneAhead from fetching or mutating", async () => {
  const fetcher = deferredFetch();
  const { factory } = loadFactory("musicPlayerWidget", { fetch: fetcher.fetch });
  const w = await mount(factory, "jazz");
  w.queue = [track("cur"), track("next1"), track("next2")];
  w.currentIndex = 0;

  const pruning = w.pruneAhead();
  await flush();
  assert.equal(fetcher.pending.length, 1, "the first upcoming probe must be in flight");
  const probe = fetcher.pending.shift();
  assert.ok(probe.signal, "queue probes pass an abort signal");
  assert.equal(probe.signal.aborted, false);

  w.$el.dataset.userDismissed = "1";
  // Alpine's teardown scope lookup is a distinct proxy over the same data.
  w.destroy.call(new Proxy(w, {}));
  assert.equal(probe.signal.aborted, true, "destroy aborts in-flight probes through a separate proxy");

  probe.resolve(response({ found: false }));
  await pruning;
  await flush();

  assert.equal(fetcher.pending.length, 0, "no probe may start after dismissal");
  assert.deepEqual(w.queue.map(t => t.id), ["cur", "next1", "next2"], "late probe results must not mutate the queue");
});

test("a dismissed history request cannot overwrite newer history or open the drawer", async () => {
  const fetcher = deferredFetch();
  const { factory, store } = loadFactory("musicPlayerWidget", { fetch: fetcher.fetch });
  const w = await mount(factory, "jazz");
  const posts = [];
  w.walkmanReady = true;
  w.$refs = { walkman: { contentWindow: { postMessage: (msg) => posts.push(msg) } } };
  w.recentHistory = [{ id: "old", title: "Old", artist: "A", isYoutube: true }];

  const toggling = w.toggleWalkmanHistory();
  await flush();
  assert.equal(fetcher.pending.length, 1, "the history request must be in flight");
  assert.match(fetcher.pending[0].url, /\/api\/music\/history\/recent/);

  w.$el.dataset.userDismissed = "1";
  w.destroy();
  const postsAfterDestroy = posts.length;

  // The successor widget records a newer song into the shared history cache.
  const successor = factory({ genre: "jazz", autoplay: false, base: "http://svc" });
  successor.recordPlayHistory({ id: "newer", title: "Newer", artist: "B", isYoutube: true });
  const newerHistory = store.get("hn_music_history");

  fetcher.pending.shift().resolve(response([
    { track_id: "youtube://old", title: "Old", artist: "A", source: "youtube", last_played: "2026-12-23T00:00:00.000Z" },
  ]));
  await toggling;
  await flush();

  assert.equal(store.get("hn_music_history"), newerHistory, "a stale response must not overwrite newer history");
  assert.equal(posts.length, postsAfterDestroy, "a dismissed player must not push to the drawer");
  assert.equal(w.walkmanOpen, false, "a dismissed player must not open the drawer");
});
