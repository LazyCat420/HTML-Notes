import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import test from 'node:test';

const indexJs = fs.readFileSync(path.resolve('app/static/index.js'), 'utf8');

test('runChatTurn always clears stale speech queue on new prompt', () => {
  const m = indexJs.match(/async function runChatTurn\([\s\S]{0,600}/);
  assert.ok(m, 'runChatTurn must exist');
  assert.match(m[0], /clearSpeechQueue\(\);/);
  assert.doesNotMatch(m[0], /if\s*\(activeTurns\.size\s*<=\s*1\)\s*clearSpeechQueue/);
});

test('TTS queue caps spoken sentences and never traps user in silent words*300ms wait', () => {
  assert.match(indexJs, /MAX_TTS_SENTENCES_PER_TURN\s*=\s*3/);
  assert.match(indexJs, /state\.isMuted\s*\|\|\s*!ttsAvailable\(\)\s*\|\|\s*turnTtsCount\s*>=\s*MAX_TTS_SENTENCES_PER_TURN/);
  assert.doesNotMatch(indexJs, /words\.length\s*\*\s*300/);
  assert.doesNotMatch(indexJs, /falling back to silent visualization/);
});
