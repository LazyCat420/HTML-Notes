/* Procedural monochrome Walkman theme data and canvas/geometry helpers.
 * No model files, no images, no network assets.
 */
import * as THREE from '../lib/three.module.min.js';

export const BASE_RX = -0.055;
export const BASE_RY = -0.035;

export const THEMES = [
  {
    key: 'mono-chamfer',
    name: 'MONO CHAMFER',
    index: '01',
    note: 'Matte carbon slab, stark paper faceplate, asymmetric chamfers. One wide display replaces the cassette deck; the rest is quiet negative space.',
    palette: [
      { name: 'Carbon', hex: '#111111' },
      { name: 'Paper', hex: '#f1f0ea' },
      { name: 'Ash', hex: '#8c8c86' },
      { name: 'Ink', hex: '#050505' },
    ],
  },
  {
    key: 'paper-negative',
    name: 'PAPER NEGATIVE',
    index: '02',
    note: 'Soft white shell wrapped around a deep black face, rounded corners and reversed light LCD. Smooth matte plastic, zero texture, maximum contrast.',
    palette: [
      { name: 'Paper', hex: '#e8e6df' },
      { name: 'Carbon', hex: '#111111' },
      { name: 'Ash', hex: '#8c8c86' },
      { name: 'Bone', hex: '#f1f0ea' },
    ],
  },
  {
    key: 'graphite-slab',
    name: 'GRAPHITE SLAB',
    index: '03',
    note: 'Low graphite case with a flat putty-grey face and almost no bevel. A left-weighted display and barcode marks keep it flat, graphic and raw.',
    palette: [
      { name: 'Graphite', hex: '#1b1b1b' },
      { name: 'Putty', hex: '#c9c8c1' },
      { name: 'Ink', hex: '#0a0a0a' },
      { name: 'Chalk', hex: '#f2f1ec' },
    ],
  },
];

export const CONFIG = {
  'mono-chamfer': {
    body: '#111111', bodyBevel: 0.026, bodyBevelSeg: 2, bodyDepth: 0.19,
    face: '#f1f0ea',
    bodyShape: 'chamfer', bodyCuts: { tl: 0.34, tr: 0.07, br: 0.34, bl: 0.07 },
    faceShape: 'chamfer', faceCuts: { tl: 0.22, tr: 0.04, br: 0.22, bl: 0.04 },
    trim: '#f1f0ea', frame: '#0b0b0b', dark: '#0b0b0b', key: '#111111', keyInk: '#f4f3ee',
    auxMat: '#2d2d2d', accent: '#0b0b0b', edge: '#ffffff', edgeOpacity: 0.18,
    lcdBg: '#0a0a0a', lcdFg: '#f4f3ee', lcdAccent: '#f4f3ee', lcdDim: '#888883',
    brandInk: '#111111', brandSub: '#666660',
    bodyRough: 0.82, bodyMetal: 0.08, faceRough: 0.84, faceMetal: 0.02,
    brandTitle: 'MONO SERIES', model: 'M-01 / CHAMFER',
    lcdHeader: 'MONO / 01 · SIDE A', lcdLayout: { x: 0, y: 0.42, w: 2.42, h: 0.66 },
    light: { hemiSky: '#f6f6f3', hemiGround: '#252525', hemiInt: 1.1, key: '#ffffff', keyInt: 2.0, rim: '#c8c8c4', rimInt: 0.7 },
  },
  'paper-negative': {
    body: '#e8e6df', bodyBevel: 0.036, bodyBevelSeg: 3, bodyDepth: 0.2,
    face: '#111111', bodyShape: 'round', faceShape: 'round',
    trim: '#111111', frame: '#050505', dark: '#050505', key: '#f1f0ea', keyInk: '#111111',
    auxMat: '#d2d0c8', accent: '#f1f0ea', edge: '#8c8c86', edgeOpacity: 0.28,
    lcdBg: '#f1f0ea', lcdFg: '#101010', lcdAccent: '#101010', lcdDim: '#767670',
    brandInk: '#f1f0ea', brandSub: '#b7b6ae',
    bodyRough: 0.68, bodyMetal: 0.02, faceRough: 0.78, faceMetal: 0.04,
    brandTitle: 'MONO SERIES', model: 'M-02 / NEGATIVE',
    lcdHeader: 'MONO / 02 · SIDE A', lcdLayout: { x: 0, y: 0.42, w: 2.3, h: 0.68 },
    light: { hemiSky: '#ffffff', hemiGround: '#4a4a4a', hemiInt: 1.15, key: '#ffffff', keyInt: 1.75, rim: '#dcdcd8', rimInt: 0.6 },
  },
  'graphite-slab': {
    body: '#1b1b1b', bodyBevel: 0.012, bodyBevelSeg: 1, bodyDepth: 0.17,
    face: '#c9c8c1', bodyShape: 'chamfer', bodyCuts: { tl: 0.06, tr: 0.06, br: 0.06, bl: 0.06 },
    faceShape: 'chamfer', faceCuts: { tl: 0.03, tr: 0.03, br: 0.03, bl: 0.03 },
    trim: '#101010', frame: '#0a0a0a', dark: '#050505', key: '#0f0f0f', keyInk: '#f2f1ec',
    auxMat: '#2f2f2f', accent: '#0f0f0f', edge: '#ffffff', edgeOpacity: 0.14,
    lcdBg: '#0a0a0a', lcdFg: '#f2f1ec', lcdAccent: '#f2f1ec', lcdDim: '#8a8a85',
    brandInk: '#101010', brandSub: '#5b5b57',
    bodyRough: 0.78, bodyMetal: 0.12, faceRough: 0.8, faceMetal: 0.08,
    brandTitle: 'MONO SERIES', model: 'M-03 / SLAB',
    lcdHeader: 'MONO / 03 · SIDE A', lcdLayout: { x: -0.55, y: 0.42, w: 2.45, h: 0.64 },
    light: { hemiSky: '#f4f4f1', hemiGround: '#2b2b2b', hemiInt: 1.08, key: '#ffffff', keyInt: 1.95, rim: '#cfcfca', rimInt: 0.65 },
  },
};

export const TRACKS = [
  { artist: 'BUCKETHEAD', title: 'SOOTHSAYER', dur: 242, start: 72 },
  { artist: 'MODEST MOUSE', title: 'DRAMAMINE', dur: 222, start: 0 },
  { artist: 'THE DECEMBERISTS', title: 'JULY, JULY', dur: 225, start: 40 },
];

export const L = {
  bodyW: 4.2, bodyH: 2.1,
  faceW: 3.86, faceH: 1.82,
  lcd: { x: 1.28, y: 0.50, w: 1.10, h: 0.52 },
  keysY: -0.58, keyW: 0.34, keyH: 0.20, keyXs: [-1.56, -1.12, -0.68, -0.24, 0.20],
  auxY: -0.82, auxW: 0.085, auxH: 0.09, auxXs: [0.80, 0.96, 1.12, 1.28, 1.44, 1.60],
  vol: { x0: 0.80, x1: 1.62, y: -0.57 },
  brand: { x: -1.27, y: -0.82 },
  keyKinds: ['prev', 'play', 'stop', 'next', 'eject'],
};

/* ---------- deterministic helpers ---------- */

function fmtTime(s) {
  const m = Math.floor(s / 60);
  const ss = Math.floor(s % 60);
  return (m < 10 ? '0' : '') + m + ':' + (ss < 10 ? '0' : '') + ss;
}

export function std(color, rough = 0.85, metal = 0.05) {
  return new THREE.MeshStandardMaterial({ color, roughness: rough, metalness: metal });
}

export function chamferRect(w, h, cuts) {
  const c = typeof cuts === 'number' ? { tl: cuts, tr: cuts, br: cuts, bl: cuts } : cuts || {};
  const tl = c.tl ?? 0.12, tr = c.tr ?? 0.12, br = c.br ?? 0.12, bl = c.bl ?? 0.12;
  const x = w / 2, y = h / 2;
  const s = new THREE.Shape();
  s.moveTo(-x + bl, -y);
  s.lineTo(x - br, -y);
  s.lineTo(x, -y + br);
  s.lineTo(x, y - tr);
  s.lineTo(x - tr, y);
  s.lineTo(-x + tl, y);
  s.lineTo(-x, y - tl);
  s.lineTo(-x, -y + bl);
  s.closePath();
  return s;
}

export function roundedRect(w, h, r) {
  const x = -w / 2, y = -h / 2;
  const s = new THREE.Shape();
  s.moveTo(x + r, y);
  s.lineTo(x + w - r, y);
  s.quadraticCurveTo(x + w, y, x + w, y + r);
  s.lineTo(x + w, y + h - r);
  s.quadraticCurveTo(x + w, y + h, x + w - r, y + h);
  s.lineTo(x + r, y + h);
  s.quadraticCurveTo(x, y + h, x, y + h - r);
  s.lineTo(x, y + r);
  s.quadraticCurveTo(x, y, x + r, y);
  return s;
}

export function extrudedSlab(shape, depth, bevel, bevelSegments = 2) {
  const g = new THREE.ExtrudeGeometry(shape, {
    depth,
    bevelEnabled: bevel > 0,
    bevelThickness: bevel,
    bevelSize: bevel,
    bevelSegments,
    steps: 1,
    curveSegments: 8,
  });
  g.translate(0, 0, -depth / 2);
  return g;
}

export function addEdges(mesh, color, opacity, threshold = 35) {
  const eg = new THREE.EdgesGeometry(mesh.geometry, threshold);
  const mat = new THREE.LineBasicMaterial({ color, transparent: opacity < 1, opacity, depthWrite: false });
  mesh.add(new THREE.LineSegments(eg, mat));
}

function drawGlyph(ctx, kind, ink) {
  ctx.clearRect(0, 0, 128, 80);
  ctx.fillStyle = ink;
  ctx.beginPath();
  if (kind === 'prev') {
    ctx.moveTo(82, 22); ctx.lineTo(48, 40); ctx.lineTo(82, 58); ctx.closePath(); ctx.fill();
    ctx.fillRect(40, 22, 7, 36);
  } else if (kind === 'next') {
    ctx.moveTo(46, 22); ctx.lineTo(80, 40); ctx.lineTo(46, 58); ctx.closePath(); ctx.fill();
    ctx.fillRect(81, 22, 7, 36);
  } else if (kind === 'play') {
    ctx.moveTo(48, 20); ctx.lineTo(48, 60); ctx.lineTo(88, 40); ctx.closePath(); ctx.fill();
  } else if (kind === 'pause') {
    ctx.fillRect(48, 21, 12, 38);
    ctx.fillRect(70, 21, 12, 38);
  } else if (kind === 'stop') {
    ctx.fillRect(45, 21, 38, 38);
  } else if (kind === 'eject') {
    ctx.moveTo(64, 20); ctx.lineTo(86, 48); ctx.lineTo(42, 48); ctx.closePath(); ctx.fill();
    ctx.fillRect(42, 54, 44, 7);
  }
}

export function makeGlyphTexture(kind, ink) {
  const c = document.createElement('canvas');
  c.width = 128; c.height = 80;
  const ctx = c.getContext('2d');
  drawGlyph(ctx, kind, ink);
  const t = new THREE.CanvasTexture(c);
  t.colorSpace = THREE.SRGBColorSpace;
  t.anisotropy = 4;
  return { texture: t, ctx };
}

export function drawGlyphForRefresh(ctx, kind, ink) {
  drawGlyph(ctx, kind, ink);
}

export function makeLcdTexture(cfg) {
  const lc = cfg.lcdLayout || L.lcd;
  const c = document.createElement('canvas');
  c.width = 640;
  c.height = Math.max(120, Math.round(640 * lc.h / lc.w));
  const t = new THREE.CanvasTexture(c);
  t.colorSpace = THREE.SRGBColorSpace;
  t.anisotropy = 4;
  return { canvas: c, ctx: c.getContext('2d'), texture: t };
}

export function drawLcd(lcd, cfg, state) {
  const { ctx, canvas } = lcd;
  const W = canvas.width, H = canvas.height;
  const tr = TRACKS[state.track];
  const pad = Math.round(H * 0.055);
  ctx.fillStyle = cfg.lcdBg;
  ctx.fillRect(0, 0, W, H);
  ctx.strokeStyle = cfg.lcdDim;
  ctx.globalAlpha = 0.42;
  ctx.lineWidth = 2;
  ctx.strokeRect(pad, pad, W - pad * 2, H - pad * 2);
  ctx.globalAlpha = 1;
  ctx.textBaseline = 'alphabetic';
  ctx.font = `600 ${Math.round(H * 0.082)}px ui-monospace, "DejaVu Sans Mono", "Liberation Mono", monospace`;
  ctx.fillStyle = cfg.lcdDim;
  ctx.textAlign = 'left';
  ctx.fillText(cfg.lcdHeader || 'MONO SERIES · SIDE A', pad * 2, H * 0.18);
  ctx.textAlign = 'right';
  ctx.fillStyle = cfg.lcdAccent;
  ctx.fillText(state.playing ? 'PLAY' : 'PAUSE', W - pad * 2, H * 0.18);
  ctx.textAlign = 'left';
  ctx.fillStyle = cfg.lcdFg;
  ctx.font = `700 ${Math.round(H * 0.17)}px ui-monospace, "DejaVu Sans Mono", "Liberation Mono", monospace`;
  ctx.fillText(tr.artist, pad * 2, H * 0.43);
  ctx.font = `500 ${Math.round(H * 0.135)}px ui-monospace, "DejaVu Sans Mono", "Liberation Mono", monospace`;
  ctx.fillStyle = cfg.lcdAccent;
  ctx.fillText('— ' + tr.title, pad * 2, H * 0.61);
  ctx.font = `600 ${Math.round(H * 0.115)}px ui-monospace, "DejaVu Sans Mono", "Liberation Mono", monospace`;
  ctx.fillStyle = cfg.lcdFg;
  ctx.fillText(fmtTime(state.elapsed) + ' / ' + fmtTime(tr.dur), pad * 2, H * 0.84);
  const bx = Math.round(W * 0.48), by = Math.round(H * 0.76);
  const bw = W - bx - pad * 2, bh = Math.max(6, Math.round(H * 0.042));
  ctx.fillStyle = cfg.lcdDim;
  ctx.globalAlpha = 0.45;
  ctx.fillRect(bx, by, bw, bh);
  ctx.globalAlpha = 1;
  ctx.fillStyle = cfg.lcdAccent;
  ctx.fillRect(bx, by, Math.max(0, Math.min(1, state.elapsed / tr.dur)) * bw, bh);
  ctx.fillStyle = 'rgba(0,0,0,0.10)';
  for (let y = 0; y < H; y += 4) ctx.fillRect(0, y, W, 1);
  lcd.texture.needsUpdate = true;
}

export function makeBrandTexture(cfg) {
  const c = document.createElement('canvas');
  c.width = 512; c.height = 112;
  const x = c.getContext('2d');
  x.clearRect(0, 0, 512, 112);
  x.textBaseline = 'alphabetic';
  x.fillStyle = cfg.brandInk;
  x.font = '700 34px ui-monospace, "DejaVu Sans Mono", "Liberation Mono", monospace';
  x.fillText(cfg.brandTitle, 16, 48);
  x.fillStyle = cfg.brandSub;
  x.font = '600 21px ui-monospace, "DejaVu Sans Mono", "Liberation Mono", monospace';
  x.fillText(cfg.model, 16, 88);
  x.textAlign = 'right';
  x.fillStyle = cfg.brandSub;
  x.font = '600 19px ui-monospace, "DejaVu Sans Mono", "Liberation Mono", monospace';
  x.fillText((cfg.model.match(/M-\d+/) || ['M-01'])[0].replace('-', '·'), 494, 46);
  const t = new THREE.CanvasTexture(c);
  t.colorSpace = THREE.SRGBColorSpace;
  t.anisotropy = 4;
  return t;
}

export function makeVolLabelTexture(cfg) {
  const c = document.createElement('canvas');
  c.width = 128; c.height = 64;
  const x = c.getContext('2d');
  x.clearRect(0, 0, 128, 64);
  x.fillStyle = cfg.lcdDim;
  x.font = '700 28px ui-monospace, "DejaVu Sans Mono", "Liberation Mono", monospace';
  x.textBaseline = 'middle';
  x.textAlign = 'center';
  x.fillText('VOL', 64, 34);
  const t = new THREE.CanvasTexture(c);
  t.colorSpace = THREE.SRGBColorSpace;
  t.anisotropy = 4;
  return t;
}
