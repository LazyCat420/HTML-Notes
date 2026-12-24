/* Widget saved-size resizer.
 *
 * Drag the bottom-right corner of any widget. Width snaps to grid columns
 * (the grid is the layout, so a free width would just leave a ragged hole);
 * height is free. Sizes are keyed by widget id and survive reload.
 *
 * reconcileCanvas() replaces a widget's DOM node whenever its content changes,
 * which throws away any inline style we set — so the size lives in localStorage
 * and is re-applied to each node as it appears, rather than being held on the
 * element. A MutationObserver is what re-applies it, because widgets also arrive
 * via history restore and first paint, not only through reconcileCanvas.
 */
(() => {
    if (window.WidgetResizer) return;

    window.WidgetResizer = {
        MIN_COLS: 1,
        MAX_COLS: 4,
        MIN_HEIGHT: 180,
        MAX_HEIGHT: 1400,
        MAX_SAVED_SIZES: 100,
        _rawSizesCache: null,
        _parsedSizesCache: null,

        getSizes() {
            try {
                const raw = localStorage.getItem('widget_sizes') || '{}';
                if (raw === this._rawSizesCache && this._parsedSizesCache) {
                    return this._parsedSizesCache;
                }
                const parsed = JSON.parse(raw);
                this._rawSizesCache = raw;
                this._parsedSizesCache = parsed && typeof parsed === 'object' ? parsed : {};
                return this._parsedSizesCache;
            } catch {
                return {};
            }
        },
        saveSize(id, size) {
            if (!id) return;
            const sizes = { ...this.getSizes() };
            if (size) {
                delete sizes[id];
                sizes[id] = size;
                const keys = Object.keys(sizes);
                while (keys.length > this.MAX_SAVED_SIZES) {
                    delete sizes[keys.shift()];
                }
            } else {
                delete sizes[id];
            }
            const serialized = JSON.stringify(sizes);
            localStorage.setItem('widget_sizes', serialized);
            this._rawSizesCache = serialized;
            this._parsedSizesCache = sizes;
        },

        /** Grid geometry, so a pixel drag can be converted into a column count. */
        metrics(grid) {
            const style = getComputedStyle(grid);
            const tracks = style.gridTemplateColumns.split(' ').filter(t => parseFloat(t) > 0);
            const colWidth = parseFloat(tracks[0]) || 340;
            const gap = parseFloat(style.columnGap) || 0;
            return { colWidth, gap, trackCount: Math.max(tracks.length, 1) };
        },

        /** Live explicit column capacity, measured from the grid box and CSS min track. */
        gridColumnCount(grid) {
            if (!grid) return this.MAX_COLS;
            const style = getComputedStyle(grid);
            const gap = parseFloat(style.columnGap) || 0;
            const innerWidth = grid.clientWidth
                - (parseFloat(style.paddingLeft) || 0)
                - (parseFloat(style.paddingRight) || 0);
            const minTrack = grid.classList.contains('density-compact') ? 260 : 300;
            const tracks = Math.max(1, Math.floor((innerWidth + gap) / (minTrack + gap)));
            return Math.min(this.MAX_COLS, tracks);
        },

        apply(el, maxCols) {
            // A drag owns the inline size until it ends. A canvas mutation can fire
            // scan() mid-drag, and re-applying the stored size there would fight
            // the pointer (grid-column snapping back and forth).
            if (el.classList.contains('is-resizing') ||
                el.classList.contains('is-resizing-bezel')) return;
            const size = this.getSizes()[el.id];
            if (!size) return;
            // Inline styles beat the Tailwind col-span-*/h-[380px] classes baked into
            // the widget HTML by the server factory.
            const walkmanApplied = window.WalkmanSize?.applySaved(el, size);
            if (!walkmanApplied && size.cols) {
                const grid = el.closest('.dashboard-grid');
                const capacity = maxCols ?? (grid ? this.gridColumnCount(grid) : this.MAX_COLS);
                const cols = Math.min(
                    Math.max(Number(size.cols) || this.MIN_COLS, this.MIN_COLS),
                    this.MAX_COLS,
                    capacity
                );
                el.style.gridColumn = `span ${cols}`;
            }
            // The walkman deck is a 0.300 x 0.150 m object: its height is derived
            // from its width by the widget itself (walkmanBaseH = width / 2).
            // A stored height from the old corner grip would crop the deck on
            // both sides, so a music widget never takes one. Same for the 16:9 TV
            // window: tvBaseH = width / (16/9), derived.
            if (size.height && !el.classList.contains('music-widget-root')
                              && !el.classList.contains('youtube-player')) {
                el.style.height = `${size.height}px`;
            }
        },

        decorate(el) {
            if (!el.id || el.querySelector(':scope > .widget-resize-handle')) return;
            // The music widget has no frame box: it is resized by the deck's own
            // bottom-right corner grip inside the iframe (the card posts that drag
            // back), so it must not get the widget-frame corner grip. Same for the
            // TV window — its own card grip is the resize surface (tvResize).
            if (el.classList.contains('music-widget-root')
                || el.classList.contains('youtube-player')) return;
            const handle = document.createElement('div');
            handle.className = 'widget-resize-handle';
            handle.title = 'Drag to resize · double-click to reset';
            handle.addEventListener('pointerdown', e => this.startDrag(e, el, handle));
            handle.addEventListener('dblclick', e => {
                e.preventDefault();
                this.saveSize(el.id, null);
                el.style.removeProperty('grid-column');
                el.style.removeProperty('height');
                window.dispatchEvent(new Event('resize'));
            });
            el.appendChild(handle);
        },

        startDrag(e, el, handle) {
            e.preventDefault();
            e.stopPropagation();
            const grid = el.closest('.dashboard-grid');
            if (!grid) return;

            const { colWidth, gap, trackCount } = this.metrics(grid);
            const rect = el.getBoundingClientRect();
            const startX = e.clientX;
            const startY = e.clientY;
            const startW = rect.width;
            const startH = rect.height;
            const maxCols = Math.min(this.MAX_COLS, trackCount);

            el.classList.add('is-resizing');
            handle.setPointerCapture(e.pointerId);

            let cols = null;
            let height = null;

            const onResizePointerMove = ev => {
                const width = startW + (ev.clientX - startX);
                // Round to the nearest whole number of column tracks (+ their gaps).
                cols = Math.round((width + gap) / (colWidth + gap));
                cols = Math.min(Math.max(cols, this.MIN_COLS), maxCols);

                height = startH + (ev.clientY - startY);
                height = Math.min(Math.max(Math.round(height), this.MIN_HEIGHT), this.MAX_HEIGHT);

                el.style.gridColumn = `span ${cols}`;
                el.style.height = `${height}px`;
            };

            const onResizePointerUp = () => {
                handle.removeEventListener('pointermove', onResizePointerMove);
                handle.removeEventListener('pointerup', onResizePointerUp);
                handle.removeEventListener('pointercancel', onResizePointerUp);
                el.classList.remove('is-resizing');
                if (cols !== null && height !== null) this.saveSize(el.id, { cols, height });
                // Chart.js sizes to its container on window resize; without this a
                // resized chart keeps its old canvas dimensions until the next paint.
                window.dispatchEvent(new Event('resize'));
            };

            handle.addEventListener('pointermove', onResizePointerMove);
            handle.addEventListener('pointerup', onResizePointerUp);
            handle.addEventListener('pointercancel', onResizePointerUp);
        },

        scan(root) {
            const scope = root || document;
            const widgets = Array.from(scope.querySelectorAll('.widget-container'));
            // Measure every grid's capacity before writing any span so a scan
            // never interleaves grid reads with per-card style writes.
            const capacities = new Map();
            for (const el of widgets) {
                const grid = el.closest('.dashboard-grid');
                if (grid && !capacities.has(grid)) {
                    capacities.set(grid, this.gridColumnCount(grid));
                }
            }
            for (const el of widgets) {
                this.apply(el, capacities.get(el.closest('.dashboard-grid')));
                this.decorate(el);
                window.WidgetLayout.decorate(el);
            }
        },

        /** Re-apply sizes to widgets as they are (re)painted, however they arrive. */
        observe(canvas) {
            if (!canvas || this._observing) return;
            this._observing = true;
            this.scan(canvas);
            let gridObs = null;
            let currentGrid = null;
            const bindResizeGridObserver = () => {
                const grid = canvas.querySelector('#dashboard-grid');
                if (!grid || grid === currentGrid) return;
                if (gridObs) gridObs.disconnect();
                currentGrid = grid;
                gridObs = new MutationObserver(() => this.scan(grid));
                gridObs.observe(grid, { childList: true });
            };
            bindResizeGridObserver();
            new MutationObserver(() => {
                bindResizeGridObserver();
                this.scan(canvas);
            }).observe(canvas, { childList: true });

            // Keep viewport resizes from leaving saved spans wider than the live grid.
            let raf = null;
            window.addEventListener('resize', () => {
                if (raf !== null) cancelAnimationFrame(raf);
                raf = requestAnimationFrame(() => {
                    raf = null;
                    const liveCanvas = document.getElementById('live-canvas');
                    this.scan(liveCanvas || canvas);
                    if (window.__masonryLayout) window.__masonryLayout();
                });
            });
        }
    };
})();
