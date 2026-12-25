// Dismissing the music widget must stop pending host requests and timers, not
// only the currently loaded audio element.
//
// Run: `node --test tests/test_music_close_cleanup.mjs`.

import { test, mock } from "node:test";
import assert from "node:assert/strict";

import { loadFactory, mount } from "./_music_widget_harness.mjs";

const track = (id) => ({ id, title: `T ${id}`, artist: "A", isYoutube: true });

function deferredFetch() {
  const pending = [];
  const fetch = (url, opts = {}) => new Promise(resolve => {
    pending.push({ url, method: opts.method || "GET", resolve });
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

test("destroy clears all scheduled stream prefetch timers", async () => {
  mock.timers.enable({ apis: ["setTimeout"] });
  try {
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
    const before = calls.length;

    w.$el.dataset.userDismissed = "1";
    w.destroy();
    assert.equal(w.prefetchTimers.length, 0, "destroy cancels staggered prefetches");
    assert.equal(w.prefetchTimer, null, "destroy cancels the 30s prefetch timer");
    mock.timers.tick(60000);
    assert.equal(calls.length, before, "no prefetch may fire after dismissal");
  } finally {
    mock.timers.reset();
  }
});
