/* Procedural Three.js deck geometry for the PNW Walkman themes. */
import * as THREE from '../lib/three.module.min.js';
import {
  L, std, chamferRect, roundedRect, extrudedSlab, addEdges, makeGrainTexture,
  makeGlyphTexture, drawGlyphForRefresh, makeLcdTexture, makeLabelTexture,
  makeBrandTexture, makeVolLabelTexture,
} from './pnw-theme-data.js';

function makeMaterials(cfg) {
  const bodyTex = cfg.bodyTex ? makeGrainTexture(cfg.bodyTex) : null;
  const faceTex = cfg.faceTex ? makeGrainTexture(cfg.faceTex) : null;
  const bodyMat = new THREE.MeshStandardMaterial({
    color: bodyTex ? 0xffffff : cfg.body, map: bodyTex,
    roughness: cfg.bodyRough ?? 0.88, metalness: cfg.bodyMetal ?? 0.05,
  });
  const faceMat = new THREE.MeshStandardMaterial({
    color: faceTex ? 0xffffff : cfg.face, map: faceTex,
    roughness: cfg.faceRough ?? 0.88, metalness: cfg.faceMetal ?? 0.04,
  });
  return {
    bodyMat, faceMat,
    trimMat: std(cfg.trim, 0.55, 0.3), frameMat: std(cfg.frame, 0.6, 0.2),
    darkMat: std(cfg.dark, 0.75, 0.12), keyMat: std(cfg.key, 0.72, 0.06),
    auxMat: std(cfg.auxMat, 0.68, 0.1),
    accentMat: new THREE.MeshBasicMaterial({ color: cfg.accent, toneMapped: false }),
    reelTapeMat: std(cfg.tape, 0.85, 0.02), reelHubMat: std(cfg.reelHub, 0.6, 0.15),
  };
}

function addBody(deck, cfg, mats) {
  const bodyDepth = cfg.bodyDepth ?? 0.19;
  const bevel = cfg.bodyBevel ?? 0.02;
  const segs = cfg.bodyBevelSeg ?? 2;
  if (cfg.bodyShape === 'split') {
    const mShape = chamferRect(2.62, 2.12, { tl: 0.12, tr: 0.06, br: 0.16, bl: 0.08 });
    const main = new THREE.Mesh(extrudedSlab(mShape, bodyDepth, bevel, segs), mats.bodyMat);
    main.position.set(-0.80, 0.0, -0.01);
    addEdges(main, cfg.edge, cfg.edgeOpacity ?? 0.3, 34);
    deck.add(main);

    const rShape = chamferRect(1.82, 1.98, { tl: 0.22, tr: 0.10, br: 0.22, bl: 0.06 });
    const rGeo = extrudedSlab(rShape, bodyDepth - 0.02, bevel, segs);
    const right = new THREE.Mesh(rGeo, std(cfg.plate2, cfg.bodyRough ?? 0.85, cfg.bodyMetal ?? 0.05));
    right.position.set(1.10, -0.06, 0.0);
    right.rotation.z = -0.035;
    addEdges(right, cfg.edge, cfg.edgeOpacity ?? 0.3, 34);
    deck.add(right);

    const shard = new THREE.Mesh(new THREE.BoxGeometry(0.42, 2.15, 0.13), std(cfg.shard, 0.82, 0.08));
    shard.position.set(0.58, 0.04, -0.055);
    shard.rotation.z = 0.32;
    addEdges(shard, cfg.edge, (cfg.edgeOpacity ?? 0.3) * 0.8, 30);
    deck.add(shard);
    return bodyDepth / 2 + bevel;
  }
  const shape = cfg.bodyShape === 'round'
    ? roundedRect(L.bodyW, L.bodyH, 0.16)
    : chamferRect(L.bodyW, L.bodyH, cfg.bodyCuts);
  const body = new THREE.Mesh(extrudedSlab(shape, bodyDepth, bevel, segs), mats.bodyMat);
  addEdges(body, cfg.edge, cfg.edgeOpacity ?? 0.3, 34);
  deck.add(body);
  return bodyDepth / 2 + bevel;
}

function addSeamDetails(deck, themeKey, cfg, mats, faceFront) {
  if (themeKey === 'cascade-brutalist') {
    const seam = new THREE.Mesh(new THREE.BoxGeometry(0.018, 1.68, 0.006), mats.darkMat);
    seam.position.set(0.57, 0.02, faceFront + 0.001);
    deck.add(seam);
    const seam2 = new THREE.Mesh(new THREE.BoxGeometry(1.62, 0.015, 0.006), mats.darkMat);
    seam2.position.set(-1.02, 0.842, faceFront + 0.001);
    deck.add(seam2);
    const moss = new THREE.Mesh(new THREE.BoxGeometry(0.42, 0.032, 0.008), mats.accentMat);
    moss.position.set(-1.68, 0.842, faceFront + 0.004);
    deck.add(moss);
  } else if (themeKey === 'river-futurist') {
    const strips = [[1.28, 0.84, 1.04, 0.016], [0.585, 0.46, 0.016, 0.96], [-0.68, -0.845, 2.08, 0.014], [1.28, -0.42, 0.66, 0.012]];
    for (const [x, y, w, h] of strips) {
      const m = new THREE.Mesh(new THREE.BoxGeometry(w, h, 0.008), mats.accentMat);
      m.position.set(x, y, faceFront + 0.003);
      deck.add(m);
    }
  } else if (themeKey === 'understory-experimental') {
    const frac = new THREE.Mesh(new THREE.BoxGeometry(0.62, 0.016, 0.006), mats.accentMat);
    frac.position.set(-1.55, 0.84, faceFront + 0.003);
    frac.rotation.z = 0.28;
    deck.add(frac);
  } else if (themeKey === 'cedar-soft') {
    const clay = new THREE.Mesh(new THREE.BoxGeometry(0.92, 0.03, 0.008), mats.accentMat);
    clay.position.set(-1.26, 0.86, faceFront + 0.003);
    deck.add(clay);
  } else if (themeKey === 'pnw-forest-canvas') {
    const strip = new THREE.Mesh(new THREE.BoxGeometry(1.42, 0.026, 0.008), std(cfg.key, 0.75, 0.04));
    strip.position.set(-1.14, 0.862, faceFront + 0.003);
    deck.add(strip);
  }
}

function addFaceplate(deck, themeKey, cfg, mats, bodyFront) {
  const faceDepth = 0.05, faceBevel = 0.006;
  const facePosZ = bodyFront + 0.018;
  const faceFront = facePosZ + faceDepth / 2 + faceBevel;
  if (cfg.faceShape === 'split') {
    const lShape = chamferRect(2.48, 1.84, { tl: 0.28, tr: 0.05, br: 0.05, bl: 0.12 });
    const left = new THREE.Mesh(extrudedSlab(lShape, faceDepth, faceBevel, 2), mats.faceMat);
    left.position.set(-0.71, 0.0, facePosZ);
    addEdges(left, cfg.edge, (cfg.edgeOpacity ?? 0.3) * 0.7, 34);
    deck.add(left);
    const rShape = chamferRect(1.30, 1.74, { tl: 0.06, tr: 0.24, br: 0.10, bl: 0.04 });
    const right = new THREE.Mesh(extrudedSlab(rShape, faceDepth, faceBevel, 2), mats.faceMat);
    right.position.set(1.30, -0.06, facePosZ);
    addEdges(right, cfg.edge, (cfg.edgeOpacity ?? 0.3) * 0.7, 34);
    deck.add(right);
  } else {
    const shape = cfg.faceShape === 'round'
      ? roundedRect(L.faceW, L.faceH, 0.13)
      : chamferRect(L.faceW, L.faceH, cfg.faceCuts);
    const face = new THREE.Mesh(extrudedSlab(shape, faceDepth, faceBevel, 2), mats.faceMat);
    face.position.z = facePosZ;
    addEdges(face, cfg.edge, (cfg.edgeOpacity ?? 0.3) * 0.55, 34);
    deck.add(face);
  }
  addSeamDetails(deck, themeKey, cfg, mats, faceFront);
  return faceFront;
}

function addCassette(deck, refs, cfg, mats, faceFront) {
  const win = L.window, wf = 0.045;
  const frameBars = new THREE.Group();
  frameBars.position.set(win.x, win.y, faceFront + 0.028);
  const barGeoH = new THREE.BoxGeometry(win.w + wf, wf, 0.058);
  const barGeoV = new THREE.BoxGeometry(wf, win.h + wf, 0.058);
  const top = new THREE.Mesh(barGeoH, mats.frameMat); top.position.y = win.h / 2; frameBars.add(top);
  const bot = new THREE.Mesh(barGeoH, mats.frameMat); bot.position.y = -win.h / 2; frameBars.add(bot);
  const lft = new THREE.Mesh(barGeoV, mats.frameMat); lft.position.x = -win.w / 2; frameBars.add(lft);
  const rgt = new THREE.Mesh(barGeoV, mats.frameMat); rgt.position.x = win.w / 2; frameBars.add(rgt);
  deck.add(frameBars);

  const cassetteBg = new THREE.Mesh(
    new THREE.PlaneGeometry(win.w - 0.02, win.h - 0.02),
    new THREE.MeshBasicMaterial({ color: cfg.reelBg, toneMapped: true })
  );
  cassetteBg.position.set(win.x, win.y, faceFront + 0.004);
  deck.add(cassetteBg);

  const labelMesh = new THREE.Mesh(
    new THREE.PlaneGeometry(1.42, 0.095),
    new THREE.MeshBasicMaterial({ map: makeLabelTexture(cfg), toneMapped: false })
  );
  labelMesh.position.set(win.x, win.y + 0.305, faceFront + 0.008);
  deck.add(labelMesh);

  const tapeSpan = new THREE.Mesh(new THREE.BoxGeometry(0.72, 0.16, 0.02), mats.reelTapeMat);
  tapeSpan.position.set(win.x, win.y - 0.02, faceFront + 0.012);
  deck.add(tapeSpan);

  const reelR = cfg.reelR ?? 0.23;
  const tapeGeo = new THREE.TorusGeometry(reelR * 0.78, reelR * 0.28, 8, 26);
  const hubGeo = new THREE.CylinderGeometry(reelR * 0.4, reelR * 0.4, 0.032, 20);
  hubGeo.rotateX(Math.PI / 2);
  const spokeGeo = new THREE.BoxGeometry(reelR * 0.92, 0.024, 0.012);
  const pinGeo = new THREE.CylinderGeometry(0.032, 0.032, 0.022, 14);
  pinGeo.rotateX(Math.PI / 2);
  const reelZs = faceFront + 0.052;
  for (let i = 0; i < 2; i++) {
    const g = new THREE.Group();
    g.position.set(win.x + (i === 0 ? -0.50 : 0.50), win.y - 0.02, reelZs);
    g.add(new THREE.Mesh(tapeGeo, mats.reelTapeMat));
    const hub = new THREE.Mesh(hubGeo, mats.reelHubMat);
    hub.position.z = 0.012;
    g.add(hub);
    for (let k = 0; k < 3; k++) {
      const spoke = new THREE.Mesh(spokeGeo, mats.reelHubMat);
      spoke.position.z = 0.03;
      spoke.rotation.z = k * Math.PI / 3;
      g.add(spoke);
    }
    const pin = new THREE.Mesh(pinGeo, mats.darkMat);
    pin.position.z = 0.038;
    g.add(pin);
    g.rotation.z = i === 0 ? 0.4 : 1.1;
    deck.add(g);
    refs.reels.push(g);
  }
}

function faceCornerScrews(themeKey, cfg) {
  if (themeKey === 'understory-experimental') {
    const inset = cut => Math.max(0.07, cut - 0.01);
    return [
      [-1.88, 0.92 - inset(0.28)],
      [1.88, 0.81 - inset(0.24)],
      [1.88, -0.93 + inset(0.10)],
      [-1.88, -0.92 + inset(0.12)],
    ];
  }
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

function addLcdAndBrand(deck, refs, themeKey, cfg, mats, faceFront) {
  const lc = L.lcd;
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
  const screwPos = faceCornerScrews(themeKey, cfg);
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
    const line = new THREE.Mesh(auxLineGeo, i === 2 ? std(cfg.dark, 0.7, 0.1) : mats.accentMat);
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
  const groove = new THREE.Mesh(new THREE.BoxGeometry(trackW - 0.12, 0.009, 0.006), mats.accentMat);
  groove.position.set(trackMid, vol.y, faceFront + 0.034);
  deck.add(groove);
  const knob = new THREE.Mesh(new THREE.BoxGeometry(0.058, 0.125, 0.07), mats.keyMat);
  knob.position.set(vol.x0 + state.volume * (vol.x1 - vol.x0), vol.y, faceFront + 0.052);
  knob.userData = { action: 'volume' };
  deck.add(knob);
  const grip = new THREE.Mesh(new THREE.BoxGeometry(0.009, 0.082, 0.004), mats.darkMat);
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
    deck, reels: [], pressables: [], interactives: [],
    glyphs: null, lcd: null, knob: null, refreshPlayGlyph: null,
  };
  const mats = makeMaterials(cfg);
  const bodyFront = addBody(deck, cfg, mats);
  const faceFront = addFaceplate(deck, themeKey, cfg, mats, bodyFront);
  addCassette(deck, refs, cfg, mats, faceFront);
  addLcdAndBrand(deck, refs, themeKey, cfg, mats, faceFront);
  addTransportKeys(deck, refs, cfg, mats, faceFront, state);
  addAuxKeys(deck, refs, cfg, mats, faceFront);
  addVolumeSlider(deck, refs, cfg, mats, faceFront, state);
  return refs;
}
