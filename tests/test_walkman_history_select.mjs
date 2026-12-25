// Selecting a visible queue row while the history refresh is pending must
// play the queue recording, not reinterpret the index against history.
import { test } from "node:test";
import assert from "node:assert/strict";
import { loadFactory } from "./_music_widget_harness.mjs";

test("stale selections during a history refresh play the displayed library only", async () => {
  const { factory } = loadFactory();
  const w = factory({ genre: "", autoplay: false });
  w.$el = { dataset: {} };
  await w.init();
  w.closeStream();
  const win = { postMessage() {} };
  w.$refs = { walkman: { contentWindow: win } };
  w.queue = [
    { id: "q0", title: "Queue One", artist: "Artist", duration: 100 },
    { id: "q1", title: "Queue Two", artist: "Artist", duration: 110 },
  ];
  w.recentHistory = [
    { id: "h0", title: "History One", artist: "Artist", duration: 90 },
    { id: "h1", title: "History Two", artist: "Artist", duration: 95 },
  ];
  const played = [];
  w.playAt = idx => played.push(["queue", idx, w.queue[idx]?.id]);
  w.playHistoryTrack = track => played.push(["history", track?.id]);
  w.pushWalkmanState = () => {};
  let finishHistory;
  w.fetchHistory = () => new Promise(resolve => { finishHistory = resolve; });

  const pending = w.toggleWalkmanHistory();
  assert.equal(w.walkmanLibraryMode, "queue",
    "mode stays aligned with the queue shown while history loads");

  w.onWalkmanMessage({
    source: win,
    data: { type: "walkman", action: "select", index: 0, id: "q0", libraryMode: "queue" },
  });
  assert.deepEqual(played, [["queue", 0, "q0"]],
    "the visible queue row plays the queue track during the pending request");

  finishHistory();
  await pending;
  assert.equal(w.walkmanLibraryMode, "history");

  w.onWalkmanMessage({
    source: win,
    data: { type: "walkman", action: "select", index: 0, id: "q0", libraryMode: "queue" },
  });
  assert.equal(played.length, 1, "a stale queue-mode selection is ignored after switching modes");

  w.onWalkmanMessage({
    source: win,
    data: { type: "walkman", action: "select", index: 0, id: "missing", libraryMode: "history" },
  });
  assert.equal(played.length, 1, "a selection whose id is absent from history is ignored");

  w.onWalkmanMessage({
    source: win,
    data: { type: "walkman", action: "select", index: 0, id: "h1", libraryMode: "history" },
  });
  assert.deepEqual(played.at(-1), ["history", "h1"],
    "a history selection resolves by recording id rather than the stale index");
  w.destroy();
});
