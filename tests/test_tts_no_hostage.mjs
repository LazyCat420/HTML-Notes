import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import test from 'node:test';
import vm from 'node:vm';

const indexJs = fs.readFileSync(path.resolve('app/static/index.js'), 'utf8');

function extractSlice(src, startMarker, endMarker) {
  const s = src.indexOf(startMarker);
  const e = src.indexOf(endMarker, s);
  if (s === -1 || e === -1) throw new Error(`Slice not found: ${startMarker} .. ${endMarker}`);
  return src.slice(s, e);
}

function buildTtsHarness({ isMuted = false, ttsOk = true, fetchOk = true } = {}) {
  const revealed = [];
  let revealedAll = 0;
  const overlay = {
    innerHTML: '',
    style: { display: 'none' },
    classList: { add() {}, remove() {} },
    appendChild() {},
  };
  const fnBlock = extractSlice(indexJs, 'function handleIncomingChunk(', 'function hideSpeechOverlay()');
  const ctx = {
    console: { debug() {}, warn() {}, error() {}, log() {} },
    document: {
      getElementById(id) { return id === 'speech-overlay' ? overlay : null; },
      createElement() { return { className: '', textContent: '', style: {} }; },
    },
    URL: {
      createObjectURL() { return 'blob:test'; },
      revokeObjectURL() {},
    },
    Audio: class FakeAudio {
      constructor(url) { this.src = url; }
      pause() {}
      play() {
        setTimeout(() => { if (this.onended) this.onended(); }, 5);
        return Promise.resolve();
      }
    },
    fetch: async () => {
      if (!fetchOk) throw new Error('offline');
      return { ok: true, blob: async () => ({}) };
    },
    setTimeout,
    clearTimeout,
    state: { isMuted },
    ttsAvailable: () => ttsOk,
    markTtsHealthy() {},
    markTtsOffline() {},
    primeAudioPlayback() {},
    revealWidget(id) { revealed.push(id); },
    revealNextWidget() {},
    revealAllPending() { revealedAll++; },
    hideSpeechOverlay() { overlay.style.display = 'none'; overlay.innerHTML = ''; },
    turnSentenceBuffers: new Map(),
    ttsQueue: [],
    MAX_TTS_SENTENCES_PER_TURN: 3,
    turnTtsCounts: new Map(),
    isProcessingQueue: false,
    currentAudio: null,
    ttsAudioCache: new Map(),
    consecutiveTtsFailures: 0,
    MAX_TTS_FAILURES: 3,
    TTS_COOLDOWN_MS: 60000,
    pendingSentenceWidgetId: null,
  };
  vm.createContext(ctx);
  vm.runInContext(
    `${fnBlock}\nthis.api = { handleIncomingChunk, flushSentenceBuffer, enqueueTTS, clearSpeechQueue, playSentenceTTS, ttsQueue, turnTtsCounts, turnSentenceBuffers };`,
    ctx
  );
  return { api: ctx.api, overlay, revealed, getRevealedAll: () => revealedAll, state: ctx.state };
}

test('concurrent turns keep isolated sentence buffers and flush only their own text', () => {
  const h = buildTtsHarness({ isMuted: false, ttsOk: true, fetchOk: false });
  h.api.handleIncomingChunk('Alpha starts here', 'turn-1');
  h.api.handleIncomingChunk('Beta starts here', 'turn-2');
  assert.equal(h.api.turnSentenceBuffers.get('turn-1'), 'Alpha starts here');
  assert.equal(h.api.turnSentenceBuffers.get('turn-2'), 'Beta starts here');
  h.api.flushSentenceBuffer('turn-1');
  assert.equal(h.api.turnSentenceBuffers.has('turn-1'), false);
  assert.equal(h.api.turnSentenceBuffers.get('turn-2'), 'Beta starts here');
});

test('muted or offline TTS skips speech queue completely and reveals widgets immediately', () => {
  const muted = buildTtsHarness({ isMuted: true, ttsOk: true });
  muted.api.enqueueTTS('SPY finished slightly lower today.', 'turn-1');
  assert.equal(muted.api.ttsQueue.length, 0);
  assert.ok(muted.getRevealedAll() >= 1);

  const offline = buildTtsHarness({ isMuted: false, ttsOk: false });
  offline.api.enqueueTTS('Robert Eggers directed Werwulf.', 'turn-2');
  assert.equal(offline.api.ttsQueue.length, 0);
  assert.ok(offline.getRevealedAll() >= 1);
});

test('TTS cap is tracked per turnId so turn A cannot silence turn B', () => {
  const h = buildTtsHarness({ isMuted: false, ttsOk: true, fetchOk: false });
  for (let i = 1; i <= 5; i++) {
    h.api.enqueueTTS(`Turn A sentence number ${i}.`, 'turn-A');
  }
  assert.equal(h.api.turnTtsCounts.get('turn-A'), 3);

  // Separate turn gets its own fresh 3-sentence budget.
  h.api.enqueueTTS('Turn B first sentence.', 'turn-B');
  assert.equal(h.api.turnTtsCounts.get('turn-B'), 1);

  // Clearing resets map cleanly.
  h.api.clearSpeechQueue();
  assert.equal(h.api.turnTtsCounts.size, 0);
});

test('failed TTS fetch dismisses speech overlay immediately instead of sleeping words*300ms', async () => {
  const h = buildTtsHarness({ isMuted: false, ttsOk: true, fetchOk: false });
  const t0 = Date.now();
  await h.api.playSentenceTTS({
    text: 'This is a twenty word sentence that previously waited six thousand milliseconds in silent visualization mode holding the user completely hostage.',
    cleanText: 'This is a twenty word sentence that previously waited six thousand milliseconds.',
    widgetId: null,
    status: 'error',
    audio: null,
    fetchPromise: Promise.resolve(),
  });
  const elapsed = Date.now() - t0;
  assert.ok(elapsed < 250, `Expected immediate dismiss, took ${elapsed}ms`);
  assert.equal(h.overlay.style.display, 'none');
  assert.ok(h.getRevealedAll() >= 1);
});
