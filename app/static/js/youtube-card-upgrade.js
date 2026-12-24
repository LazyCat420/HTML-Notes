// Self-heal legacy YouTube widgets into the 2D Paper Negative TV card.
(function () {
    const CARD_URL = '/static/crt/player.html?v=3';

    function bumpCardUrl(url) {
        return url.replace(/(\/static\/crt\/player\.html)(?:\?v=\d+)?/, '$1?v=3');
    }

    function splitArgs(src) {
        const args = [];
        let start = 0;
        let depth = 0;
        let quote = null;
        let escaped = false;
        for (let i = 0; i < src.length; i++) {
            const ch = src[i];
            if (quote) {
                if (escaped) escaped = false;
                else if (ch === '\\') escaped = true;
                else if (ch === quote) quote = null;
                continue;
            }
            if (ch === '"' || ch === "'") { quote = ch; continue; }
            if (ch === '[' || ch === '{' || ch === '(') depth++;
            else if (ch === ']' || ch === '}' || ch === ')') depth--;
            else if (ch === ',' && depth === 0) {
                args.push(src.slice(start, i).trim());
                start = i + 1;
            }
        }
        if (src.slice(start).trim()) args.push(src.slice(start).trim());
        return args;
    }

    function parseLiteral(raw, fallback) {
        if (!raw) return fallback;
        try { return JSON.parse(raw); } catch (e) {}
        if (raw[0] === '[' && raw.at(-1) === ']') {
            const inner = raw.slice(1, -1).trim();
            if (!inner) return [];
            return splitArgs(inner).map(part => parseLiteral(part, null)).filter(v => v !== null);
        }
        if ((raw[0] === '"' && raw.at(-1) === '"') || (raw[0] === "'" && raw.at(-1) === "'")) {
            return raw.slice(1, -1).replace(/\\'/g, "'").replace(/\\"/g, '"');
        }
        return fallback;
    }

    function readWidgetArgs(widget) {
        const result = { videoId: '', title: 'YouTube Player', candidates: [], searchQuery: '' };
        const xdata = widget.getAttribute('x-data') || '';
        const callMatch = xdata.match(/youtubePlayerWidget\s*\(([\s\S]*)\)\s*$/);
        if (callMatch) {
            const args = splitArgs(callMatch[1]);
            result.videoId = parseLiteral(args[0], '') || '';
            result.title = parseLiteral(args[1], result.title) || result.title;
            const parsedCandidates = parseLiteral(args[2], []);
            result.candidates = Array.isArray(parsedCandidates)
                ? parsedCandidates.filter(id => typeof id === 'string' && id)
                : [];
            result.searchQuery = parseLiteral(args[3], '') || '';
        }
        if (!result.videoId) {
            const iframe = widget.querySelector('iframe');
            const match = iframe && iframe.src ? iframe.src.match(/\/embed\/([a-zA-Z0-9_-]{11})/) : null;
            if (match) result.videoId = match[1];
        }
        const titleHeader = widget.querySelector('h3');
        if (titleHeader && titleHeader.textContent && (!result.title || result.title === 'YouTube Player')) {
            result.title = titleHeader.textContent.trim();
        }
        return result;
    }

    function upgradeCardInPlace(widget, iframe) {
        for (const attr of [':src', 'src']) {
            if (!iframe.hasAttribute(attr)) continue;
            iframe.setAttribute(attr, bumpCardUrl(iframe.getAttribute(attr)));
        }
        iframe.setAttribute('title', 'YouTube video widget');
        for (const child of Array.from(widget.children)) {
            if (child !== iframe) child.remove();
        }
        if (!Array.from(widget.children).some(child => child.className && child.className.includes('tv-drag-bar'))) {
            const header = document.createElement('div');
            header.className = 'widget-header tv-drag-bar';
            header.title = 'Drag to move';
            header.innerHTML = '<span class="tv-drag-label">TV</span><span class="material-symbols-outlined tv-drag-icon">drag_indicator</span>';
            widget.insertBefore(header, iframe);
        }
    }

    function buildCard(widget, args) {
        const newWidget = document.createElement('div');
        newWidget.id = widget.id;
        newWidget.className = 'widget-container youtube-player col-span-2 relative overflow-hidden text-white flex flex-col group';
        for (const attr of ['data-sig', 'data-widget-type', 'data-widget-title']) {
            if (widget.hasAttribute(attr)) newWidget.setAttribute(attr, widget.getAttribute(attr));
        }
        const data = [args.videoId, args.title, args.candidates, args.searchQuery].map(v => JSON.stringify(v)).join(', ');
        newWidget.setAttribute('x-data', `youtubePlayerWidget(${data})`);
        newWidget.setAttribute(':style', "{ height: tvHeight + 'px' }");
        newWidget.innerHTML = `
            <div class="widget-header tv-drag-bar" title="Drag to move"><span class="tv-drag-label">TV</span><span class="material-symbols-outlined tv-drag-icon">drag_indicator</span></div>
            <iframe x-ref="crt" :src="'${CARD_URL}'" class="w-full flex-1 min-h-0 border-none block" allow="autoplay; encrypted-media; picture-in-picture" allowfullscreen title="YouTube video widget"></iframe>
        `;
        widget.parentNode.replaceChild(newWidget, widget);
        return newWidget;
    }

    function upgradeYoutubeWidget(widget) {
        const xdata = widget.getAttribute('x-data') || '';
        const hasXData = xdata.includes('youtubePlayerWidget');
        const isOldFormat = hasXData && xdata.includes("youtubePlayerWidget('");
        const iframe = widget.querySelector('iframe[x-ref="crt"]');
        const binding = iframe ? (iframe.getAttribute(':src') || iframe.getAttribute('src') || '') : '';
        const hasCurrentCard = !!iframe && /\/static\/crt\/player\.html\?v=3(?:['"&]|$)/.test(binding);
        const needsRebuild = !hasXData || isOldFormat || !iframe || widget.children.length === 0;
        if (!needsRebuild) {
            if (!hasCurrentCard) upgradeCardInPlace(widget, iframe);
            return widget;
        }
        return buildCard(widget, readWidgetArgs(widget));
    }

    window.YouTubeCardUpgrade = { upgradeYoutubeWidget, readWidgetArgs };
})();
