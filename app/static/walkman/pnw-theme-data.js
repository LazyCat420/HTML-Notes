/* Procedural PNW Walkman theme data and canvas/geometry helpers.
 * No model files, no images, no network assets.
 */
import * as THREE from '../lib/three.module.min.js';

const TAU = Math.PI * 2;
export const BASE_RX = -0.055;
export const BASE_RY = -0.035;

export const THEMES = [
  {
    key: 'cascade-brutalist',
    name: 'CASCADE BRUTALIST',
    index: '01',
    note: 'Raw basalt and mist-grey concrete cut into a notched slab. Exposed seams, pale fir ghosts in fog, one quiet stripe of moss.',
    selected: false,
    palette: [
      { name: 'Basalt', hex: '#1f2220' },
      { name: 'Mist', hex: '#8b8e86' },
      { name: 'Bone', hex: '#dedbd0' },
      { name: 'Moss', hex: '#7c8a55' },
    ],
  },
  {
    key: 'river-futurist',
    name: 'RIVER FUTURIST',
    index: '02',
    note: 'Graphite and deep slate milled into precision chamfers, stitched with phosphor-teal seam light. Columbia fog bands drift behind technical brackets.',
    selected: false,
    palette: [
      { name: 'Graphite', hex: '#232c34' },
      { name: 'Slate', hex: '#3b4b57' },
      { name: 'Phosphor', hex: '#38d9c8' },
      { name: 'Mist', hex: '#cfd9dc' },
    ],
  },
  {
    key: 'understory-experimental',
    name: 'UNDERSTORY EXPERIMENTAL',
    index: '03',
    note: 'A split, offset body with a diagonal rust shard and exposed reels. Moss and terracotta break the grid while the controls stay legible.',
    selected: false,
    palette: [
      { name: 'Moss', hex: '#5a6642' },
      { name: 'Rust', hex: '#b25d3d' },
      { name: 'Bone', hex: '#ded4bb' },
      { name: 'Deep', hex: '#282a20' },
    ],
  },
  {
    key: 'cedar-soft',
    name: 'CEDAR SOFT',
    index: '04',
    note: 'Warm procedural cedar grain under a sage faceplate, cream keys and clay accents. Soft fog and vertical wood slats keep the tone gentle.',
    selected: false,
    palette: [
      { name: 'Cedar', hex: '#9b6a43' },
      { name: 'Sage', hex: '#76896d' },
      { name: 'Cream', hex: '#ede3cb' },
      { name: 'Clay', hex: '#c58f6d' },
    ],
  },
  {
    key: 'pnw-forest-canvas',
    name: 'PNW FOREST CANVAS',
    index: '05',
    note: 'Deep evergreen canvas, layered fir trunks and ferns, wrapped by a seeded procedural vine frame. The player is a basalt slab with bone face and moss keys.',
    selected: true,
    palette: [
      { name: 'Evergreen', hex: '#14251c' },
      { name: 'Basalt', hex: '#2a2f2a' },
      { name: 'Bone', hex: '#d9ceb4' },
      { name: 'Moss', hex: '#66784a' },
    ],
  },
];

export const CONFIG = {
  'cascade-brutalist': {
    body: '#202321', bodyTex: { style: 'concrete', base: '#565a55', dark: '#3f423e', light: '#74776f', seed: 11 },
    bodyBevel: 0.028, bodyBevelSeg: 1, bodyDepth: 0.19,
    face: '#7d7f78', faceTex: { style: 'concrete', base: '#84867e', dark: '#676a63', light: '#9a9c92', seed: 12 },
    bodyShape: 'chamfer', bodyCuts: { tl: 0.26, tr: 0.12, br: 0.26, bl: 0.12 },
    faceShape: 'chamfer', faceCuts: { tl: 0.18, tr: 0.08, br: 0.18, bl: 0.08 },
    trim: '#3e413d', frame: '#30332f', dark: '#191b1a', key: '#e2ded2', keyInk: '#1b1d1c',
    auxMat: '#4a4d48', accent: '#879056', edge: '#c9c8bd', edgeOpacity: 0.3,
    reelBg: '#0e100f', tape: '#2c2e2b', reelHub: '#b9b8ad', labelPaper: '#dedbd0', labelInk: '#1b1d1c',
    lcdBg: '#101410', lcdFg: '#e2e4d3', lcdAccent: '#b9c27a', lcdDim: '#77806a',
    brandInk: '#e4e1d4', brandSub: '#b9c27a',
    bodyRough: 0.93, bodyMetal: 0.05, faceRough: 0.95, faceMetal: 0.02,
    brandTitle: 'PNW SERIES', model: 'W-01 / CASCADE', label: 'CASCADE MIX — SIDE A',
    light: { hemiSky: '#dfe3e6', hemiGround: '#282a26', hemiInt: 1.05, key: '#fff8ea', keyInt: 2.1, rim: '#a9b2b5', rimInt: 0.7 },
  },
  'river-futurist': {
    body: '#232c34', bodyTex: { style: 'brushed', base: '#263039', dark: '#1a2228', light: '#465764', seed: 21 },
    bodyBevel: 0.014, bodyBevelSeg: 2, bodyDepth: 0.17,
    face: '#34434f', faceTex: { style: 'brushed', base: '#364652', dark: '#2a3742', light: '#4b5f6d', seed: 22 },
    bodyShape: 'chamfer', bodyCuts: { tl: 0.36, tr: 0.08, br: 0.36, bl: 0.08 },
    faceShape: 'chamfer', faceCuts: { tl: 0.28, tr: 0.06, br: 0.28, bl: 0.06 },
    trim: '#1d262d', frame: '#182027', dark: '#0f151a', key: '#cfd9dc', keyInk: '#122028',
    auxMat: '#2b3842', accent: '#38d9c8', edge: '#5fe9db', edgeOpacity: 0.7,
    reelBg: '#081014', tape: '#17313a', reelHub: '#9ed9d6', labelPaper: '#c9d6d8', labelInk: '#132229',
    lcdBg: '#061216', lcdFg: '#d8f6f2', lcdAccent: '#3ee6d4', lcdDim: '#3c7d7a',
    brandInk: '#d4e2e4', brandSub: '#3ee6d4',
    bodyRough: 0.42, bodyMetal: 0.6, faceRough: 0.38, faceMetal: 0.55,
    brandTitle: 'RIVER SERIES', model: 'W-02 / RIVER', label: 'COLUMBIA FOG — SIDE A',
    light: { hemiSky: '#bfe0e4', hemiGround: '#12202a', hemiInt: 1.0, key: '#edfaff', keyInt: 2.3, rim: '#38d9c8', rimInt: 1.2 },
  },
  'understory-experimental': {
    body: '#2c3025', bodyTex: { style: 'bark', base: '#30352a', dark: '#20241b', light: '#444b38', seed: 31 },
    bodyBevel: 0.018, bodyBevelSeg: 2, bodyDepth: 0.18,
    face: '#5a6642', faceTex: { style: 'concrete', base: '#5f6b46', dark: '#495437', light: '#738052', seed: 32 },
    bodyShape: 'split', bodyCuts: { tl: 0.14, tr: 0.24, br: 0.1, bl: 0.2 },
    faceShape: 'split', faceCuts: { tl: 0.14, tr: 0.24, br: 0.1, bl: 0.2 },
    trim: '#3a3d2c', frame: '#26291d', dark: '#181a14', key: '#ded4bb', keyInk: '#262a20',
    auxMat: '#a9553a', accent: '#c7643f', edge: '#d9cfb5', edgeOpacity: 0.34,
    reelBg: '#14160f', tape: '#3d4a2c', reelHub: '#ded4bb', labelPaper: '#ded4bb', labelInk: '#262a20',
    lcdBg: '#101509', lcdFg: '#e7e0c7', lcdAccent: '#d7794f', lcdDim: '#8a8f62',
    brandInk: '#e7e0c7', brandSub: '#d7794f', shard: '#a9553a', plate2: '#4a5537',
    bodyRough: 0.86, bodyMetal: 0.08, faceRough: 0.88, faceMetal: 0.04,
    brandTitle: 'UNDERSTORY', model: 'W-03 / SPLIT', label: 'MOSS & SHARD — SIDE A',
    reelR: 0.26,
    light: { hemiSky: '#e1dcc4', hemiGround: '#262b1b', hemiInt: 1.05, key: '#fff0d6', keyInt: 2.15, rim: '#c7643f', rimInt: 0.85 },
  },
  'cedar-soft': {
    body: '#9b6a43', bodyTex: { style: 'wood', base: '#9b6a43', dark: '#6d482c', light: '#c08a5c', seed: 41 },
    bodyBevel: 0.032, bodyBevelSeg: 3, bodyDepth: 0.2,
    face: '#76896d', faceTex: { style: 'wood', base: '#76896d', dark: '#5d7057', light: '#93a488', seed: 42 },
    bodyShape: 'round', faceShape: 'round',
    trim: '#5b3f2b', frame: '#3d2b1e', dark: '#2c2119', key: '#ede3cb', keyInk: '#3b3427',
    auxMat: '#c58f6d', accent: '#c58f6d', edge: '#e0c39c', edgeOpacity: 0.18,
    reelBg: '#1b1712', tape: '#4d5a3a', reelHub: '#e7dbc0', labelPaper: '#eee3ca', labelInk: '#3b3427',
    lcdBg: '#161b12', lcdFg: '#efe6cf', lcdAccent: '#d9a57f', lcdDim: '#8d9372',
    brandInk: '#f0e6cf', brandSub: '#d9a57f',
    bodyRough: 0.82, bodyMetal: 0.02, faceRough: 0.86, faceMetal: 0.02,
    brandTitle: 'CEDAR SERIES', model: 'W-04 / CEDAR', label: 'CEDAR ROOM — SIDE A',
    light: { hemiSky: '#f1e6cf', hemiGround: '#3a3326', hemiInt: 1.12, key: '#fff4e2', keyInt: 2.0, rim: '#c58f6d', rimInt: 0.6 },
  },
  'pnw-forest-canvas': {
    body: '#2a2f2a', bodyTex: { style: 'bark', base: '#343a33', dark: '#1d221e', light: '#525b4b', seed: 51 },
    bodyBevel: 0.022, bodyBevelSeg: 2, bodyDepth: 0.2,
    face: '#d9ceb4', faceTex: { style: 'concrete', base: '#d9ceb4', dark: '#bdb196', light: '#ece3cc', seed: 52 },
    bodyShape: 'round', faceShape: 'round',
    trim: '#1d211d', frame: '#151915', dark: '#0e110e', key: '#66784a', keyInk: '#eef0dd',
    auxMat: '#3d4834', accent: '#d9ceb4', edge: '#b9c19a', edgeOpacity: 0.26,
    reelBg: '#0c110d', tape: '#3a4d37', reelHub: '#d9ceb4', labelPaper: '#dfd5bc', labelInk: '#1d221c',
    lcdBg: '#0c1410', lcdFg: '#e8e9d5', lcdAccent: '#a9bf7a', lcdDim: '#5f7a5d',
    brandInk: '#efe9d8', brandSub: '#b8c58c',
    bodyRough: 0.9, bodyMetal: 0.06, faceRough: 0.9, faceMetal: 0.03,
    brandTitle: 'FOREST SERIES', model: 'W-05 / PNW', label: 'OLD GROWTH — SIDE A',
    light: { hemiSky: '#dce6d4', hemiGround: '#1a241c', hemiInt: 1.08, key: '#fff6e2', keyInt: 2.15, rim: '#9fb27a', rimInt: 0.8 },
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
  window: { x: -0.66, y: 0.36, w: 2.14, h: 0.78 },
  lcd: { x: 1.28, y: 0.50, w: 1.10, h: 0.52 },
  keysY: -0.58, keyW: 0.34, keyH: 0.20, keyXs: [-1.56, -1.12, -0.68, -0.24, 0.20],
  auxY: -0.82, auxW: 0.085, auxH: 0.09, auxXs: [0.80, 0.96, 1.12, 1.28, 1.44, 1.60],
  vol: { x0: 0.80, x1: 1.62, y: -0.57 },
  brand: { x: -1.27, y: -0.82 },
  keyKinds: ['prev', 'play', 'stop', 'next', 'eject'],
};

/* ---------- deterministic helpers ---------- */

export function mulberry32(seed) {
  let started = false;
  return () => {
    if (!started) {
      started = true;
      THREE.MathUtils.seededRandom(seed);
    }
    return THREE.MathUtils.seededRandom();
  };
}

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

export function makeGrainTexture(o) {
  const c = document.createElement('canvas');
  c.width = 512; c.height = 256;
  const x = c.getContext('2d');
  const rnd = mulberry32(o.seed || 1);
  x.fillStyle = o.base;
  x.fillRect(0, 0, 512, 256);
  if (o.style === 'wood') {
    for (let i = 0; i < 30; i++) {
      const y0 = rnd() * 256;
      x.strokeStyle = i % 3 === 0 ? o.light : o.dark;
      x.globalAlpha = 0.12 + rnd() * 0.18;
      x.lineWidth = 1.5 + rnd() * 3.2;
      x.beginPath();
      for (let px = 0; px <= 512; px += 32) {
        const yy = y0 + Math.sin(px * 0.012 + i * 1.7) * (6 + rnd() * 7) + Math.sin(px * 0.04 + i) * 2.5;
        if (px === 0) x.moveTo(px, yy); else x.lineTo(px, yy);
      }
      x.stroke();
    }
    for (let k = 0; k < 4; k++) {
      const kx = 40 + rnd() * 430, ky = 30 + rnd() * 196;
      for (let r = 4; r <= 18; r += 4) {
        x.globalAlpha = 0.14;
        x.strokeStyle = o.dark;
        x.lineWidth = 1.2;
        x.beginPath();
        x.ellipse(kx, ky, r * 1.9, r, 0.18, 0, TAU);
        x.stroke();
      }
    }
  } else if (o.style === 'concrete') {
    for (let i = 0; i < 90; i++) {
      const w = 14 + rnd() * 90, h = 8 + rnd() * 44;
      x.globalAlpha = 0.04 + rnd() * 0.07;
      x.fillStyle = rnd() > 0.5 ? o.dark : o.light;
      x.fillRect(rnd() * 512, rnd() * 256, w, h);
    }
    for (let i = 0; i < 420; i++) {
      x.globalAlpha = 0.05 + rnd() * 0.1;
      x.fillStyle = rnd() > 0.5 ? o.dark : o.light;
      x.fillRect(rnd() * 512, rnd() * 256, 1 + rnd() * 2.4, 1 + rnd() * 2.4);
    }
    x.globalAlpha = 0.13;
    x.strokeStyle = o.dark;
    x.lineWidth = 2;
    x.beginPath();
    x.moveTo(256, 0); x.lineTo(256, 256);
    x.moveTo(0, 128); x.lineTo(512, 128);
    x.stroke();
  } else if (o.style === 'bark') {
    for (let i = 0; i < 46; i++) {
      const xPos = rnd() * 512, y0 = rnd() * 256;
      x.strokeStyle = i % 2 ? o.dark : o.light;
      x.globalAlpha = 0.1 + rnd() * 0.16;
      x.lineWidth = 2 + rnd() * 5;
      x.beginPath();
      x.moveTo(xPos, y0);
      x.quadraticCurveTo(xPos + (rnd() - 0.5) * 14, y0 + 40, xPos + (rnd() - 0.5) * 8, y0 + 70 + rnd() * 90);
      x.stroke();
    }
    for (let i = 0; i < 8; i++) {
      x.globalAlpha = 0.18;
      x.fillStyle = o.dark;
      x.fillRect(rnd() * 512, 0, 2 + rnd() * 3, 256);
    }
  } else {
    for (let i = 0; i < 34; i++) {
      x.strokeStyle = i % 2 ? o.light : o.dark;
      x.globalAlpha = 0.06 + rnd() * 0.1;
      x.lineWidth = 1 + rnd() * 1.4;
      x.beginPath();
      x.moveTo(0, rnd() * 256);
      x.lineTo(512, rnd() * 256);
      x.stroke();
    }
  }
  x.globalAlpha = 1;
  const t = new THREE.CanvasTexture(c);
  t.colorSpace = THREE.SRGBColorSpace;
  t.wrapS = t.wrapT = THREE.RepeatWrapping;
  t.repeat.set(0.55, 0.55);
  t.anisotropy = 4;
  return t;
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
  const c = document.createElement('canvas');
  c.width = 640; c.height = 290;
  const t = new THREE.CanvasTexture(c);
  t.colorSpace = THREE.SRGBColorSpace;
  t.anisotropy = 4;
  return { canvas: c, ctx: c.getContext('2d'), texture: t };
}

export function drawLcd(lcd, cfg, state) {
  const { ctx, canvas } = lcd;
  const W = canvas.width, H = canvas.height;
  const tr = TRACKS[state.track];
  ctx.fillStyle = cfg.lcdBg;
  ctx.fillRect(0, 0, W, H);
  ctx.strokeStyle = cfg.lcdDim;
  ctx.globalAlpha = 0.42;
  ctx.lineWidth = 2;
  ctx.strokeRect(10, 10, W - 20, H - 20);
  ctx.globalAlpha = 1;
  ctx.textBaseline = 'alphabetic';
  ctx.font = '600 22px ui-monospace, "DejaVu Sans Mono", "Liberation Mono", monospace';
  ctx.fillStyle = cfg.lcdDim;
  ctx.textAlign = 'left';
  ctx.fillText('PNW SERIES · SIDE A', 30, 46);
  ctx.textAlign = 'right';
  ctx.fillStyle = cfg.lcdAccent;
  ctx.fillText(state.playing ? 'PLAY' : 'PAUSE', W - 30, 46);
  ctx.textAlign = 'left';
  ctx.fillStyle = cfg.lcdFg;
  ctx.font = '700 46px ui-monospace, "DejaVu Sans Mono", "Liberation Mono", monospace';
  ctx.fillText(tr.artist, 30, 116);
  ctx.font = '500 38px ui-monospace, "DejaVu Sans Mono", "Liberation Mono", monospace';
  ctx.fillStyle = cfg.lcdAccent;
  ctx.fillText('— ' + tr.title, 30, 168);
  ctx.font = '600 32px ui-monospace, "DejaVu Sans Mono", "Liberation Mono", monospace';
  ctx.fillStyle = cfg.lcdFg;
  ctx.fillText(fmtTime(state.elapsed) + ' / ' + fmtTime(tr.dur), 30, 240);
  const bx = 300, by = 220, bw = W - bx - 30, bh = 12;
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

export function makeLabelTexture(cfg) {
  const c = document.createElement('canvas');
  c.width = 512; c.height = 64;
  const x = c.getContext('2d');
  x.fillStyle = cfg.labelPaper;
  x.fillRect(0, 0, 512, 64);
  x.fillStyle = cfg.accent;
  x.globalAlpha = 0.85;
  x.fillRect(0, 0, 12, 64);
  x.globalAlpha = 1;
  x.fillStyle = cfg.labelInk;
  x.font = '700 23px ui-monospace, "DejaVu Sans Mono", "Liberation Mono", monospace';
  x.textBaseline = 'middle';
  x.fillText(cfg.label, 26, 34);
  x.strokeStyle = cfg.labelInk;
  x.globalAlpha = 0.28;
  x.lineWidth = 2;
  x.beginPath(); x.moveTo(16, 8); x.lineTo(496, 8); x.moveTo(16, 56); x.lineTo(496, 56); x.stroke();
  x.globalAlpha = 1;
  const t = new THREE.CanvasTexture(c);
  t.colorSpace = THREE.SRGBColorSpace;
  t.anisotropy = 4;
  return t;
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
  x.fillText((cfg.model.match(/W-\d+/) || ['W-01'])[0].replace('-', '·'), 494, 46);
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
