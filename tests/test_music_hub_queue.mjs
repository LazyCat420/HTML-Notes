import { test } from "node:test";
import assert from "node:assert/strict";
import { streams, loadFactory } from "./_music_widget_harness.mjs";

test("Walkman plays explicit local + YouTube track queue without starting SSE radio", async () => {
  const env = loadFactory();
  const streamsBefore = streams.length;
  const w = env.factory({
    genre: "Daft Punk",
    autoplay: true,
    base: "http://svc",
    endless: false,
    streamTicket: "tkt-99",
    queueLabel: "Daft Punk (Local Library)",
    tracks: [
      { id: "/volume1/Music/Aerodynamic.flac", path: "/volume1/Music/Aerodynamic.flac", title: "Aerodynamic", artist: "Daft Punk", duration: 212, isYoutube: false, source: "local" },
      { id: "yt123", path: "yt123", title: "Digital Love", artist: "Daft Punk", duration: 301, isYoutube: true, source: "youtube" },
    ],
  });
  w.$el = { dataset: {} };
  await w.init();

  assert.equal(streams.length, streamsBefore, "explicit library queue must NOT open an SSE radio stream");
  assert.equal(w.queue.length, 2);
  assert.equal(w.currentTrack.isYoutube, false);
  assert.equal(
    w.audio.src,
    "http://svc/api/music/stream?path=%2Fvolume1%2FMusic%2FAerodynamic.flac&ticket=tkt-99",
  );

  // Advance to second track (YouTube favorite)
  w.playAt(1);
  assert.equal(w.currentTrack.isYoutube, true);
  assert.equal(w.audio.src, "http://svc/api/youtube/stream/yt123?ticket=tkt-99");
  w.destroy();
});
