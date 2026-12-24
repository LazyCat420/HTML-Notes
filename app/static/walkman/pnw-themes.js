/* Procedural monochrome Walkman player: demand-driven Three.js render loop.
 * Exports: THEMES, createWalkman(canvas, themeKey, options), default export.
 */
import * as THREE from '../lib/three.module.min.js';
import { THEMES, CONFIG, TRACKS, L, BASE_RX, BASE_RY, drawLcd } from './pnw-theme-data.js';
import { buildDeck } from './pnw-theme-deck.js';

export { THEMES };

export function makeFallback(canvas, theme) {
  if (canvas && canvas.parentElement) {
    canvas.style.display = 'none';
    const host = canvas.parentElement;
    let el = host.querySelector('.webgl-fallback');
    if (!el) {
      el = document.createElement('div');
      el.className = 'webgl-fallback';
      host.appendChild(el);
    }
    el.textContent = theme.name + ' — 3D preview unavailable: WebGL could not start.';
  }
  return {
    key: theme.key, theme, canvas, failed: true, state: null,
    render() {}, setPlaying() {}, dispose() {
      if (!canvas || !canvas.parentElement) return;
      const el = canvas.parentElement.querySelector('.webgl-fallback');
      if (el) el.remove();
      canvas.style.display = '';
    },
  };
}

function setupView(renderer, themeKey, cfg) {
  renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 1.5));
  renderer.setClearColor(0x000000, 0);
  renderer.shadowMap.enabled = false;
  const scene = new THREE.Scene();
  const camera = new THREE.PerspectiveCamera(30, 2, 0.1, 40);
  camera.position.set(0, 0.04, 5.3);
  camera.lookAt(0, 0, 0);

  const lt = cfg.light;
  scene.add(new THREE.HemisphereLight(lt.hemiSky, lt.hemiGround, lt.hemiInt));
  const keyLight = new THREE.DirectionalLight(lt.key, lt.keyInt);
  keyLight.position.set(3.2, 4.2, 6.0);
  scene.add(keyLight);
  const rim = new THREE.DirectionalLight(lt.rim, lt.rimInt);
  rim.position.set(-4.2, -2.4, 2.2);
  scene.add(rim);

  const state = { playing: true, track: 0, elapsed: TRACKS[0].start, volume: 0.62 };
  const refs = buildDeck(themeKey, cfg, state);
  scene.add(refs.deck);
  drawLcd(refs.lcd, cfg, state);
  refs.deck.rotation.x = BASE_RX;
  refs.deck.rotation.y = BASE_RY;

  return {
    scene, camera, state, refs,
    raycaster: new THREE.Raycaster(), pointerNDC: new THREE.Vector2(),
    dragPlane: new THREE.Plane(),
    tmpA: new THREE.Vector3(), tmpB: new THREE.Vector3(), tmpC: new THREE.Vector3(),
  };
}

function schedule(ctl) {
  if (!ctl.rafId) ctl.rafId = requestAnimationFrame(ts => tick(ctl, ts));
}

function clearClock(ctl) {
  if (ctl.clockTimer) { clearTimeout(ctl.clockTimer); ctl.clockTimer = 0; }
}

function advanceClock(ctl) {
  const now = performance.now();
  if (!ctl.lastClock) ctl.lastClock = now;
  const dt = Math.min(1, (now - ctl.lastClock) / 1000);
  ctl.lastClock = now;
  if (!ctl.state.playing || ctl.reducedMotion) return false;
  ctl.state.elapsed += dt;
  const tr = TRACKS[ctl.state.track];
  if (ctl.state.elapsed >= tr.dur) {
    ctl.state.track = (ctl.state.track + 1) % TRACKS.length;
    ctl.state.elapsed = 0;
    ctl.lastSecond = -1;
  }
  const sec = Math.floor(ctl.state.elapsed);
  if (sec !== ctl.lastSecond) {
    ctl.lastSecond = sec;
    refreshLcd(ctl);
    return true;
  }
  return false;
}

function scheduleClock(ctl) {
  clearClock(ctl);
  if (ctl.reducedMotion || !ctl.visible || !ctl.pageVisible || !ctl.state.playing) return;
  ctl.lastClock = performance.now();
  const delay = Math.max(60, 1000 - (ctl.state.elapsed % 1) * 1000);
  ctl.clockTimer = setTimeout(() => {
    ctl.clockTimer = 0;
    if (advanceClock(ctl)) render(ctl);
    scheduleClock(ctl);
  }, delay);
}

function render(ctl) {
  ctl.renderer.render(ctl.scene, ctl.camera);
}

function applyKnob(ctl) {
  ctl.refs.knob.position.x = L.vol.x0 + ctl.state.volume * (L.vol.x1 - L.vol.x0);
}

function applyPress(item) {
  item.cap.position.z = item.baseZ - item.press * 0.035;
  if (item.glyphMesh) item.glyphMesh.position.z = item.glyphZ - item.press * 0.035;
}

function refreshLcd(ctl) {
  drawLcd(ctl.refs.lcd, ctl.cfg, ctl.state);
}

function perfAction(ctl, action, index) {
  if (action !== 'key') return;
  if (index === 1) {
    if (ctl.state.playing) advanceClock(ctl);
    ctl.state.playing = !ctl.state.playing;
    refreshLcd(ctl);
    ctl.refs.refreshPlayGlyph();
  } else if (index === 2) {
    if (ctl.state.playing) {
      advanceClock(ctl);
      ctl.state.playing = false;
      refreshLcd(ctl);
      ctl.refs.refreshPlayGlyph();
    }
  } else if (index === 0) {
    ctl.state.track = (ctl.state.track + TRACKS.length - 1) % TRACKS.length;
    ctl.state.elapsed = 0; ctl.lastSecond = 0;
    refreshLcd(ctl);
  } else if (index === 3) {
    ctl.state.track = (ctl.state.track + 1) % TRACKS.length;
    ctl.state.elapsed = 0; ctl.lastSecond = 0;
    refreshLcd(ctl);
  }
  scheduleClock(ctl);
}

function updatePointer(ctl, e) {
  ctl.pointerNDC.x = ((e.clientX - ctl.rect.left) / ctl.rect.width) * 2 - 1;
  ctl.pointerNDC.y = -((e.clientY - ctl.rect.top) / ctl.rect.height) * 2 + 1;
}

function pickAtPointer(ctl) {
  ctl.raycaster.setFromCamera(ctl.pointerNDC, ctl.camera);
  const hits = ctl.raycaster.intersectObjects(ctl.refs.interactives, false);
  for (let i = 0; i < hits.length; i++) {
    const ud = hits[i].object.userData;
    if (ud && ud.action) return hits[i];
  }
  return null;
}

function updateVolume(ctl) {
  ctl.refs.deck.updateMatrixWorld();
  ctl.tmpA.set(0, 0, 0.24).applyMatrix4(ctl.refs.deck.matrixWorld);
  ctl.tmpB.set(0, 0, 1).transformDirection(ctl.refs.deck.matrixWorld);
  ctl.dragPlane.setFromNormalAndCoplanarPoint(ctl.tmpB, ctl.tmpA);
  ctl.raycaster.setFromCamera(ctl.pointerNDC, ctl.camera);
  if (!ctl.raycaster.ray.intersectPlane(ctl.dragPlane, ctl.tmpC)) return;
  ctl.refs.deck.worldToLocal(ctl.tmpC);
  const v = (ctl.tmpC.x - L.vol.x0) / (L.vol.x1 - L.vol.x0);
  ctl.state.volume = Math.max(0, Math.min(1, v));
  applyKnob(ctl);
}

function resizeView(ctl) {
  const host = ctl.canvas.parentElement || ctl.canvas;
  const w = Math.max(1, Math.round(host.clientWidth || ctl.canvas.clientWidth || 720));
  const h = Math.max(1, Math.round(host.clientHeight || ctl.canvas.clientHeight || 360));
  ctl.renderer.setSize(w, h, false);
  ctl.camera.aspect = w / h;
  ctl.camera.updateProjectionMatrix();
  ctl.rect = ctl.canvas.getBoundingClientRect();
}

function tiltMoving(ctl) {
  return Math.abs(ctl.tgtRx - ctl.curRx) > 0.0008 || Math.abs(ctl.tgtRy - ctl.curRy) > 0.0008;
}

function pressMoving(ctl) {
  for (let i = 0; i < ctl.refs.pressables.length; i++) {
    const item = ctl.refs.pressables[i];
    if (Math.abs(item.target - item.press) > 0.002) return true;
  }
  return false;
}

function loopNeeded(ctl) {
  if (ctl.reducedMotion || !ctl.visible || !ctl.pageVisible) return false;
  return ctl.interactive && (tiltMoving(ctl) || pressMoving(ctl) || ctl.dragging);
}

function tick(ctl, ts) {
  ctl.rafId = 0;
  if (!ctl.visible || !ctl.pageVisible) { ctl.lastTs = 0; return; }
  const dt = ctl.lastTs ? Math.min(0.05, (ts - ctl.lastTs) / 1000) : 0.016;
  ctl.lastTs = ts;

  if (ctl.interactive && !ctl.reducedMotion) {
    const k = Math.min(1, dt * 9);
    ctl.curRx += (ctl.tgtRx - ctl.curRx) * k;
    ctl.curRy += (ctl.tgtRy - ctl.curRy) * k;
    ctl.refs.deck.rotation.x = ctl.curRx;
    ctl.refs.deck.rotation.y = ctl.curRy;
  }
  for (let i = 0; i < ctl.refs.pressables.length; i++) {
    const item = ctl.refs.pressables[i];
    if (ctl.reducedMotion) {
      if (item.press !== item.target) { item.press = item.target; applyPress(item); }
    } else if (item.press !== item.target) {
      item.press += (item.target - item.press) * Math.min(1, dt * 24);
      if (Math.abs(item.target - item.press) < 0.004) item.press = item.target;
      applyPress(item);
    }
  }
  advanceClock(ctl);
  render(ctl);
  if (loopNeeded(ctl)) schedule(ctl); else ctl.lastTs = 0;
}

function onPointerMove(ctl, e) {
  if (!ctl.interactive) return;
  ctl.rect = ctl.canvas.getBoundingClientRect();
  updatePointer(ctl, e);
  if (ctl.dragging) { updateVolume(ctl); schedule(ctl); return; }
  if (!ctl.reducedMotion) {
    ctl.tgtRy = BASE_RY + ctl.pointerNDC.x * 0.2;
    ctl.tgtRx = BASE_RX - ctl.pointerNDC.y * 0.11;
    schedule(ctl);
  }
  const hit = pickAtPointer(ctl);
  const action = hit ? hit.object.userData.action : null;
  ctl.canvas.style.cursor = action ? 'pointer' : 'default';
}

function onPointerDown(ctl, e) {
  if (!ctl.interactive) return;
  ctl.rect = ctl.canvas.getBoundingClientRect();
  updatePointer(ctl, e);
  const hit = pickAtPointer(ctl);
  if (!hit) return;
  const ud = hit.object.userData;
  e.preventDefault();
  try { ctl.canvas.setPointerCapture(e.pointerId); } catch (err) { /* ignore */ }
  if (ud.action === 'volume') {
    ctl.dragging = true;
    ctl.canvas.style.cursor = 'grabbing';
    updateVolume(ctl);
    schedule(ctl);
    return;
  }
  if (ud.action === 'key' || ud.action === 'aux') {
    const item = ctl.refs.pressables.find(p => p.action === ud.action && p.index === ud.index);
    if (item) {
      item.target = 1;
      if (ctl.reducedMotion) { item.press = 1; applyPress(item); }
      perfAction(ctl, ud.action, ud.index);
    }
    schedule(ctl);
  }
}

function releasePresses(ctl) {
  for (let i = 0; i < ctl.refs.pressables.length; i++) {
    const item = ctl.refs.pressables[i];
    item.target = 0;
    if (ctl.reducedMotion) { item.press = 0; applyPress(item); }
  }
}

function onPointerUp(ctl, e) {
  if (!ctl.interactive) return;
  if (ctl.dragging) {
    ctl.dragging = false;
    ctl.canvas.style.cursor = 'default';
  }
  releasePresses(ctl);
  try { ctl.canvas.releasePointerCapture(e.pointerId); } catch (err) { /* ignore */ }
  schedule(ctl);
}

function onPointerLeave(ctl) {
  if (!ctl.interactive || ctl.dragging) return;
  ctl.tgtRx = BASE_RX;
  ctl.tgtRy = BASE_RY;
  ctl.canvas.style.cursor = 'default';
  schedule(ctl);
}

function bindPointer(ctl) {
  if (!ctl.interactive) return;
  const sig = ctl.ac.signal;
  ctl.canvas.addEventListener('pointermove', e => onPointerMove(ctl, e), { signal: sig });
  ctl.canvas.addEventListener('pointerdown', e => onPointerDown(ctl, e), { signal: sig });
  ctl.canvas.addEventListener('pointerup', e => onPointerUp(ctl, e), { signal: sig });
  ctl.canvas.addEventListener('pointercancel', e => onPointerUp(ctl, e), { signal: sig });
  ctl.canvas.addEventListener('pointerleave', () => onPointerLeave(ctl), { signal: sig });
}

function bindLifecycle(ctl) {
  const sig = ctl.ac.signal;
  if (typeof ResizeObserver !== 'undefined') {
    ctl.ro = new ResizeObserver(() => { resizeView(ctl); render(ctl); });
    ctl.ro.observe(ctl.canvas.parentElement || ctl.canvas);
  }
  window.addEventListener('resize', () => {
    resizeView(ctl); render(ctl); ctl.rect = ctl.canvas.getBoundingClientRect();
  }, { signal: sig });
  if (typeof IntersectionObserver !== 'undefined') {
    ctl.io = new IntersectionObserver(entries => {
      for (let i = 0; i < entries.length; i++) ctl.visible = entries[i].isIntersecting;
      if (ctl.visible) { schedule(ctl); scheduleClock(ctl); } else clearClock(ctl);
    }, { rootMargin: '60px', threshold: 0.01 });
    ctl.io.observe(ctl.canvas);
  }
  document.addEventListener('visibilitychange', () => {
    ctl.pageVisible = !document.hidden;
    if (ctl.pageVisible) { schedule(ctl); scheduleClock(ctl); } else clearClock(ctl);
  }, { signal: sig });
}

function disposeCtl(ctl) {
  clearClock(ctl);
  if (ctl.rafId) cancelAnimationFrame(ctl.rafId);
  ctl.rafId = 0;
  ctl.ac.abort();
  if (ctl.ro) ctl.ro.disconnect();
  if (ctl.io) ctl.io.disconnect();
  const geos = new Set(), mats = new Set(), texs = new Set();
  ctl.scene.traverse(o => {
    if (o.geometry) geos.add(o.geometry);
    const m = o.material;
    if (!m) return;
    const arr = Array.isArray(m) ? m : [m];
    for (const mm of arr) {
      mats.add(mm);
      if (mm.map) texs.add(mm.map);
    }
  });
  geos.forEach(g => g.dispose());
  texs.forEach(t => t.dispose());
  mats.forEach(m => m.dispose());
  ctl.renderer.dispose();
}

function makePlayerApi(ctl) {
  return {
    key: ctl.theme.key, theme: ctl.theme, failed: false, state: ctl.state,
    render: () => render(ctl),
    get playing() { return ctl.state.playing; },
    setPlaying(next) {
      const nextOn = !!next;
      if (!nextOn && ctl.state.playing) advanceClock(ctl);
      ctl.state.playing = nextOn;
      refreshLcd(ctl);
      ctl.refs.refreshPlayGlyph();
      if (ctl.reducedMotion) render(ctl);
      else { schedule(ctl); scheduleClock(ctl); }
    },
    renderer: ctl.renderer, canvas: ctl.canvas,
    dispose() { disposeCtl(ctl); },
  };
}

export function createWalkman(canvas, themeKey, options = {}) {
  const theme = THEMES.find(t => t.key === themeKey) || THEMES[0];
  const cfg = CONFIG[theme.key];
  const reducedMotion = typeof options.reducedMotion === 'boolean'
    ? options.reducedMotion
    : (window.matchMedia && window.matchMedia('(prefers-reduced-motion: reduce)').matches);
  const interactive = options.interactive !== false;
  let renderer, ctl;
  try {
    renderer = new THREE.WebGLRenderer({
      canvas, antialias: true, alpha: true, powerPreference: 'high-performance',
    });
    ctl = {
      canvas, renderer, theme, cfg, interactive, reducedMotion,
      ...setupView(renderer, theme.key, cfg),
      visible: true, pageVisible: !document.hidden, rafId: 0, lastTs: 0,
      clockTimer: 0, lastClock: 0, dragging: false, curRx: BASE_RX, curRy: BASE_RY,
      tgtRx: BASE_RX, tgtRy: BASE_RY, lastSecond: Math.floor(TRACKS[0].start),
      rect: canvas.getBoundingClientRect(), ac: new AbortController(), ro: null, io: null,
    };
    ctl.lastSecond = Math.floor(ctl.state.elapsed);
    bindPointer(ctl);
    bindLifecycle(ctl);
    resizeView(ctl);
    render(ctl);
    if (!reducedMotion) { schedule(ctl); scheduleClock(ctl); }
    return makePlayerApi(ctl);
  } catch (err) {
    if (ctl) {
      try { disposeCtl(ctl); } catch (disposeErr) { /* ignore */ }
    } else if (renderer) {
      try { renderer.dispose(); } catch (disposeErr) { /* ignore */ }
    }
    return makeFallback(canvas, theme);
  }
}

export default { THEMES, createWalkman };
