/* Procedural Three.js deck geometry for the monochrome Walkman themes. */
import * as THREE from '../lib/three.module.min.js';
import {
  L, std, chamferRect, roundedRect, extrudedSlab, addEdges,
  makeGlyphTexture, drawGlyphForRefresh, makeLcdTexture,
  makeBrandTexture, makeVolLabelTexture,
} from './pnw-theme-data.js';

function makeMaterials(cfg) {
  const bodyMat = std(cfg.body, cfg.bodyRough ?? 0.88, cfg.bodyMetal ?? 0.05);
  const faceMat = std(cfg.face, cfg.faceRough ?? 0.88, cfg.faceMetal ?? 0.04);
  return {
    bodyMat, faceMat,
    trimMat: std(cfg.trim, 0.55, 0.3), frameMat: std(cfg.frame, 0.6, 0.2),
    darkMat: std(cfg.dark, 0.75, 0.12), keyMat: std(cfg.key, 0.72, 0.06),
    auxMat: std(cfg.auxMat, 0.68, 0.1),
    controlInkMat: std(cfg.keyInk, 0.72, 0.04),
    edgeMat: std(cfg.edge, 0.45, 0.4),
    accentMat: new THREE.MeshBasicMaterial({ color: cfg.accent, toneMapped: false }),
  };
}

function addBody(deck, cfg, mats) {
  const bodyDepth = cfg.bodyDepth ?? 0.19;
  const bevel = cfg.bodyBevel ?? 0.02;
  const segs = cfg.bodyBevelSeg ?? 2;
  const shape = cfg.bodyShape === 'round'
    ? roundedRect(L.bodyW, L.bodyH, 0.16)
    : chamferRect(L.bodyW, L.bodyH, cfg.bodyCuts);
  const body = new THREE.Mesh(extrudedSlab(shape, bodyDepth, bevel, segs), mats.bodyMat);
  addEdges(body, cfg.edge, cfg.edgeOpacity ?? 0.3, 34);
  deck.add(body);
  return bodyDepth / 2 + bevel;
}

function addSeamDetails(deck, themeKey, mats, faceFront) {
  if (themeKey === 'mono-chamfer') {
    const bar = new THREE.Mesh(new THREE.BoxGeometry(0.075, 0.66, 0.008), mats.accentMat);
    bar.position.set(-1.62, 0.42, faceFront + 0.003);
    deck.add(bar);
  } else if (themeKey === 'paper-negative') {
    const rule = new THREE.Mesh(new THREE.BoxGeometry(3.38, 0.018, 0.008), mats.accentMat);
    rule.position.set(0, -0.22, faceFront + 0.003);
    deck.add(rule);
    const block = new THREE.Mesh(new THREE.BoxGeometry(0.34, 0.34, 0.008), mats.accentMat);
    block.position.set(1.56, 0.53, faceFront + 0.003);
    deck.add(block);
  } else if (themeKey === 'graphite-slab') {
    const bars = [[1.20, 0.60], [1.35, 0.42], [1.50, 0.66], [1.65, 0.36]];
    for (const [x, h] of bars) {
      const bar = new THREE.Mesh(new THREE.BoxGeometry(0.055, h, 0.008), mats.accentMat);
      bar.position.set(x, 0.42, faceFront + 0.003);
      deck.add(bar);
    }
  }
}

function addFaceplate(deck, themeKey, cfg, mats, bodyFront) {
  const faceDepth = 0.05, faceBevel = 0.006;
  const facePosZ = bodyFront + 0.018;
  const faceFront = facePosZ + faceDepth / 2 + faceBevel;
  const shape = cfg.faceShape === 'round'
    ? roundedRect(L.faceW, L.faceH, 0.13)
    : chamferRect(L.faceW, L.faceH, cfg.faceCuts);
  const face = new THREE.Mesh(extrudedSlab(shape, faceDepth, faceBevel, 2), mats.faceMat);
  face.position.z = facePosZ;
  addEdges(face, cfg.edge, (cfg.edgeOpacity ?? 0.3) * 0.55, 34);
  deck.add(face);
  addSeamDetails(deck, themeKey, mats, faceFront);
  return faceFront;
}

function faceCornerScrews(cfg) {
  const halfW = 1.93, halfH = 0.91, side = 0.07;
  if (cfg.faceShape === 'round') {
    return [[-halfW + side, halfH - side], [halfW - side, halfH - side],
      [halfW - side, -halfH + side], [-halfW + side, -halfH + side]];
  }
  const cuts = cfg.faceCuts || {};
  const inset = cut => Math.max(side, (cut ?? 0) - 0.01);
  return [
    [-halfW + side, halfH - inset(cuts.tl)],
    [halfW - side, halfH - inset(cuts.tr)],
    [halfW - side, -halfH + inset(cuts.br)],
    [-halfW + side, -halfH + inset(cuts.bl)],
  ];
}

function addLcdAndBrand(deck, refs, cfg, mats, faceFront) {
  const lc = cfg.lcdLayout || L.lcd;
  const bezel = new THREE.Mesh(new THREE.BoxGeometry(lc.w + 0.08, lc.h + 0.07, 0.03), mats.frameMat);
  bezel.position.set(lc.x, lc.y, faceFront + 0.016);
  deck.add(bezel);
  const lcd = makeLcdTexture(cfg);
  const lcdMesh = new THREE.Mesh(
    new THREE.PlaneGeometry(lc.w, lc.h),
    new THREE.MeshBasicMaterial({ map: lcd.texture, toneMapped: false })
  );
  lcdMesh.position.set(lc.x, lc.y, faceFront + 0.033);
  deck.add(lcdMesh);
  refs.lcd = lcd;

  const plate = new THREE.Mesh(new THREE.BoxGeometry(0.60, 0.13, 0.02), mats.trimMat);
  plate.position.set(L.brand.x, L.brand.y, faceFront + 0.012);
  deck.add(plate);
  const brand = new THREE.Mesh(
    new THREE.PlaneGeometry(0.57, 0.115),
    new THREE.MeshBasicMaterial({ map: makeBrandTexture(cfg), transparent: true, depthWrite: false, toneMapped: false })
  );
  brand.position.set(L.brand.x, L.brand.y, faceFront + 0.024);
  deck.add(brand);

  const screwGeo = new THREE.CylinderGeometry(0.024, 0.024, 0.02, 12);
  screwGeo.rotateX(Math.PI / 2);
  const screwMat = std(cfg.edge, 0.45, 0.6);
  const screwPos = faceCornerScrews(cfg);
  for (const [sx, sy] of screwPos) {
    const s = new THREE.Mesh(screwGeo, screwMat);
    s.position.set(sx, sy, faceFront + 0.016);
    deck.add(s);
  }
  const ventGeo = new THREE.BoxGeometry(0.26, 0.01, 0.006);
  for (let i = 0; i < 3; i++) {
    const v = new THREE.Mesh(ventGeo, mats.darkMat);
    v.position.set(-0.42, -0.775 - i * 0.028, faceFront + 0.002);
    deck.add(v);
  }
}

function addTransportKeys(deck, refs, cfg, mats, faceFront, state) {
  const keyGeo = new THREE.BoxGeometry(L.keyW, L.keyH, 0.085);
  const recessGeo = new THREE.BoxGeometry(L.keyW + 0.045, L.keyH + 0.035, 0.02);
  const glyphGeo = new THREE.PlaneGeometry(0.19, 0.115);
  refs.glyphs = {};
  for (let i = 0; i < L.keyXs.length; i++) {
    const kind = L.keyKinds[i];
    const glyphKind = kind === 'play' ? (state.playing ? 'pause' : 'play') : kind;
    const glyph = makeGlyphTexture(glyphKind, cfg.keyInk);
    refs.glyphs[kind] = glyph;
    const g = new THREE.Group();
    g.position.set(L.keyXs[i], L.keysY, faceFront);
    const recess = new THREE.Mesh(recessGeo, mats.darkMat);
    recess.position.z = 0.01;
    g.add(recess);
    const cap = new THREE.Mesh(keyGeo, mats.keyMat);
    cap.position.z = 0.055;
    cap.userData = { action: 'key', index: i };
    g.add(cap);
    const glyphMesh = new THREE.Mesh(
      glyphGeo,
      new THREE.MeshBasicMaterial({ map: glyph.texture, transparent: true, depthWrite: false, toneMapped: false })
    );
    glyphMesh.position.z = 0.0995;
    g.add(glyphMesh);
    deck.add(g);
    refs.interactives.push(cap);
    refs.pressables.push({ cap, glyphMesh, baseZ: 0.055, glyphZ: 0.0995, press: 0, target: 0, action: 'key', index: i });
  }
  refs.refreshPlayGlyph = () => {
    const g = refs.glyphs.play;
    drawGlyphForRefresh(g.ctx, state.playing ? 'pause' : 'play', cfg.keyInk);
    g.texture.needsUpdate = true;
  };
}

function addAuxKeys(deck, refs, cfg, mats, faceFront) {
  const auxGeo = new THREE.BoxGeometry(L.auxW, L.auxH, 0.055);
  const auxLineGeo = new THREE.BoxGeometry(0.045, 0.01, 0.004);
  for (let i = 0; i < L.auxXs.length; i++) {
    const g = new THREE.Group();
    g.position.set(L.auxXs[i], L.auxY, faceFront + 0.02);
    const cap = new THREE.Mesh(auxGeo, i === 2 ? mats.accentMat : mats.auxMat);
    cap.position.z = 0.02;
    cap.userData = { action: 'aux', index: i };
    g.add(cap);
    const line = new THREE.Mesh(auxLineGeo, mats.controlInkMat);
    line.position.z = 0.029;
    cap.add(line);
    deck.add(g);
    refs.interactives.push(cap);
    refs.pressables.push({ cap, glyphMesh: null, baseZ: 0.02, glyphZ: 0, press: 0, target: 0, action: 'aux', index: i });
  }
}

function addVolumeSlider(deck, refs, cfg, mats, faceFront, state) {
  const vol = L.vol;
  const trackMid = (vol.x0 + vol.x1) / 2;
  const trackW = vol.x1 - vol.x0 + 0.08;
  const track = new THREE.Mesh(new THREE.BoxGeometry(trackW, 0.046, 0.024), mats.frameMat);
  track.position.set(trackMid, vol.y, faceFront + 0.02);
  track.userData = { action: 'volume' };
  deck.add(track);
  const groove = new THREE.Mesh(new THREE.BoxGeometry(trackW - 0.12, 0.009, 0.006), mats.edgeMat);
  groove.position.set(trackMid, vol.y, faceFront + 0.034);
  deck.add(groove);
  const knob = new THREE.Mesh(new THREE.BoxGeometry(0.058, 0.125, 0.07), mats.keyMat);
  knob.position.set(vol.x0 + state.volume * (vol.x1 - vol.x0), vol.y, faceFront + 0.052);
  knob.userData = { action: 'volume' };
  deck.add(knob);
  const grip = new THREE.Mesh(new THREE.BoxGeometry(0.009, 0.082, 0.004), mats.controlInkMat);
  grip.position.z = 0.037;
  knob.add(grip);
  refs.knob = knob;
  refs.interactives.push(track, knob);

  const volLabel = new THREE.Mesh(
    new THREE.PlaneGeometry(0.17, 0.08),
    new THREE.MeshBasicMaterial({ map: makeVolLabelTexture(cfg), transparent: true, depthWrite: false, toneMapped: false })
  );
  volLabel.position.set(0.645, vol.y, faceFront + 0.006);
  deck.add(volLabel);
}

export function buildDeck(themeKey, cfg, state) {
  const deck = new THREE.Group();
  const refs = {
    deck, pressables: [], interactives: [],
    glyphs: null, lcd: null, knob: null, refreshPlayGlyph: null,
  };
  const mats = makeMaterials(cfg);
  const bodyFront = addBody(deck, cfg, mats);
  const faceFront = addFaceplate(deck, themeKey, cfg, mats, bodyFront);
  addLcdAndBrand(deck, refs, cfg, mats, faceFront);
  addTransportKeys(deck, refs, cfg, mats, faceFront, state);
  addAuxKeys(deck, refs, cfg, mats, faceFront);
  addVolumeSlider(deck, refs, cfg, mats, faceFront, state);
  return refs;
}
