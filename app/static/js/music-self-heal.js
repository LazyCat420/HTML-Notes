// ─── MUSIC SELF-HEAL HELPERS ──────────────────────────────────────
// The server is the source of truth for a widget's config: it stamps
// data-hn-config (strict JSON) next to x-data. The self-heal used to
// decide "broken" by sniffing for a play-button icon the walkman card no longer
// has, so it rebuilt EVERY music widget with a hardcoded genre ('jazz') and
// threw the real ask away (2026-11-03, "buckethead instrumentals" → jazz).
// Rules now: rebuild only when the Alpine wiring is actually missing or in the
// pre-options positional format, and never invent a genre.
function musicWidgetNeedsRebuild(el) {
    const xdata = (el && el.getAttribute && el.getAttribute('x-data')) || '';
    if (!xdata.includes('musicPlayerWidget')) return true;
    if (!xdata.includes('musicPlayerWidget({')) return true;       // positional = stale
    if (!el.children || el.children.length === 0) return true;
    if (!el.querySelector(':scope > .widget-header.music-drag-bar')) return true; // pre-Paper-Negative template
    return !el.querySelector('iframe');                             // walkman card gone
}

function recoverMusicWidgetConfig(el) {
    const getAttr = (attrName) => (el && el.getAttribute && el.getAttribute(attrName)) || '';
    const raw = getAttr('data-hn-config');
    if (raw) {
        try {
            const cfg = JSON.parse(raw);
            if (cfg && typeof cfg === 'object') return cfg;
        } catch (e) { /* fall through to the x-data forms */ }
    }
    const xdata = getAttr('x-data');
    const callAt = xdata.indexOf('musicPlayerWidget(');
    if (callAt >= 0) {
        const open = xdata.indexOf('{', callAt);
        const close = xdata.lastIndexOf('}');
        if (open >= 0 && close > open) {
            try {
                const cfg = JSON.parse(xdata.slice(open, close + 1));
                if (cfg && typeof cfg === 'object') return cfg;
            } catch (e) { /* fall through to legacy literal forms */ }
        }
    }
    let configMatch = xdata.match(/musicPlayerWidget\(\s*\{[^}]*?\bgenre\s*:\s*("(?:[^"\\]|\\.)*")/);
    if (configMatch) {
        try {
            const kind = xdata.match(/\bkind\s*:\s*("(?:[^"\\]|\\.)*")/);
            return { genre: JSON.parse(configMatch[1]), kind: kind ? JSON.parse(kind[1]) : '', autoplay: true };
        } catch (e) { /* malformed literal */ }
    }
    configMatch = xdata.match(/musicPlayerWidget\(\s*(['"])((?:(?!\1).)*)\1/);
    if (configMatch) return { genre: configMatch[2], kind: '', autoplay: true };
    // Pre-walkman markup kept the genre in a label span.
    const span = el && el.querySelector ? el.querySelector('.text-purple-200') : null;
    const label = span && span.textContent ? span.textContent.trim() : '';
    if (label && label !== 'Radio') return { genre: label.toLowerCase(), kind: '', autoplay: true };
    // Nothing recoverable: empty genre = the music service's own default mix.
    return { genre: '', kind: '', autoplay: true };
}
// ─── END MUSIC SELF-HEAL HELPERS ──────────────────────────────────

function ensureMusicWidgetClasses(el) {
    if (!el.className.includes('music-widget-root')) el.className += ' music-widget-root';
    for (const cls of ['flex', 'flex-col', 'overflow-hidden']) {
        if (!el.className.split(/\s+/).includes(cls)) el.className += ` ${cls}`;
    }
}

const MusicSelfHeal = {
    needsRebuild: musicWidgetNeedsRebuild,
    recoverConfig: recoverMusicWidgetConfig,
    ensureClasses: ensureMusicWidgetClasses,
};
