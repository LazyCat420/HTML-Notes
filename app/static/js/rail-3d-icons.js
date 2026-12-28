/**
 * Three.js 3-Tone Toon Ink spinning 3D repo icons for #app-rail.
 *
 * Uses ONE shared WebGLRenderer (<canvas class="rail-3d-canvas">) with
 * per-icon setViewport/setScissor cells so 12+ spinning 3D repo silhouettes
 * consume only a single WebGL context, pause when hidden, respect
 * prefers-reduced-motion, and fall back gracefully when WebGL is unavailable.
 */
import * as THREE from '../lib/three.module.min.js';

export const REPO_SHAPES = Object.freeze({
    'html-notes': 'notes',
    'doc-client': 'book',
    'trading-client': 'trading',
    'braindeadbot-client': 'bot',
    'music-player': 'cassette',
    'youtube-wallgarden': 'crt',
    'portal-client': 'portal',
    'prism-client': 'prism',
    'spark-console': 'spark',
    'drift-king': 'car',
    'pinball-knight': 'knight',
    'treesearch-client': 'tree',
    'sync-hub': 'git',
    'saddle': 'horse',
});

export function resolveRepoShape(appId) {
    const key = String(appId || '').trim().toLowerCase();
    if (REPO_SHAPES[key]) return REPO_SHAPES[key];
    for (const [prefix, shape] of Object.entries(REPO_SHAPES)) {
        if (key.includes(prefix.replace('-client', ''))) return shape;
    }
    return 'octa';
}

function createThreeToneGradient() {
    // 3 stark monochrome toon stops: deep shadow (#121212), mid gray (#787878), crisp white (#f8f8f8)
    const data = new Uint8Array([
        18, 18, 18, 255,
        120, 120, 120, 255,
        248, 248, 248, 255,
    ]);
    const gradientTexture = new THREE.DataTexture(data, 3, 1, THREE.RGBAFormat);
    gradientTexture.minFilter = THREE.NearestFilter;
    gradientTexture.magFilter = THREE.NearestFilter;
    gradientTexture.generateMipmaps = false;
    gradientTexture.needsUpdate = true;
    return gradientTexture;
}

function addPart(group, geometry, toonMaterial, edgeMaterial, pos, rot) {
    const mesh = new THREE.Mesh(geometry, toonMaterial);
    const edges = new THREE.LineSegments(new THREE.EdgesGeometry(geometry, 24), edgeMaterial);
    mesh.add(edges);
    if (pos) mesh.position.set(pos[0], pos[1], pos[2]);
    if (rot) mesh.rotation.set(rot[0], rot[1], rot[2]);
    group.add(mesh);
    return mesh;
}

function buildExtrudedShape(points, depth) {
    const shape = new THREE.Shape();
    points.forEach(([x, y], idx) => {
        if (idx === 0) shape.moveTo(x, y);
        else shape.lineTo(x, y);
    });
    shape.closePath();
    const extrudedGeometry = new THREE.ExtrudeGeometry(shape, { depth, bevelEnabled: false });
    extrudedGeometry.translate(0, 0, -depth / 2);
    return extrudedGeometry;
}

function buildNotesGroup(toonMaterial, edgeMaterial) {
    const iconGroup = new THREE.Group();
    const slab = new THREE.BoxGeometry(1.12, 0.14, 0.86);
    addPart(iconGroup, slab, toonMaterial, edgeMaterial, [-0.16, -0.34, -0.18], [0, -0.14, 0.06]);
    addPart(iconGroup, slab.clone(), toonMaterial, edgeMaterial, [0, 0, 0], [0, 0, 0]);
    addPart(iconGroup, slab.clone(), toonMaterial, edgeMaterial, [0.16, 0.34, 0.18], [0, 0.14, -0.06]);
    return iconGroup;
}

function buildBookGroup(toonMaterial, edgeMaterial) {
    const iconGroup = new THREE.Group();
    addPart(iconGroup, new THREE.BoxGeometry(0.18, 1.18, 0.92), toonMaterial, edgeMaterial, [-0.46, 0, 0]);
    addPart(iconGroup, new THREE.BoxGeometry(0.92, 0.14, 0.86), toonMaterial, edgeMaterial, [0.06, -0.50, 0]);
    addPart(iconGroup, new THREE.BoxGeometry(0.84, 0.72, 0.76), toonMaterial, edgeMaterial, [0.04, -0.04, 0]);
    addPart(iconGroup, new THREE.BoxGeometry(0.92, 0.14, 0.86), toonMaterial, edgeMaterial, [0.06, 0.44, 0], [0, 0, 0.12]);
    return iconGroup;
}

function buildTradingGroup(toonMaterial, edgeMaterial) {
    const iconGroup = new THREE.Group();
    addPart(iconGroup, new THREE.BoxGeometry(1.52, 0.16, 0.56), toonMaterial, edgeMaterial, [0, -0.62, 0]);
    addPart(iconGroup, new THREE.BoxGeometry(0.32, 0.58, 0.34), toonMaterial, edgeMaterial, [-0.46, -0.25, 0]);
    addPart(iconGroup, new THREE.BoxGeometry(0.32, 0.96, 0.34), toonMaterial, edgeMaterial, [0, -0.06, 0]);
    addPart(iconGroup, new THREE.BoxGeometry(0.32, 1.40, 0.34), toonMaterial, edgeMaterial, [0.46, 0.16, 0]);
    return iconGroup;
}

function buildBotGroup(toonMaterial, edgeMaterial) {
    const iconGroup = new THREE.Group();
    addPart(iconGroup, new THREE.BoxGeometry(1.12, 0.90, 0.88), toonMaterial, edgeMaterial, [0, -0.06, 0]);
    addPart(iconGroup, new THREE.BoxGeometry(0.84, 0.24, 0.16), toonMaterial, edgeMaterial, [0, 0.06, 0.48]);
    addPart(iconGroup, new THREE.BoxGeometry(0.16, 0.32, 0.16), toonMaterial, edgeMaterial, [0, 0.56, 0]);
    addPart(iconGroup, new THREE.BoxGeometry(0.30, 0.18, 0.30), toonMaterial, edgeMaterial, [0, 0.78, 0]);
    addPart(iconGroup, new THREE.BoxGeometry(0.16, 0.36, 0.30), toonMaterial, edgeMaterial, [-0.64, -0.06, 0]);
    addPart(iconGroup, new THREE.BoxGeometry(0.16, 0.36, 0.30), toonMaterial, edgeMaterial, [0.64, -0.06, 0]);
    return iconGroup;
}

function buildCassetteGroup(toonMaterial, edgeMaterial) {
    const iconGroup = new THREE.Group();
    addPart(iconGroup, new THREE.BoxGeometry(1.38, 0.88, 0.34), toonMaterial, edgeMaterial, [0, 0, 0]);
    const spool = new THREE.CylinderGeometry(0.20, 0.20, 0.44, 8);
    addPart(iconGroup, spool, toonMaterial, edgeMaterial, [-0.32, 0.06, 0], [Math.PI / 2, 0, 0]);
    addPart(iconGroup, spool.clone(), toonMaterial, edgeMaterial, [0.32, 0.06, 0], [Math.PI / 2, 0, 0]);
    addPart(iconGroup, new THREE.BoxGeometry(0.86, 0.22, 0.40), toonMaterial, edgeMaterial, [0, -0.32, 0]);
    return iconGroup;
}

function buildCrtGroup(toonMaterial, edgeMaterial) {
    const iconGroup = new THREE.Group();
    addPart(iconGroup, new THREE.BoxGeometry(1.24, 0.96, 0.84), toonMaterial, edgeMaterial, [0, 0.04, -0.06]);
    addPart(iconGroup, new THREE.BoxGeometry(0.72, 0.18, 0.52), toonMaterial, edgeMaterial, [0, -0.54, -0.06]);
    const play = buildExtrudedShape([[-0.22, -0.26], [0.30, 0], [-0.22, 0.26]], 0.20);
    addPart(iconGroup, play, toonMaterial, edgeMaterial, [0, 0.04, 0.46]);
    return iconGroup;
}

function buildSparkGroup(toonMaterial, edgeMaterial) {
    const iconGroup = new THREE.Group();
    const bolt = buildExtrudedShape([
        [0.10, 0.78], [-0.42, 0.02], [-0.04, 0.02],
        [-0.22, -0.78], [0.44, -0.04], [0.06, -0.04],
    ], 0.30);
    addPart(iconGroup, bolt, toonMaterial, edgeMaterial, [0, 0, 0]);
    return iconGroup;
}

function buildCarGroup(toonMaterial, edgeMaterial) {
    const iconGroup = new THREE.Group();
    addPart(iconGroup, new THREE.BoxGeometry(1.42, 0.34, 0.74), toonMaterial, edgeMaterial, [0, -0.14, 0]);
    addPart(iconGroup, new THREE.BoxGeometry(0.74, 0.30, 0.64), toonMaterial, edgeMaterial, [-0.08, 0.18, 0]);
    const wheel = new THREE.CylinderGeometry(0.20, 0.20, 0.86, 8);
    addPart(iconGroup, wheel, toonMaterial, edgeMaterial, [-0.42, -0.30, 0], [Math.PI / 2, 0, 0]);
    addPart(iconGroup, wheel.clone(), toonMaterial, edgeMaterial, [0.42, -0.30, 0], [Math.PI / 2, 0, 0]);
    return iconGroup;
}

function buildKnightGroup(toonMaterial, edgeMaterial) {
    const iconGroup = new THREE.Group();
    const shield = buildExtrudedShape([
        [-0.48, 0.62], [0.48, 0.62], [0.48, 0.0], [0, -0.68], [-0.48, 0.0],
    ], 0.28);
    addPart(iconGroup, shield, toonMaterial, edgeMaterial, [0, 0, -0.06]);
    addPart(iconGroup, new THREE.IcosahedronGeometry(0.26, 0), toonMaterial, edgeMaterial, [0, 0.08, 0.30]);
    return iconGroup;
}

function buildTreeGroup(toonMaterial, edgeMaterial) {
    const iconGroup = new THREE.Group();
    const node = new THREE.BoxGeometry(0.36, 0.36, 0.36);
    addPart(iconGroup, node, toonMaterial, edgeMaterial, [0, 0.54, 0]);
    addPart(iconGroup, node.clone(), toonMaterial, edgeMaterial, [-0.46, -0.38, 0.14]);
    addPart(iconGroup, node.clone(), toonMaterial, edgeMaterial, [0.46, -0.38, -0.14]);
    addPart(iconGroup, new THREE.BoxGeometry(0.12, 0.62, 0.12), toonMaterial, edgeMaterial, [-0.22, 0.08, 0.06], [0, 0, -0.44]);
    addPart(iconGroup, new THREE.BoxGeometry(0.12, 0.62, 0.12), toonMaterial, edgeMaterial, [0.22, 0.08, -0.06], [0, 0, 0.44]);
    return iconGroup;
}

function buildGitGroup(toonMaterial, edgeMaterial) {
    const iconGroup = new THREE.Group();
    const node = new THREE.SphereGeometry(0.26, 8, 8);
    addPart(iconGroup, node, toonMaterial, edgeMaterial, [-0.34, 0.46, 0]);
    addPart(iconGroup, node.clone(), toonMaterial, edgeMaterial, [-0.34, -0.42, 0]);
    addPart(iconGroup, node.clone(), toonMaterial, edgeMaterial, [0.42, -0.42, 0]);
    addPart(iconGroup, new THREE.BoxGeometry(0.14, 0.88, 0.14), toonMaterial, edgeMaterial, [-0.34, 0.02, 0]);
    addPart(iconGroup, new THREE.BoxGeometry(0.76, 0.14, 0.14), toonMaterial, edgeMaterial, [0.04, -0.42, 0]);
    return iconGroup;
}

function buildHorseGroup(toonMaterial, edgeMaterial) {
    const iconGroup = new THREE.Group();
    // Low-poly 3D horse matching the rail's 3-tone toon ink primitive style.
    addPart(iconGroup, new THREE.BoxGeometry(0.92, 0.40, 0.36), toonMaterial, edgeMaterial, [-0.10, -0.02, 0]);
    addPart(iconGroup, new THREE.BoxGeometry(0.28, 0.56, 0.24), toonMaterial, edgeMaterial, [0.30, 0.30, 0], [0, 0, -0.35]);
    addPart(iconGroup, new THREE.BoxGeometry(0.46, 0.20, 0.22), toonMaterial, edgeMaterial, [0.54, 0.48, 0], [0, 0, -0.42]);
    const ear = new THREE.ConeGeometry(0.06, 0.18, 4);
    addPart(iconGroup, ear, toonMaterial, edgeMaterial, [0.38, 0.68, 0.06], [0, 0, -0.15]);
    addPart(iconGroup, ear.clone(), toonMaterial, edgeMaterial, [0.38, 0.68, -0.06], [0, 0, -0.15]);
    addPart(iconGroup, new THREE.BoxGeometry(0.14, 0.46, 0.14), toonMaterial, edgeMaterial, [-0.64, 0.02, 0], [0, 0, 0.48]);
    const leg = new THREE.BoxGeometry(0.14, 0.50, 0.11);
    addPart(iconGroup, leg, toonMaterial, edgeMaterial, [-0.44, -0.40, 0.12]);
    addPart(iconGroup, leg.clone(), toonMaterial, edgeMaterial, [-0.44, -0.40, -0.12]);
    addPart(iconGroup, leg.clone(), toonMaterial, edgeMaterial, [0.22, -0.40, 0.12]);
    addPart(iconGroup, leg.clone(), toonMaterial, edgeMaterial, [0.22, -0.40, -0.12]);
    return iconGroup;
}

function buildRepoGroup(shape, toonMaterial, edgeMaterial) {
    switch (shape) {
        case 'notes': return buildNotesGroup(toonMaterial, edgeMaterial);
        case 'book': return buildBookGroup(toonMaterial, edgeMaterial);
        case 'trading': return buildTradingGroup(toonMaterial, edgeMaterial);
        case 'bot': return buildBotGroup(toonMaterial, edgeMaterial);
        case 'cassette': return buildCassetteGroup(toonMaterial, edgeMaterial);
        case 'crt': return buildCrtGroup(toonMaterial, edgeMaterial);
        case 'portal': {
            const iconGroup = new THREE.Group();
            addPart(iconGroup, new THREE.TorusGeometry(0.60, 0.22, 6, 10), toonMaterial, edgeMaterial);
            return iconGroup;
        }
        case 'prism': {
            const iconGroup = new THREE.Group();
            addPart(iconGroup, new THREE.CylinderGeometry(0.76, 0.76, 1.18, 3), toonMaterial, edgeMaterial);
            return iconGroup;
        }
        case 'spark': return buildSparkGroup(toonMaterial, edgeMaterial);
        case 'car': return buildCarGroup(toonMaterial, edgeMaterial);
        case 'knight': return buildKnightGroup(toonMaterial, edgeMaterial);
        case 'tree': return buildTreeGroup(toonMaterial, edgeMaterial);
        case 'git': return buildGitGroup(toonMaterial, edgeMaterial);
        case 'horse': return buildHorseGroup(toonMaterial, edgeMaterial);
        default: {
            const iconGroup = new THREE.Group();
            addPart(iconGroup, new THREE.OctahedronGeometry(0.76, 0), toonMaterial, edgeMaterial);
            return iconGroup;
        }
    }
}

function createIconScene(shape, toonMaterial, edgeMaterial, phase) {
    const scene = new THREE.Scene();
    // Calibrated key/ambient ratio so MeshToonMaterial spans all 3 discrete bands
    // (ink-black shadow, mid-gray side planes, pure white key facets) instead of clipping white.
    const ambientLight = new THREE.AmbientLight(0xffffff, 0.14);
    const keyLight = new THREE.DirectionalLight(0xffffff, 1.35);
    keyLight.position.set(-2.8, 2.4, 1.7);
    const rimLight = new THREE.DirectionalLight(0xffffff, 0.22);
    rimLight.position.set(2.4, -1.6, 0.8);
    scene.add(ambientLight, keyLight, rimLight);

    const group = buildRepoGroup(shape, toonMaterial, edgeMaterial);
    group.rotation.set(0.42, phase, 0);
    scene.add(group);
    return { scene, group };
}

function disposeGroup(group) {
    group.traverse(obj => {
        if (obj.geometry) obj.geometry.dispose();
    });
}

function isLightThemeActive() {
    const activeTheme = document.documentElement.getAttribute('data-theme');
    return activeTheme === 'egg' || activeTheme === 'pastel';
}

class Rail3DManager {
    constructor() {
        this.rail = null;
        this.canvas = null;
        this.renderer = null;
        this.camera = new THREE.PerspectiveCamera(34, 1, 0.1, 20);
        this.camera.position.set(0, 0, 3.75);
        this.gradientMap = null;
        this.toonMat = null;
        this.edgeMat = null;
        this.items = [];
        this.rafId = 0;
        this.lastTs = 0;
        this.webglFailed = false;
        this.resizeObserver = null;
        this._pauseTokens = new Set();
        this._rectsDirty = true;
        this._cachedRailRect = null;
        this._cachedClipRect = null;
        this._cachedListEl = null;
        this._sizeVec = new THREE.Vector2();
        this.reducedMotion = window.matchMedia
            ? window.matchMedia('(prefers-reduced-motion: reduce)')
            : null;
        this._boundTick = (ts) => this._tick(ts);
        this._boundTheme = () => this._syncTheme();
        this._boundVis = () => this._syncRunning();
        this._boundInvalidateRects = () => { this._rectsDirty = true; };
    }

    _ensureRenderer(rail) {
        if (this.webglFailed) return false;
        if (!this.canvas) {
            this.canvas = document.createElement('canvas');
            this.canvas.className = 'rail-3d-canvas';
            this.canvas.setAttribute('aria-hidden', 'true');
            this.canvas.addEventListener('webglcontextlost', (e) => {
                e.preventDefault();
                this._fallbackTo2D();
            });
        }
        if (this.canvas.parentElement !== rail) {
            rail.appendChild(this.canvas);
        }
        if (!this.renderer) {
            try {
                this.renderer = new THREE.WebGLRenderer({
                    canvas: this.canvas,
                    alpha: true,
                    antialias: true,
                    powerPreference: 'low-power',
                });
                this.renderer.setClearColor(0x000000, 0);
                this.renderer.outputColorSpace = THREE.SRGBColorSpace;
                this.gradientMap = createThreeToneGradient();
                this.toonMat = new THREE.MeshToonMaterial({
                    color: 0xffffff,
                    gradientMap: this.gradientMap,
                });
                this.edgeMat = new THREE.LineBasicMaterial({
                    color: isLightThemeActive() ? 0x0a0a0a : 0xffffff,
                });
                window.addEventListener('hn:theme', this._boundTheme);
                document.addEventListener('visibilitychange', this._boundVis);
                window.addEventListener('resize', this._boundInvalidateRects, { passive: true });
            } catch {
                this._fallbackTo2D();
                return false;
            }
        }
        if (!this.resizeObserver && typeof ResizeObserver !== 'undefined') {
            this.resizeObserver = new ResizeObserver(() => {
                this._rectsDirty = true;
                this._renderFrame(0);
                this._syncRunning();
            });
            this.resizeObserver.observe(rail);
        }
        return true;
    }

    _fallbackTo2D() {
        this.webglFailed = true;
        this._stopLoop();
        if (this.canvas) this.canvas.style.display = 'none';
        if (this.rail) this.rail.classList.add('rail-3d-fallback');
    }

    _syncTheme() {
        if (!this.edgeMat) return;
        this.edgeMat.color.setHex(isLightThemeActive() ? 0x0a0a0a : 0xffffff);
        this._renderFrame(0);
    }

    _clearItems() {
        for (const it of this.items) {
            disposeGroup(it.group);
        }
        this.items = [];
    }

    sync(rail) {
        if (!rail) return;
        this.rail = rail;
        const slots = Array.from(rail.querySelectorAll('.rail-icon-3d[data-app-id]'));
        if (!slots.length) {
            this.stop();
            return;
        }
        if (!this._ensureRenderer(rail)) {
            rail.classList.add('rail-3d-fallback');
            return;
        }
        rail.classList.remove('rail-3d-fallback');
        this.canvas.style.display = 'block';

        this._clearItems();
        slots.forEach((slot, idx) => {
            const shape = resolveRepoShape(slot.getAttribute('data-app-id'));
            const phase = 0.45 + idx * 0.55;
            const { scene, group } = createIconScene(shape, this.toonMat, this.edgeMat, phase);
            const item = { slot, link: slot.closest('.rail-item'), scene, group, hovered: false };
            if (item.link) {
                item.link.addEventListener('mouseenter', () => { item.hovered = true; });
                item.link.addEventListener('mouseleave', () => { item.hovered = false; });
                item.link.addEventListener('focus', () => { item.hovered = true; });
                item.link.addEventListener('blur', () => { item.hovered = false; });
            }
            this.items.push(item);
        });

        const listEl = rail.querySelector('.rail-list');
        if (this._cachedListEl && this._cachedListEl !== listEl) {
            this._cachedListEl.removeEventListener('scroll', this._boundInvalidateRects);
        }
        this._cachedListEl = listEl;
        if (listEl) {
            listEl.addEventListener('scroll', this._boundInvalidateRects, { passive: true });
        }
        this._rectsDirty = true;

        this._renderFrame(0);
        this._syncRunning();
    }

    setPaused(paused, token = 'default') {
        if (paused) this._pauseTokens.add(token);
        else this._pauseTokens.delete(token);
        this._syncRunning();
    }

    _syncRunning() {
        const reduce = !!(this.reducedMotion && this.reducedMotion.matches);
        const collapsed = !!(this._cachedRailRect && (this._cachedRailRect.width < 4 || this._cachedRailRect.height < 4));
        if (document.hidden || reduce || !this.items.length || this.webglFailed || this._pauseTokens.size > 0 || collapsed) {
            this._stopLoop();
            if (reduce && this.items.length && !this.webglFailed && this._pauseTokens.size === 0 && !collapsed) this._renderFrame(0);
            return;
        }
        if (!this.rafId) {
            this.lastTs = performance.now();
            this.rafId = requestAnimationFrame(this._boundTick);
        }
    }

    _stopLoop() {
        if (this.rafId) {
            cancelAnimationFrame(this.rafId);
            this.rafId = 0;
        }
    }

    stop() {
        this._stopLoop();
        this._clearItems();
        if (this.canvas) this.canvas.style.display = 'none';
    }

    _tick(ts) {
        this.rafId = 0;
        const dt = Math.min(0.05, Math.max(0, (ts - this.lastTs) / 1000));
        this.lastTs = ts;
        // The rail sits beside every widget: a 60 fps WebGL redraw plus a
        // getBoundingClientRect per item per frame competes with video decode
        // and canvas work. Idle icons only need their slow spin, so redraw at
        // ~12 fps; a hovered item keeps the full frame rate for its fast spin.
        const hovered = this.items.some(it => it.hovered);
        this._idleAcc = (this._idleAcc || 0) + dt;
        if (hovered || this._idleAcc >= 1 / 12) {
            this._renderFrame(hovered ? dt : this._idleAcc);
            this._idleAcc = 0;
        }
        if (!document.hidden && this.items.length && !this.webglFailed && this._pauseTokens.size === 0) {
            this.rafId = requestAnimationFrame(this._boundTick);
        }
    }

    _measureRects() {
        const railRect = this.rail.getBoundingClientRect();
        this._cachedRailRect = railRect;
        const listEl = this._cachedListEl && this._cachedListEl.isConnected
            ? this._cachedListEl
            : this.rail.querySelector('.rail-list');
        this._cachedListEl = listEl;
        const clipRect = listEl ? listEl.getBoundingClientRect() : railRect;
        this._cachedClipRect = clipRect;
        for (const it of this.items) {
            if (!it.slot.isConnected) {
                it.box = null;
                continue;
            }
            const r = it.slot.getBoundingClientRect();
            if (r.width < 4 || r.height < 4 || r.bottom < clipRect.top || r.top > clipRect.bottom) {
                it.box = null;
                continue;
            }
            const clipTop = Math.max(r.top, clipRect.top);
            const clipBot = Math.min(r.bottom, clipRect.bottom);
            const scH = Math.max(0, Math.round(clipBot - clipTop));
            if (scH < 2) {
                it.box = null;
                continue;
            }
            it.box = {
                left: Math.round(r.left - railRect.left),
                bottom: Math.round(railRect.bottom - r.bottom),
                w: Math.round(r.width),
                h: Math.round(r.height),
                scBot: Math.round(railRect.bottom - clipBot),
                scH,
            };
        }
        this._rectsDirty = false;
    }

    _renderFrame(dt) {
        if (!this.renderer || !this.rail || !this.items.length || this.webglFailed) return;
        if (this._rectsDirty || !this._cachedRailRect) this._measureRects();
        const railRect = this._cachedRailRect;
        const rw = Math.floor(railRect.width);
        const rh = Math.floor(railRect.height);
        if (rw < 4 || rh < 4) return;

        const dpr = Math.min(window.devicePixelRatio || 1, 2);
        if (this.renderer.getPixelRatio() !== dpr) this.renderer.setPixelRatio(dpr);
        const sz = this.renderer.getSize(this._sizeVec);
        if (Math.round(sz.x) !== rw || Math.round(sz.y) !== rh) {
            this.renderer.setSize(rw, rh, false);
        }

        this.renderer.setScissorTest(false);
        this.renderer.clear();
        this.renderer.setScissorTest(true);

        for (const it of this.items) {
            const b = it.box;
            if (!b || !it.slot.isConnected) continue;

            if (dt > 0) {
                const spinSpeed = it.hovered ? 2.25 : 0.55;
                it.group.rotation.y += spinSpeed * dt;
                const targetX = it.hovered ? 0.62 : 0.42;
                it.group.rotation.x += (targetX - it.group.rotation.x) * Math.min(1, dt * 8);
            }

            this.renderer.setViewport(b.left, b.bottom, b.w, b.h);
            this.renderer.setScissor(b.left, b.scBot, b.w, b.scH);
            this.renderer.render(it.scene, this.camera);
        }
        this.renderer.setScissorTest(false);
    }
}

if (typeof window !== 'undefined' && typeof document !== 'undefined') {
    const manager = new Rail3DManager();
    window.HN = window.HN || {};
    window.HN.Rail3D = {
        sync: (rail) => manager.sync(rail),
        stop: () => manager.stop(),
        setPaused: (paused, token) => manager.setPaused(paused, token),
        resolveRepoShape,
        REPO_SHAPES,
    };
    window.dispatchEvent(new CustomEvent('hn:rail3d-ready'));
}
