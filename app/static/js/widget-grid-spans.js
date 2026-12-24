(function () {
    const resizer = window.WidgetResizer;
    if (!resizer || resizer._gridSpanPatch) return;
    resizer._gridSpanPatch = true;

    resizer.gridColumnCount = function (grid) {
        const style = getComputedStyle(grid);
        const gap = parseFloat(style.columnGap) || 0;
        const innerWidth = grid.clientWidth
            - (parseFloat(style.paddingLeft) || 0)
            - (parseFloat(style.paddingRight) || 0);
        const minTrack = grid.classList.contains('density-compact') ? 260 : 300;
        return Math.max(1, Math.floor((innerWidth + gap) / (minTrack + gap)));
    };

    const originalApply = resizer.apply;
    resizer.apply = function (el) {
        originalApply.call(resizer, el);
        if (el.classList.contains('is-resizing') ||
            el.classList.contains('is-resizing-bezel')) return;
        if (el.classList.contains('music-widget-root')) return;
        const size = resizer.getSizes()[el.id];
        if (!size || !size.cols) return;
        const grid = el.closest('.dashboard-grid');
        const cols = Math.max(1, Math.min(
            size.cols,
            resizer.MAX_COLS,
            grid ? resizer.gridColumnCount(grid) : resizer.MAX_COLS
        ));
        el.style.gridColumn = `span ${cols}`;
    };

    // Keep viewport resizes from leaving saved spans wider than the live grid.
    let raf = null;
    window.addEventListener('resize', () => {
        if (raf !== null) cancelAnimationFrame(raf);
        raf = requestAnimationFrame(() => {
            raf = null;
            const canvas = document.getElementById('live-canvas');
            if (canvas) resizer.scan(canvas);
            if (window.__masonryLayout) window.__masonryLayout();
        });
    });

    document.addEventListener('DOMContentLoaded', () => {
        const density = window.CanvasDensity;
        if (!density || typeof density.update !== 'function' || density._gridSpanPatch) {
            return;
        }
        density._gridSpanPatch = true;
        const originalUpdate = density.update;
        density.update = function (grid) {
            const result = originalUpdate.call(this, grid);
            resizer.scan(grid || document.querySelector('#dashboard-grid'));
            return result;
        };
        // The first density update ran before the wrapper existed; re-clamp now.
        const canvas = document.getElementById('live-canvas');
        if (canvas) resizer.scan(canvas);
    });
})();
