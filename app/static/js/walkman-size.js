/* Corner-grip resize math for the Walkman music widget.
 * Stored as a continuous pixel width; the grid span still covers that width.
 */
(() => {
  const MIN_WIDTH = 240;

  function maxWidth(resizer, metrics) {
    const maxCols = Math.min(resizer.MAX_COLS, metrics.trackCount);
    return maxCols * metrics.colWidth + (maxCols - 1) * metrics.gap;
  }

  function colsForWidth(width, resizer, metrics) {
    const maxCols = Math.min(resizer.MAX_COLS, metrics.trackCount);
    const span = Math.ceil((width + metrics.gap) / (metrics.colWidth + metrics.gap));
    return Math.min(Math.max(span, 1), maxCols);
  }

  function applySaved(el, size) {
    if (!el.classList.contains('music-widget-root')) return false;
    const grid = el.closest('.dashboard-grid');
    const resizer = window.WidgetResizer;
    const metrics = grid && resizer ? resizer.metrics(grid) : null;
    if (Number.isFinite(size.width)) {
      const width = `${size.width}px`;
      if (el.style.width !== width) el.style.width = width;
      if (metrics) {
        const span = `span ${colsForWidth(size.width, resizer, metrics)}`;
        if (el.style.gridColumn !== span) el.style.gridColumn = span;
      }
      return true;
    }
    if (Number.isFinite(size.cols) && metrics) {
      const span = `span ${Math.min(Math.max(size.cols, 1),
        Math.min(resizer.MAX_COLS, metrics.trackCount))}`;
      if (el.style.gridColumn !== span) el.style.gridColumn = span;
      return true;
    }
    return false;
  }

  function applyDrag(widgetContext, payload, aspectRatio) {
    const el = widgetContext.$el;
    const resizer = window.WidgetResizer;
    if (!el || !el.id || !resizer) return;
    const grid = el.closest('.dashboard-grid');
    if (!grid) return;

    if (payload.phase === 'reset') {
      resizer.saveSize(el.id, null);
      el.style.removeProperty('grid-column');
      el.style.removeProperty('width');
      el.classList.remove('is-resizing-bezel');
      widgetContext._walkmanResizeDrag = null;
      window.dispatchEvent(new Event('resize'));
      return;
    }
    if (payload.phase === 'start') {
      const rect = el.getBoundingClientRect();
      widgetContext._walkmanResizeDrag = {
        startW: rect.width,
        metrics: resizer.metrics(grid),
        width: null,
        moved: false,
        axis: null,
      };
      el.classList.add('is-resizing-bezel');
      return;
    }

    const drag = widgetContext._walkmanResizeDrag;
    if (!drag) return;
    const rawDelta = Math.abs(payload.dx || 0) + Math.abs(payload.dy || 0);
    if (rawDelta > 3 || payload.moved === true) drag.moved = true;
    if (!drag.moved) {
      if (payload.phase === 'end') {
        el.classList.remove('is-resizing-bezel');
        widgetContext._walkmanResizeDrag = null;
      }
      return;
    }

    // Bottom-right corner: dragging right/down grows, left/up shrinks.
    // Lock the controlling axis on the first real move so an opposing diagonal
    // cannot flip the sign of the resize mid-drag.
    const dx = payload.dx || 0;
    const dy = payload.dy || 0;
    if (!drag.axis) drag.axis = Math.abs(dx) >= Math.abs(dy * aspectRatio) ? 'x' : 'y';
    const grow = drag.axis === 'y' ? dy * aspectRatio : dx;
    const limit = maxWidth(resizer, drag.metrics);
    const width = Math.round(Math.min(Math.max(drag.startW + grow, MIN_WIDTH), limit));
    el.style.width = `${width}px`;
    el.style.gridColumn = `span ${colsForWidth(width, resizer, drag.metrics)}`;
    drag.width = width;

    if (payload.phase === 'end') {
      resizer.saveSize(el.id, { width: drag.width });
      el.classList.remove('is-resizing-bezel');
      widgetContext._walkmanResizeDrag = null;
      window.dispatchEvent(new Event('resize'));
    }
  }

  function reconcileMusicSpans() {
    if (typeof document === 'undefined') return;
    const resizer = window.WidgetResizer;
    if (!resizer) return;
    const sizes = resizer.getSizes();
    document.querySelectorAll('.music-widget-root').forEach(el => {
      if (!el.id || el.classList.contains('is-resizing-bezel')) return;
      const size = sizes[el.id];
      if (size && (Number.isFinite(size.width) || Number.isFinite(size.cols))) applySaved(el, size);
    });
  }

  function startObserving() {
    window.addEventListener('resize', reconcileMusicSpans);
    if (typeof ResizeObserver === 'undefined') return;
    const observeGrid = grid => {
      if (grid.__walkmanSizeObserved) return;
      grid.__walkmanSizeObserved = true;
      new ResizeObserver(reconcileMusicSpans).observe(grid);
    };
    const observeGrids = () => document.querySelectorAll('.dashboard-grid').forEach(observeGrid);
    observeGrids();
    if (typeof MutationObserver !== 'undefined' && document.body) {
      new MutationObserver(observeGrids).observe(document.body, { childList: true, subtree: true });
    }
  }

  if (typeof document !== 'undefined') {
    if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', startObserving);
    else startObserving();
  }

  window.WalkmanSize = { applySaved, applyDrag, reconcileSpans: reconcileMusicSpans };
})();
