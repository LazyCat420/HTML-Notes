// Global Alpine.js widget registry for the Smart Dashboard Lego System

document.addEventListener('alpine:init', () => {
    
    // 1. Checklist Widget
    // Rich ticker widget. The snapshot is baked in server-side so it paints
    // immediately; switching range refetches /api/stock directly rather than
    // running another agentic turn (which would cost ~a minute per tab click).
    Alpine.data('stockCardWidget', (initial) => ({
        snapshot: initial || {},
        ranges: ['1d', '5d', '1mo', '3mo', '6mo', '1y', '5y', '10y', 'max'],
        loading: false,
        chart: null,

        init() {
            this.$nextTick(() => this.drawChart());
            // Redraw the price sparkline when the palette changes — its axis
            // colors are theme-derived and Chart.js can't read CSS vars live.
            this._onTheme = () => this.$nextTick(() => this.drawChart());
            window.addEventListener('hn:theme', this._onTheme);
        },

        destroy() {
            if (this._onTheme) window.removeEventListener('hn:theme', this._onTheme);
            if (this.chart) { this.chart.destroy(); this.chart = null; }
        },

        async setRange(range) {
            if (this.loading || range === this.snapshot.range) return;
            this.loading = true;
            try {
                const res = await fetch(
                    `/api/stock/${encodeURIComponent(this.snapshot.symbol)}?range=${encodeURIComponent(range)}`);
                const data = await res.json();
                if (!data.is_error) {
                    this.snapshot = data;
                    this.$nextTick(() => this.drawChart());
                }
            } catch (e) {
                console.warn('[StockCard] range fetch failed', e);
            } finally {
                this.loading = false;
            }
        },

        drawChart() {
            const canvas = this.$refs.canvas;
            if (!canvas || !window.Chart) return;
            if (this.chart) this.chart.destroy();

            const values = this.snapshot.values || [];
            const up = (this.snapshot.change_pct || 0) >= 0;
            const line = up ? '#34d399' : '#fb7185';
            // Axis colors from the active palette (readable on light themes too).
            const tc = (window.HN && window.HN.chartColors)
                ? window.HN.chartColors()
                : { tick: 'rgba(255,255,255,0.35)', grid: 'rgba(255,255,255,0.06)' };

            const gradient = canvas.getContext('2d').createLinearGradient(0, 0, 0, 170);
            gradient.addColorStop(0, up ? 'rgba(52,211,153,0.28)' : 'rgba(251,113,133,0.28)');
            gradient.addColorStop(1, 'rgba(0,0,0,0)');

            this.chart = new Chart(canvas, {
                type: 'line',
                data: {
                    labels: this.snapshot.labels || [],
                    datasets: [{
                        data: values,
                        borderColor: line,
                        backgroundColor: gradient,
                        borderWidth: 2,
                        fill: true,
                        tension: 0.25,
                        pointRadius: 0,
                        pointHoverRadius: 4,
                    }],
                },
                options: {
                    responsive: true,
                    maintainAspectRatio: false,
                    interaction: { intersect: false, mode: 'index' },
                    plugins: {
                        legend: { display: false },
                        tooltip: {
                            callbacks: {
                                label: (ctx) => this.fmtPrice(ctx.parsed.y),
                            },
                        },
                    },
                    scales: {
                        x: {
                            grid: { display: false },
                            ticks: {
                                color: tc.tick,
                                font: { size: 9 },
                                maxTicksLimit: 8,
                                maxRotation: 0,
                            },
                        },
                        y: {
                            position: 'right',
                            grid: { color: tc.grid },
                            ticks: {
                                color: tc.tick,
                                font: { size: 9 },
                                maxTicksLimit: 5,
                            },
                        },
                    },
                },
            });
        },

        fmtPrice(v) {
            if (v === null || v === undefined) return '—';
            const currency = this.snapshot.currency || 'USD';
            try {
                return new Intl.NumberFormat('en-US', {
                    style: 'currency', currency, maximumFractionDigits: 2,
                }).format(v);
            } catch {
                return `${v}`;
            }
        },

        technicalRows() {
            const t = this.snapshot.technicals || {};
            const rsi = t.rsi_14;
            // RSI only means something at the extremes — colour it there, stay
            // neutral in the middle so the eye isn't drawn to a non-signal.
            const rsiTone = rsi == null ? '' :
                rsi >= 70 ? 'text-rose-400' : rsi <= 30 ? 'text-emerald-400' : '';
            const vs50 = t.vs_sma_50;
            return [
                { label: 'RSI (14)', value: rsi, tone: rsiTone },
                { label: 'SMA 20', value: this.fmtNum(t.sma_20), tone: '' },
                { label: 'SMA 50', value: this.fmtNum(t.sma_50), tone: '' },
                { label: 'SMA 200', value: this.fmtNum(t.sma_200), tone: '' },
                {
                    label: 'vs SMA50', value: vs50 == null ? null : `${vs50 > 0 ? '+' : ''}${vs50}%`,
                    tone: vs50 == null ? '' : (vs50 >= 0 ? 'text-emerald-400' : 'text-rose-400'),
                },
                { label: 'Volatility', value: t.volatility == null ? null : `${t.volatility}%`, tone: '' },
                { label: '52w High', value: this.fmtNum(t.week52_high), tone: '' },
                { label: '52w Low', value: this.fmtNum(t.week52_low), tone: '' },
                { label: '52w Range', value: t.week52_position == null ? null : `${t.week52_position}%`, tone: '' },
                { label: 'Volume', value: this.fmtCompact(t.volume), tone: '' },
            ];
        },

        fundamentalRows() {
            const f = this.snapshot.fundamentals || {};
            const rec = f.recommendation;
            const recTone = !rec ? '' :
                /buy/.test(rec) ? 'text-emerald-400' : /sell/.test(rec) ? 'text-rose-400' : '';
            // _yahoo_fundamentals() serves these PRE-FORMATTED as strings — market_cap
            // is already "4.62T", profit_margin already "27.15%". Do not run a number
            // formatter over them: Intl.NumberFormat("4.62T") is NaN. (technicalRows()
            // above is the opposite case — those arrive as raw floats and must be
            // formatted here.)
            const growth = parseFloat(f.revenue_growth);
            return [
                { label: 'Mkt Cap', value: f.market_cap, tone: '' },
                { label: 'P/E', value: f.pe_ratio, tone: '' },
                { label: 'Fwd P/E', value: f.forward_pe, tone: '' },
                { label: 'EPS', value: f.eps, tone: '' },
                { label: 'Beta', value: f.beta, tone: '' },
                { label: 'Div Yield', value: f.dividend_yield, tone: '' },
                { label: 'Revenue', value: f.revenue, tone: '' },
                {
                    label: 'Rev Growth', value: f.revenue_growth,
                    tone: Number.isNaN(growth) ? '' : (growth >= 0 ? 'text-emerald-400' : 'text-rose-400'),
                },
                { label: 'Margin', value: f.profit_margin, tone: '' },
                { label: 'Target', value: f.analyst_target, tone: '' },
                { label: 'Rating', value: rec ? rec.replace(/_/g, ' ') : null, tone: recTone },
                { label: 'Sector', value: f.sector, tone: '' },
            ];
        },

        hasFundamentals() {
            return Object.values(this.snapshot.fundamentals || {}).some(v => v);
        },

        fmtNum(v) {
            return v == null ? null : Number(v).toFixed(2);
        },

        fmtCompact(v) {
            if (v == null) return null;
            return new Intl.NumberFormat('en-US', { notation: 'compact', maximumFractionDigits: 1 }).format(v);
        },
    }));

    // Crypto token card. Same shape as the stock card: snapshot baked in server-
    // side, range tabs re-fetch /api/crypto/<coin_id> directly (no agent turn).
    Alpine.data('cryptoCardWidget', (initial) => ({
        snapshot: initial || {},
        ranges: ['1d', '7d', '30d', '90d', '1y', 'max'],
        loading: false,
        chart: null,

        init() {
            this.$nextTick(() => this.drawChart());
            this._onTheme = () => this.$nextTick(() => this.drawChart());
            window.addEventListener('hn:theme', this._onTheme);
        },

        destroy() {
            if (this._onTheme) window.removeEventListener('hn:theme', this._onTheme);
            if (this.chart) { this.chart.destroy(); this.chart = null; }
        },

        async setRange(range) {
            if (this.loading || range === this.snapshot.range || !this.snapshot.coin_id) return;
            this.loading = true;
            try {
                const res = await fetch(
                    `/api/crypto/${encodeURIComponent(this.snapshot.coin_id)}?range=${encodeURIComponent(range)}`);
                const data = await res.json();
                if (!data.is_error) {
                    this.snapshot = data;
                    this.$nextTick(() => this.drawChart());
                }
            } catch (e) {
                console.warn('[CryptoCard] range fetch failed', e);
            } finally {
                this.loading = false;
            }
        },

        drawChart() {
            const canvas = this.$refs.canvas;
            if (!canvas || !window.Chart) return;
            if (this.chart) this.chart.destroy();
            const values = this.snapshot.values || [];
            const up = (this.snapshot.change_pct ?? 0) >= 0;
            const line = up ? '#34d399' : '#fb7185';
            const tc = (window.HN && window.HN.chartColors)
                ? window.HN.chartColors()
                : { tick: 'rgba(255,255,255,0.35)', grid: 'rgba(255,255,255,0.06)' };
            const gradient = canvas.getContext('2d').createLinearGradient(0, 0, 0, 150);
            gradient.addColorStop(0, up ? 'rgba(52,211,153,0.28)' : 'rgba(251,113,133,0.28)');
            gradient.addColorStop(1, 'rgba(0,0,0,0)');
            this.chart = new Chart(canvas, {
                type: 'line',
                data: {
                    labels: this.snapshot.labels || [],
                    datasets: [{
                        data: values, borderColor: line, backgroundColor: gradient,
                        borderWidth: 2, fill: true, tension: 0.25,
                        pointRadius: 0, pointHoverRadius: 4,
                    }],
                },
                options: {
                    responsive: true, maintainAspectRatio: false,
                    interaction: { intersect: false, mode: 'index' },
                    plugins: {
                        legend: { display: false },
                        tooltip: { callbacks: { label: (ctx) => this.fmtPrice(ctx.parsed.y) } },
                    },
                    scales: {
                        x: { grid: { display: false }, ticks: { color: tc.tick, font: { size: 9 }, maxTicksLimit: 8, maxRotation: 0 } },
                        y: { position: 'right', grid: { color: tc.grid }, ticks: { color: tc.tick, font: { size: 9 }, maxTicksLimit: 5 } },
                    },
                },
            });
        },

        // Prices span 9 orders of magnitude ($60k BTC vs $0.000002 PEPE), so pick
        // precision by size rather than a fixed 2 dp.
        fmtPrice(v) {
            if (v === null || v === undefined) return '—';
            const a = Math.abs(v);
            let dp = 2;
            if (a > 0 && a < 1) dp = Math.min(10, Math.max(2, Math.ceil(-Math.log10(a)) + 3));
            try {
                return new Intl.NumberFormat('en-US', {
                    style: 'currency', currency: 'USD', maximumFractionDigits: dp,
                }).format(v);
            } catch { return `$${v}`; }
        },

        statRows() {
            const s = this.snapshot;
            const rows = [{ label: 'Market Cap', value: s.market_cap || '—' },
                          { label: 'Volume 24h', value: s.volume || '—' }];
            // DexScreener-sourced microcaps carry liquidity but no ATH/high/low;
            // canonical CoinGecko coins carry the reverse. Show whichever exist.
            if (s.liquidity && s.liquidity !== '—') {
                rows.push({ label: 'Liquidity', value: s.liquidity });
                if (s.dex) rows.push({ label: 'DEX', value: s.dex });
            } else {
                rows.push({ label: '24h High', value: s.high_24h || '—' });
                rows.push({ label: '24h Low', value: s.low_24h || '—' });
                rows.push({ label: 'ATH', value: s.ath || '—' });
                if (s.ath_change_pct !== null && s.ath_change_pct !== undefined) {
                    rows.push({ label: 'From ATH', value: `${s.ath_change_pct}%` });
                }
            }
            return rows;
        },
    }));

    // Resolve the persistence key from the WIDGET ROOT, not $el. Inside an
    // x-for template (checklist rows) — and in any nested-element handler —
    // Alpine evaluates $el as the element the expression ran on (a checkbox,
    // a textarea), which has no id, so saves landed under the 'x' fallback
    // key while init() read the root-id key: edits saved, restore missed.
    function widgetStorageId(el) {
        if (!el) return 'x';
        const root = el.closest ? el.closest('.widget-container') : null;
        return (root && root.id) || el.id || 'x';
    }

    Alpine.data('checklistWidget', (title, initialItems = []) => {
        // Snapshot the server baseline BEFORE anything can mutate it. `items`
        // must NOT alias initialItems: Alpine's reactive proxy wraps the same
        // underlying array, so a done-toggle would also mutate the "baseline"
        // we compare against on restore — the saved state then always looked
        // stale and the server won, wiping the user's edits (caught live in a
        // browser check, not by unit tests).
        const baseline = JSON.stringify(Array.isArray(initialItems) ? initialItems : []);
        return {
        title: title || 'Checklist',
        items: JSON.parse(baseline),
        newItem: '',

        // User edits (added tasks, done toggles) live only in Alpine memory and
        // canvas serialization deliberately strips the expanded <li>s, so a
        // reload restored the ORIGINAL list — every checked box and added task
        // silently vanished. Same localStorage pattern as notesWidget: persist
        // keyed by widget id with the server baseline; if the SERVER items
        // changed (the agent rewrote the list), the server wins.
        init() {
            const s = this.load();
            if (s && Array.isArray(s.items) && s.base === baseline) {
                this.items = s.items;
            } else {
                this.persist();
            }
        },

        addTask() {
            const taskText = this.newItem.trim();
            if (taskText) {
                this.items.push({ text: taskText, done: false });
                this.newItem = '';
                this.persist();
            }
        },

        removeTask(index) {
            this.items.splice(index, 1);
            this.persist();
        },

        toggleTask(index) {
            if (this.items[index]) {
                this.items[index].done = !this.items[index].done;
                this.persist();
            }
        },

        _key() { return 'hn_checklist_' + widgetStorageId(this.$el); },
        persist() {
            try {
                localStorage.setItem(this._key(), JSON.stringify({
                    items: JSON.parse(JSON.stringify(this.items)),
                    base: baseline,
                }));
            } catch (e) {}
        },
        load() { try { return JSON.parse(localStorage.getItem(this._key()) || 'null'); } catch (e) { return null; } }
        };
    });

    // 2. Clock Widget — three modes: 'clock' (default), 'stopwatch', 'countdown'
    Alpine.data('clockWidget', (initialTimezone = 'local', mode = 'clock', durationSeconds = 0) => ({
        time: '--:--:--',
        date: '---',
        interval: null,
        selectedTimezone: initialTimezone || 'local',
        mode: ['clock', 'stopwatch', 'countdown'].includes(mode) ? mode : 'clock',
        running: false,
        elapsedMs: 0,               // stopwatch
        baseDurationMs: Math.max(0, Number(durationSeconds) || 0) * 1000,
        remainingMs: Math.max(0, Number(durationSeconds) || 0) * 1000,
        finished: false,            // countdown hit zero
        _lastTick: null,

        init() {
            if (this.selectedTimezone && this.selectedTimezone !== 'local' && this.selectedTimezone !== 'None' && this.selectedTimezone !== 'null') {
                try {
                    Intl.DateTimeFormat(undefined, { timeZone: this.selectedTimezone });
                } catch(e) {
                    this.selectedTimezone = 'local';
                }
            } else {
                this.selectedTimezone = 'local';
            }

            if (this.mode === 'countdown' && this.baseDurationMs > 0) {
                this.running = true;   // a requested timer starts immediately
            }
            this._lastTick = Date.now();
            this.updateTime();
            this.interval = setInterval(() => this.updateTime(), 250);

            this.$watch('selectedTimezone', () => {
                this.updateTime();
            });
        },

        destroy() {
            if (this.interval) clearInterval(this.interval);
        },

        toggle() {
            if (this.mode === 'countdown' && this.finished) this.reset();
            this.running = !this.running;
            this._lastTick = Date.now();
        },

        reset() {
            this.running = false;
            this.finished = false;
            this.elapsedMs = 0;
            this.remainingMs = this.baseDurationMs;
            this.updateTime();
        },

        _fmt(ms) {
            const totalSec = Math.max(0, Math.floor(ms / 1000));
            const h = Math.floor(totalSec / 3600);
            const m = Math.floor((totalSec % 3600) / 60);
            const s = totalSec % 60;
            const pad = (n) => String(n).padStart(2, '0');
            return h > 0 ? `${pad(h)}:${pad(m)}:${pad(s)}` : `${pad(m)}:${pad(s)}`;
        },

        updateTime() {
            const now = Date.now();
            const delta = now - (this._lastTick || now);
            this._lastTick = now;

            if (this.mode === 'stopwatch') {
                if (this.running) this.elapsedMs += delta;
                this.time = this._fmt(this.elapsedMs);
                this.date = this.running ? 'STOPWATCH · RUNNING' : 'STOPWATCH · PAUSED';
                return;
            }

            if (this.mode === 'countdown') {
                if (this.running && !this.finished) {
                    this.remainingMs -= delta;
                    if (this.remainingMs <= 0) {
                        this.remainingMs = 0;
                        this.running = false;
                        this.finished = true;
                    }
                }
                this.time = this._fmt(this.remainingMs);
                this.date = this.finished ? "⏰ TIME'S UP"
                    : (this.running ? 'COUNTDOWN · RUNNING' : 'COUNTDOWN · PAUSED');
                return;
            }

            const nowDate = new Date();
            const optionsTime = { hour: '2-digit', minute: '2-digit', second: '2-digit', hour12: false };
            const optionsDate = { weekday: 'short', month: 'short', day: 'numeric' };

            if (this.selectedTimezone !== 'local') {
                optionsTime.timeZone = this.selectedTimezone;
                optionsDate.timeZone = this.selectedTimezone;
            }

            // toLocaleTimeString THROWS (RangeError) on an invalid timeZone — the
            // real throw is here, not on the assignment above. Guard it so one bad
            // timezone can't freeze the whole clock at --:--:-- every tick; fall
            // back to local time instead.
            try {
                this.time = nowDate.toLocaleTimeString([], optionsTime);
                this.date = nowDate.toLocaleDateString([], optionsDate);
            } catch (e) {
                this.selectedTimezone = 'local';
                this.time = nowDate.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit', second: '2-digit', hour12: false });
                this.date = nowDate.toLocaleDateString([], { weekday: 'short', month: 'short', day: 'numeric' });
            }
        }
    }));

    // 3. Notes Widget
    // 3. Notes — markdown editor with edit/preview, interactive checklists,
    // tables, tags, and Save-to-Obsidian-vault. Accepts an options object;
    // legacy positional notesWidget('title','content') still resolves (old
    // canvases rehydrate through the same component).
    Alpine.data('notesWidget', (cfgOrTitle = {}, legacyContent = '') => {
        const cfg = (typeof cfgOrTitle === 'object' && cfgOrTitle !== null)
            ? cfgOrTitle
            : { title: cfgOrTitle, content: legacyContent };
        return {
            title: cfg.title || 'Quick Notes',
            content: cfg.content || '',
            tags: Array.isArray(cfg.tags) ? cfg.tags : [],
            slug: cfg.slug || '',
            mode: 'edit', tagInput: '',
            saving: false, saved: '', dirty: false,

            init() {
                // Restore unsaved local edits for THIS widget id (typed content
                // isn't captured by canvas serialization, so it would be lost on
                // reload). But if the SERVER content changed since the draft was
                // saved (the agent rewrote the note), the server wins — compare
                // against the baseline stored with the draft.
                const s = this.load();
                if (s && (s.content || s.title) && s.base === (cfg.content || '')) {
                    this.title = s.title ?? this.title;
                    this.content = s.content ?? this.content;
                    this.tags = Array.isArray(s.tags) ? s.tags : this.tags;
                    this.slug = s.slug || this.slug;
                } else {
                    // Fresh, or the agent changed it: adopt the server content as
                    // the new baseline so future edits autosave against it.
                    this._persist();
                }
            },

            insert(snippet) {
                const ta = this.$refs.ta;
                if (ta && typeof ta.selectionStart === 'number') {
                    const a = ta.selectionStart, b = ta.selectionEnd;
                    this.content = this.content.slice(0, a) + snippet + this.content.slice(b);
                    this.$nextTick(() => { ta.focus(); ta.selectionStart = ta.selectionEnd = a + snippet.length; });
                } else {
                    this.content += (this.content && !this.content.endsWith('\n') ? '\n' : '') + snippet;
                }
                this.autosave();
            },

            addTag() {
                const t = (this.tagInput || '').trim().replace(/,+$/, '');
                if (t && !this.tags.includes(t)) { this.tags.push(t); this.autosave(); }
                this.tagInput = '';
            },
            removeTag(i) { this.tags.splice(i, 1); this.autosave(); },

            rendered() {
                const src = this.content || '_Nothing yet — switch to Edit._';
                try {
                    let html = window.marked ? marked.parse(src, { gfm: true, breaks: true })
                                             : this.esc(src);
                    // Enable the task-list checkboxes marked renders disabled.
                    html = html.replace(/<input([^>]*?)\sdisabled(="")?([^>]*?)>/g, '<input$1$3>');
                    if (window.DOMPurify)
                        html = DOMPurify.sanitize(html, { ADD_TAGS: ['input'], ADD_ATTR: ['type', 'checked'] });
                    return html;
                } catch (e) { return this.esc(src); }
            },

            onPreviewClick(e) {
                const box = e.target;
                if (!box || box.type !== 'checkbox') return;
                e.preventDefault();
                const boxes = [...e.currentTarget.querySelectorAll('input[type=checkbox]')];
                this.toggleTask(boxes.indexOf(box));
            },

            // Toggle the Nth "- [ ] / - [x]" in the source (order matches preview).
            toggleTask(idx) {
                let i = -1;
                this.content = this.content.replace(/(-\s*\[)([ xX])(\])/g, (m, p1, c, p3) => {
                    i++;
                    if (i !== idx) return m;
                    return p1 + (c === ' ' ? 'x' : ' ') + p3;
                });
                this.autosave();
            },

            async save() {
                this.saving = true; this.saved = '';
                try {
                    const res = await fetch('/api/notes/save', {
                        method: 'POST', headers: { 'Content-Type': 'application/json' },
                        body: JSON.stringify({ title: this.title, content: this.content, tags: this.tags, slug: this.slug }),
                    });
                    const d = await res.json();
                    if (d && d.ok) { this.slug = d.slug; this.dirty = false; this.saved = '✓ Saved to vault'; this.autosave(); }
                    else this.saved = 'Save failed';
                } catch (e) { this.saved = 'Save failed'; }
                this.saving = false;
                if (this.saved.startsWith('✓')) setTimeout(() => { this.saved = ''; }, 2500);
            },

            esc(s) { const d = document.createElement('div'); d.textContent = s; return d.innerHTML; },
            _key() { return 'hn_note_' + widgetStorageId(this.$el); },
            _persist() {
                try {
                    localStorage.setItem(this._key(), JSON.stringify({
                        title: this.title, content: this.content, tags: this.tags,
                        slug: this.slug, base: cfg.content || '',
                    }));
                } catch (e) {}
            },
            autosave() { this.dirty = true; this._persist(); },
            load() { try { return JSON.parse(localStorage.getItem(this._key()) || 'null'); } catch (e) { return null; } },
        };
    });

    // 3d. Reminder / alarm — counts down to a target, then notifies + beeps.
    // Client-side (fires while the tab is open); target persists in localStorage
    // so a reload restores it.
    Alpine.data('reminderWidget', (cfg = {}) => ({
        label: cfg.label || 'Reminder',
        target: 0, remaining: '--:--', done: false, timer: null, permHint: '',

        init() {
            const saved = this.load();
            if (saved && saved.target > Date.now()) {
                this.target = saved.target; this.label = saved.label || this.label;
            } else {
                this.target = this.computeTarget(cfg);
            }
            this.save();
            this.requestPerm();
            this.tick();
            this.timer = setInterval(() => this.tick(), 1000);
        },

        destroy() { if (this.timer) clearInterval(this.timer); },

        computeTarget(c) {
            if (c.offset_seconds > 0) return Date.now() + c.offset_seconds * 1000;
            if (c.at_time) {
                const [h, m] = c.at_time.split(':').map(Number);
                const d = new Date(); d.setHours(h, m, 0, 0);
                if (c.tomorrow) d.setDate(d.getDate() + 1);
                else if (d.getTime() <= Date.now()) d.setDate(d.getDate() + 1); // passed today → tomorrow
                return d.getTime();
            }
            return Date.now() + 10 * 60 * 1000; // no time given → default 10 min
        },

        tick() {
            const ms = this.target - Date.now();
            if (ms <= 0 && !this.done) this.fire();
            this.remaining = this.fmt(Math.max(0, ms));
        },

        fmt(ms) {
            const s = Math.floor(ms / 1000);
            const h = Math.floor(s / 3600), m = Math.floor((s % 3600) / 60), ss = s % 60;
            return (h ? h + ':' : '') + String(m).padStart(2, '0') + ':' + String(ss).padStart(2, '0');
        },

        fire() {
            this.done = true;
            if (this.timer) { clearInterval(this.timer); this.timer = null; }
            this.beep();
            try {
                if (window.Notification && Notification.permission === 'granted')
                    new Notification('⏰ ' + this.label, { body: 'Reminder', silent: false });
            } catch (e) {}
        },

        beep() {
            try {
                const AC = window.AudioContext || window.webkitAudioContext;
                if (!AC) return;
                const ctx = new AC();
                [0, 0.35, 0.7].forEach(t => {
                    const o = ctx.createOscillator(), g = ctx.createGain();
                    o.connect(g); g.connect(ctx.destination);
                    o.type = 'sine'; o.frequency.value = 880;
                    g.gain.setValueAtTime(0.0001, ctx.currentTime + t);
                    g.gain.exponentialRampToValueAtTime(0.3, ctx.currentTime + t + 0.02);
                    g.gain.exponentialRampToValueAtTime(0.0001, ctx.currentTime + t + 0.28);
                    o.start(ctx.currentTime + t); o.stop(ctx.currentTime + t + 0.3);
                });
            } catch (e) {}
        },

        snooze(min) {
            this.target = Date.now() + min * 60 * 1000;
            this.done = false; this.save();
            if (this.timer) clearInterval(this.timer);
            this.tick(); this.timer = setInterval(() => this.tick(), 1000);
        },

        dismiss() {
            this.done = false;
            try { localStorage.removeItem(this._key()); } catch (e) {}
            const el = this.$el;
            if (el && window.WidgetManager) window.WidgetManager.dismiss(el);
        },

        requestPerm() {
            try {
                if (!window.Notification) { this.permHint = ''; return; }
                if (Notification.permission === 'default')
                    Notification.requestPermission().then(p => {
                        if (p !== 'granted') this.permHint = 'Allow notifications to be alerted';
                    });
                else if (Notification.permission === 'denied')
                    this.permHint = 'Notifications blocked — the beep still plays';
            } catch (e) {}
        },

        targetLabel() {
            try { return new Date(this.target).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' }); }
            catch (e) { return ''; }
        },

        _key() { return 'hn_reminder_' + widgetStorageId(this.$el); },
        save() { try { localStorage.setItem(this._key(), JSON.stringify({ target: this.target, label: this.label })); } catch (e) {} },
        load() { try { return JSON.parse(localStorage.getItem(this._key()) || 'null'); } catch (e) { return null; } },
    }));

    // 3c. Converter — calculator + unit + currency. Fully client-side so each
    // calculation is instant (no agent turn); the server only seeds the initial
    // tab + input from the user's phrasing.
    const _U = {   // conversion factors to each category's base unit
        Length: { mm: 0.001, cm: 0.01, m: 1, km: 1000, in: 0.0254, ft: 0.3048, yd: 0.9144, mi: 1609.344, nmi: 1852 },
        Mass:   { mg: 0.001, g: 1, kg: 1000, t: 1e6, oz: 28.349523, lb: 453.59237, st: 6350.29318 },
        Volume: { ml: 0.001, l: 1, tsp: 0.00492892, tbsp: 0.0147868, cup: 0.236588, pt: 0.473176, qt: 0.946353, gal: 3.785412, floz: 0.0295735 },
        Speed:  { 'm/s': 1, 'km/h': 0.277778, mph: 0.44704, knot: 0.514444, 'ft/s': 0.3048 },
        Area:   { cm2: 0.0001, m2: 1, km2: 1e6, ft2: 0.092903, acre: 4046.8564, ha: 10000, mi2: 2589988.11 },
        Data:   { B: 1, KB: 1024, MB: 1048576, GB: 1073741824, TB: 1099511627776 },
        Time:   { sec: 1, min: 60, hr: 3600, day: 86400, week: 604800 },
        // Placeholder factors — Temperature converts via formula (convTemp),
        // the keys just populate the dropdown.
        Temperature: { '°C': 1, '°F': 1, K: 1 },
    };
    const _SYM = { '$': 'USD', '€': 'EUR', '£': 'GBP', '¥': 'JPY', '₹': 'INR' };

    function _evalMath(raw) {
        let s = (raw || '').trim().toLowerCase();
        // Percent phrases first, then bare percents.
        s = s.replace(/(\d+\.?\d*)\s*%\s*of\s*(\d+\.?\d*)/g, '($1/100*$2)');
        s = s.replace(/(\d+\.?\d*)\s*%\s*off\s*(\d+\.?\d*)/g, '($2*(1-$1/100))');
        s = s.replace(/(\d+\.?\d*)\s*%\s*(?:on|plus|added to)\s*(\d+\.?\d*)/g, '($2*(1+$1/100))');
        s = s.replace(/(\d+\.?\d*)\s*%/g, '($1/100)');
        s = s.replace(/\bx\b/g, '*').replace(/×/g, '*').replace(/÷/g, '/');
        const toks = s.match(/(\d+\.?\d*|[+\-*/^()%])/g);
        if (!toks) throw new Error('empty');
        const prec = { '+': 1, '-': 1, '*': 2, '/': 2, '%': 2, '^': 3 }, right = { '^': 1 };
        const out = [], ops = []; let prev = null;
        for (const t of toks) {
            if (/^\d/.test(t)) { out.push(parseFloat(t)); prev = 'num'; }
            else if (t === '(') { ops.push(t); prev = '('; }
            else if (t === ')') {
                while (ops.length && ops[ops.length - 1] !== '(') out.push(ops.pop());
                if (!ops.length) throw new Error('paren'); ops.pop(); prev = ')';
            } else {
                if (t === '-' && (prev === null || prev === '(' || prev === 'op')) out.push(0);
                while (ops.length && ops[ops.length - 1] !== '(' &&
                    (prec[ops[ops.length - 1]] > prec[t] ||
                        (prec[ops[ops.length - 1]] === prec[t] && !right[t]))) out.push(ops.pop());
                ops.push(t); prev = 'op';
            }
        }
        while (ops.length) { const o = ops.pop(); if (o === '(') throw new Error('paren'); out.push(o); }
        const st = [];
        for (const t of out) {
            if (typeof t === 'number') st.push(t);
            else {
                const b = st.pop(), a = st.pop();
                if (a === undefined || b === undefined) throw new Error('expr');
                st.push(t === '+' ? a + b : t === '-' ? a - b : t === '*' ? a * b :
                    t === '/' ? a / b : t === '%' ? a % b : Math.pow(a, b));
            }
        }
        if (st.length !== 1 || !isFinite(st[0])) throw new Error('expr');
        return st[0];
    }
    function _fmt(n) {
        if (n === '' || n === null || n === undefined || !isFinite(n)) return '—';
        const r = Math.round(n * 1e6) / 1e6;
        return r.toLocaleString('en-US', { maximumFractionDigits: 6 });
    }

    Alpine.data('converterWidget', (cfg = {}) => ({
        tab: cfg.tab || 'calc',
        units: _U,
        // calc
        expr: '', calcResult: '0', calcErr: '',
        // units
        uCat: 'Length', uVal: 1, uFrom: 'mi', uTo: 'km', uResult: '—',
        // currency
        currencies: ['USD', 'EUR', 'GBP', 'JPY', 'CAD', 'AUD', 'CHF', 'CNY', 'INR', 'MXN', 'BRL'],
        cVal: 1, cFrom: 'USD', cTo: 'EUR', cResult: '—', fxNote: '', rates: null,

        init() {
            const parsed = this.parseSeed(cfg.seed || '');
            this.tab = parsed.tab || this.tab;
            Object.assign(this, parsed.state || {});   // uCat drives the option lists
            // A <select x-model> bound to options from x-for can't reflect a value
            // that was set before those options rendered — it falls back to the
            // first option. Clear the select-bound fields, then restore them on
            // the next tick (options now exist) so each select shows the right one.
            const sels = ['uFrom', 'uTo', 'cFrom', 'cTo'];
            const keep = {};
            sels.forEach(k => { keep[k] = this[k]; this[k] = ''; });
            this.$nextTick(() => {
                sels.forEach(k => { this[k] = keep[k]; });
                this.$nextTick(() => {
                    if (this.tab === 'calc') this.calc();
                    else if (this.tab === 'units') this.conv();
                    else this.loadFx();
                });
            });
        },

        // Route the seed to a tab; return the field values to apply in $nextTick.
        parseSeed(seed) {
            const s = (seed || '').trim();
            if (!s) return { tab: this.tab, state: {} };
            // currency: "20 usd to eur", "$50 in gbp"
            const cur = s.match(/([\d.,]+)\s*([a-z]{3}|[$€£¥₹])\s*(?:to|in|into|=|→)?\s*([a-z]{3}|[$€£¥₹])/i);
            if (cur) {
                const from = (_SYM[cur[2]] || cur[2]).toUpperCase();
                const to = (_SYM[cur[3]] || cur[3]).toUpperCase();
                if (!this.currencies.includes(from)) this.currencies.push(from);
                if (!this.currencies.includes(to)) this.currencies.push(to);
                return { tab: 'currency',
                         state: { cVal: parseFloat(cur[1].replace(/,/g, '')) || 1, cFrom: from, cTo: to } };
            }
            // units: "5 miles in km"
            const alias = {
                miles: 'mi', mile: 'mi', kilometers: 'km', kilometres: 'km', meters: 'm', metres: 'm',
                feet: 'ft', foot: 'ft', inches: 'in', inch: 'in', yards: 'yd', pounds: 'lb', pound: 'lb',
                kilograms: 'kg', grams: 'g', ounces: 'oz', ounce: 'oz', litres: 'l', liters: 'l',
                gallons: 'gal', gallon: 'gal', cups: 'cup', celsius: '°C', fahrenheit: '°F', kelvin: 'K',
                minutes: 'min', hours: 'hr', seconds: 'sec', days: 'day', weeks: 'week',
            };
            const um = s.match(/([\d.,]+)\s*([a-z°]+\/?[a-z]*2?)\s*(?:to|in|into|=|→)\s*([a-z°]+\/?[a-z]*2?)/i);
            if (um) {
                const tnorm = { c: '°C', f: '°F', k: 'K', '°c': '°C', '°f': '°F' };
                const norm = u => { const a = alias[u.toLowerCase()] || u; return tnorm[a.toLowerCase()] || a; };
                const from = norm(um[2]), to = norm(um[3]);
                for (const [cat, tbl] of Object.entries(this.units)) {
                    if (tbl[from] !== undefined && tbl[to] !== undefined) {
                        return { tab: 'units',
                                 state: { uCat: cat, uFrom: from, uTo: to, uVal: parseFloat(um[1].replace(/,/g, '')) || 1 } };
                    }
                }
            }
            return { tab: 'calc', state: { expr: s } };
        },

        calc() {
            if (!this.expr.trim()) { this.calcResult = '0'; this.calcErr = ''; return; }
            try { this.calcResult = _fmt(_evalMath(this.expr)); this.calcErr = ''; }
            catch (e) { this.calcErr = 'Not a valid expression'; }
        },

        onCatChange() {
            const keys = Object.keys(this.units[this.uCat]);
            this.uFrom = keys[0]; this.uTo = keys[1] || keys[0]; this.conv();
        },

        conv() {
            const v = parseFloat(this.uVal);
            if (!isFinite(v)) { this.uResult = '—'; return; }
            if (this.uCat === 'Temperature') { this.uResult = _fmt(this.convTemp(v, this.uFrom, this.uTo)); return; }
            const tbl = this.units[this.uCat];
            const base = v * tbl[this.uFrom];
            this.uResult = _fmt(base / tbl[this.uTo]);
        },

        convTemp(v, from, to) {
            const f = from.replace('°', '').toUpperCase(), t = to.replace('°', '').toUpperCase();
            const c = f === 'C' ? v : f === 'F' ? (v - 32) * 5 / 9 : v - 273.15;   // to Celsius
            return t === 'C' ? c : t === 'F' ? c * 9 / 5 + 32 : c + 273.15;
        },

        async loadFx() {
            try {
                const res = await fetch(`/api/fx/${encodeURIComponent(this.cFrom)}`);
                const data = await res.json();
                if (data && data.rates) {
                    this.rates = data.rates;
                    this.fxNote = data.updated ? `Rates ${data.updated}` : '';
                    // widen the currency list to everything the API returned
                    const all = Object.keys(data.rates).sort();
                    this.currencies = [...new Set([this.cFrom, ...this.currencies, ...all])]
                        .filter(c => c === this.cFrom || all.includes(c));
                } else { this.fxNote = 'Rates unavailable'; }
            } catch (e) { this.fxNote = 'Rates unavailable'; this.rates = null; }
            this.fxConv();
        },

        fxConv() {
            const v = parseFloat(this.cVal);
            if (!isFinite(v) || !this.rates || !this.rates[this.cTo]) { this.cResult = '—'; return; }
            this.cResult = _fmt(v * this.rates[this.cTo]);
        },
    }));

    // 3b. Settings — appearance (theme swatches) + preferences. The agent pops
    // this up; all controls act on the live page through window.HN, so a click
    // here changes the theme/mute for real, no round-trip.
    Alpine.data('settingsWidget', (cfg = {}) => ({
        themes: (cfg && cfg.themes && cfg.themes.length) ? cfg.themes : ((window.HN && window.HN.THEMES) || []),
        active: (cfg && cfg.active) || 'brute',
        muted: false,
        customAccent: '',
        customBg: '',
        iconStyle: '3d',

        init() {
            // The agent asked for a specific theme this turn → apply it now.
            if (cfg && cfg.apply && window.HN && window.HN.applyTheme) {
                window.HN.applyTheme(cfg.apply);
                this.active = cfg.apply;
            } else if (window.HN && window.HN.currentTheme) {
                this.active = window.HN.currentTheme();
            }
            if (window.HN && window.HN.getCustomColors) {
                const c = window.HN.getCustomColors();
                this.customAccent = c.accent || '';
                this.customBg = c.bg || '';
            }
            if (window.HN && window.HN.getIconStyle) {
                this.iconStyle = window.HN.getIconStyle();
            }
            this.muted = !!(window.HN && window.HN.isMuted && window.HN.isMuted());
            // Keep the toggle honest if mute changes from the command bar.
            this._onMute = (e) => { this.muted = !!(e.detail && e.detail.muted); };
            window.addEventListener('hn:mute', this._onMute);
            // Reflect a theme change made elsewhere (another settings panel).
            this._onTheme = (e) => {
                this.active = (e.detail && e.detail.name) || this.active;
                if (window.HN && window.HN.getCustomColors) {
                    const c = window.HN.getCustomColors();
                    this.customAccent = c.accent || '';
                    this.customBg = c.bg || '';
                }
            };
            window.addEventListener('hn:theme', this._onTheme);
            this._onIconStyle = (e) => {
                this.iconStyle = (e.detail && e.detail.style) || this.iconStyle;
            };
            window.addEventListener('hn:iconstyle', this._onIconStyle);
        },

        destroy() {
            if (this._onMute) window.removeEventListener('hn:mute', this._onMute);
            if (this._onTheme) window.removeEventListener('hn:theme', this._onTheme);
            if (this._onIconStyle) window.removeEventListener('hn:iconstyle', this._onIconStyle);
        },

        setTheme(name) {
            if (window.HN && window.HN.applyTheme) window.HN.applyTheme(name);
            this.active = name;
            this.customAccent = '';
            this.customBg = '';
        },

        setCustomAccent(hex) {
            this.customAccent = hex;
            if (window.HN && window.HN.applyCustomColors) window.HN.applyCustomColors({ accent: hex });
        },

        setCustomBg(hex) {
            this.customBg = hex;
            if (window.HN && window.HN.applyCustomColors) window.HN.applyCustomColors({ bg: hex });
        },

        resetCustomColors() {
            this.customAccent = '';
            this.customBg = '';
            if (window.HN && window.HN.resetCustomColors) window.HN.resetCustomColors();
        },

        setIconStyle(style) {
            this.iconStyle = style;
            if (window.HN && window.HN.setIconStyle) window.HN.setIconStyle(style);
        },

        toggleMute() {
            const next = !this.muted;
            if (window.HN && window.HN.setMuted) window.HN.setMuted(next);
            this.muted = next;
        },

        resetLayout() {
            try {
                localStorage.removeItem('widget_sizes');
                localStorage.removeItem('widget_order');
            } catch (e) {}
            location.reload();
        },
    }));

    // 4. Mini Music Player — a thin client over the music-player service.
    //
    // The genre/artist intelligence lives SERVER-SIDE in the music-player
    // service (:8002): its mix engine discovers artists for arbitrary genres
    // (LLM + MusicBrainz/Wikidata/AudioDB) and strictly verifies each YouTube
    // hit. This widget used to second-guess it with a hardcoded genre list and
    // a local-library matcher — which is how "jungle" (not on the list) turned
    // into an artist search and personal library tracks. Now the service
    // decides, over its SSE mix endpoint, and this side just owns the queue.
    //
    // Accepts an options object {genre, kind, autoplay, base}. Legacy
    // positional calls musicPlayerWidget('jazz', true) still resolve — nodes
    // rendered before this change rehydrate through the same component.
    Alpine.data('musicPlayerWidget', (cfgOrGenre = {}, legacyAutoplay = false) => {
        const cfg = (typeof cfgOrGenre === 'object' && cfgOrGenre !== null)
            ? cfgOrGenre
            : { genre: cfgOrGenre, autoplay: legacyAutoplay };
        return {
        queue: [],
        currentIndex: -1,
        isPlaying: false,
        audio: null,
        error: '',
        genreFilter: cfg.genre || '',
        // '' | 'genre' | 'artist' — routing's guess; '' means try genre first.
        kind: cfg.kind || '',
        autoplayWanted: !!cfg.autoplay,
        base: cfg.base || `http://${window.location.hostname}:8002`,
        webBase: cfg.webBase || `http://${window.location.hostname}:3232`,
        wallgardenUrl: cfg.wallgardenUrl || 'http://10.0.0.16:8007',
        streamTicket: cfg.streamTicket || '',
        streamAuthEnabled: !!cfg.authEnabled,
        streamTicketResource: (Array.isArray(cfg.tracks) && cfg.tracks[0]) ? (cfg.tracks[0].path || cfg.tracks[0].id || '') : '',
        streamTicketMintedAt: cfg.streamTicket ? Date.now() : 0,
        ticketLoadSeq: 0,
        initialTracks: Array.isArray(cfg.tracks) ? cfg.tracks : [],
        queueLabel: cfg.queueLabel || '',
        isEndless: cfg.endless !== false,
        es: null,
        streamStatus: '',
        showQueue: false,
        seenIds: null,          // Set — created in init (Alpine clones data objects)
        blockedArtists: null,   // Set of lowercased blocked artists this session
        mixGeneration: 0,       // bumped per requestMix so stale refills drop
        resolvedType: 'genre',  // whichever mix type actually filled the queue
        triedArtistFallback: false,
        refillInFlight: false,
        moreInFlight: false,
        lastRefillAt: 0,
        currentTime: 0,
        duration: 0,
        // Consecutive tracks the CDN refused. YouTube serves only the first
        // ~1MB of most files without a PO token, so a queue is now a mix of
        // playable and dead tracks; skipping finds the playable ones. Bounded
        // so an all-dead queue reports instead of spinning.
        deadInARow: 0,
        maxDeadInARow: 8,
        // Pending tab handoff: keep playing until the other tab confirms.
        handoffPending: null,
        handoffTimer: null,
        pruneInFlight: false,
        isShuffle: false,
        isRepeat: false,
        volume: 1.0,
        isMuted: false,
        prevVolume: 1.0,
        watchdogTimer: null,
        idleWatchdogTimer: null,
        activeTab: 'queue',
        recentHistory: [],
        lastLoggedTrackId: null,
        activePlayTrack: null,
        activePlayDuration: 0,
        activePlayStartedAt: 0,
        activePlayAccumulated: 0,
        activePlayReported: false,
        // Next-track cache warmer (see prefetchUpcoming). One 30s timer max.
        prefetchTimer: null,
        // Thumbs feedback for the CURRENT SONG ('up' | 'down' | null),
        // persisted per track id in localStorage 'hn_music_song_prefs'.
        thumbState: null,
        thumbStatus: '',
        thumbStatusTimer: null,
        // Music inherited from the widget this one replaced (see destroy()).
        // It keeps playing until THIS widget's first track is audible, so a
        // new music ask changes the song instead of cutting to silence.
        carry: null,
        // The 3D walkman card (doc-client/static/walkman-player.html) embedded
        // in an iframe. It owns the body, LCD, keys and the library drawer;
        // this component owns the audio and drives the card over postMessage.
        walkmanBase: cfg.cardUrl || '',
        walkmanOpen: false,          // drawer open → the card grows
        walkmanBaseH: 284,           // closed height; the corner grip overrides it
        walkmanResizeListener: null,
        walkmanFitObserver: null,    // keeps the card at the device's own 2:1 aspect
        walkmanReady: false,
        walkmanTimer: null,
        walkmanLast: '',
        walkmanLibLast: '',
        walkmanLibDirty: true,
        walkmanLastSec: -1,
        walkmanLibraryMode: 'queue', // 'queue' | 'history' — what the drawer lists
        walkmanListener: null,

        get walkmanSrc() {
            // Same-origin by default: this app serves its own copy of the card
            // (app/static/walkman), synced from doc-client.
            const base = this.walkmanBase || '/static/walkman/player.html';
            // driven=1: the host owns the clock, so the card never advances or
            // ends a track on its own. paused=1: no light until the host says.
            // v=3: shared vendor model-viewer, transparent poster, demand-driven LCD.
            return `${base}${base.includes('?') ? '&' : '?'}driven=1&paused=1&v=3`;
        },

        // The widget has no frame to drag any more, so its size lives in the
        // same place every other widget's does: WidgetResizer's corner grip,
        // which stores {cols, height} in localStorage. The drawer adds its own
        // 148 px on top of whatever size the grip chose.
        get walkmanHeight() {
            return this.walkmanBaseH + (this.walkmanOpen ? 148 : 0);
        },

        get currentTrack() {
            if (this.currentIndex >= 0 && this.currentIndex < this.queue.length) {
                return this.queue[this.currentIndex];
            }
            return null;
        },

        // Full playlist for the queue panel: all tracks with current indicator
        get trackList() {
            return this.queue.map((t, i) => ({ t, i, isCurrent: i === this.currentIndex }));
        },

        // Rows for the queue panel: everything after the current track, with
        // absolute indices preserved so playAt/removeAt address the real array.
        get upcoming() {
            return this.queue.map((t, i) => ({ t, i })).slice(this.currentIndex + 1);
        },

        get progress() {
            return this.duration ? (this.currentTime / this.duration) * 100 : 0;
        },

        async init() {
            console.log(`[MusicPlayer] Init. term="${this.genreFilter}" kind="${this.kind}" base=${this.base}`);
            this.seenIds = new Set();
            this.blockedArtists = new Set();
            try {
                const savedVol = localStorage.getItem('hn_music_volume');
                if (savedVol !== null) {
                    const parsed = parseFloat(savedVol);
                    if (isFinite(parsed) && parsed >= 0 && parsed <= 1) {
                        this.volume = parsed;
                        if (parsed > 0) this.prevVolume = parsed;
                    }
                }
                if (localStorage.getItem('hn_music_muted') === '1') {
                    this.isMuted = true;
                }
            } catch {}
            this.adoptCarry();
            this.audio = new Audio();
            this.audio.volume = this.isMuted ? 0 : this.volume;
            if (this.carry && this.carry.audio) {
                this.carry.audio.volume = this.isMuted ? 0 : this.volume;
            }

            // Audio Event Listeners. Each handler guards on this.audio:
            // destroy() nulls it, but events already queued on the old element
            // (a final timeupdate especially) still fire afterwards.
            this.audio.addEventListener('ended', () => {
                if (!this.audio) return;
                this.flushPlayEvent('complete');
                if (this.isRepeat) {
                    this.audio.currentTime = 0;
                    this.beginPlaySession(this.currentTrack);
                    this.audio.play();
                } else {
                    this.nextTrack({ auto: true });
                }
                this.maybeRefill();
            });
            this.audio.addEventListener('play', () => {
                this.isPlaying = true;
                if (this.activePlayTrack && !this.activePlayStartedAt) {
                    this.activePlayStartedAt = Date.now();
                }
                this.pushWalkmanState();
            });
            this.audio.addEventListener('pause', () => {
                this.isPlaying = false;
                if (this.activePlayStartedAt) {
                    this.activePlayAccumulated += Math.max(0, (Date.now() - this.activePlayStartedAt) / 1000);
                    this.activePlayStartedAt = 0;
                }
                this.pushWalkmanState();
            });
            this.audio.addEventListener('timeupdate', () => {
                if (this.audio) {
                    this.currentTime = this.audio.currentTime;
                    const sec = Math.floor(this.currentTime || 0);
                    if (sec !== this.walkmanLastSec) {
                        this.walkmanLastSec = sec;
                        this.pushWalkmanState();
                    }
                }
            });
            this.audio.addEventListener('durationchange', () => {
                if (this.audio) {
                    const dur = isFinite(this.audio.duration) ? (this.audio.duration || 0) : 0;
                    this.duration = dur;
                    if (dur > 0 && this.activePlayTrack) {
                        this.activePlayDuration = dur;
                        this.activePlayTrack.duration = dur;
                    }
                    this.pushWalkmanState();
                }
            });
            this.audio.addEventListener('error', (e) => {
                if (!this.audio || !this.audio.src) return;
                console.error('[MusicPlayer] Native audio playback error:', e);
                this.activePlayReported = true; // never log playback errors as skips
                this.handleStreamError();
            });
            try {
                const cached = localStorage.getItem('hn_music_history');
                if (cached) this.recentHistory = JSON.parse(cached);
            } catch {}

            this.audio.addEventListener('playing', () => {
                // Our own track is audible now: the inherited music can stop.
                this.releaseCarry();
                this.notePlaybackStarted();
                if (this.activePlayTrack && !this.activePlayStartedAt) {
                    this.activePlayStartedAt = Date.now();
                }
                this.recordPlayHistory(this.currentTrack);
            });

            // The card is a separate document: listen for its key presses and
            // push state from audio events plus a lightweight 1s fallback while playing.
            this.walkmanListener = (e) => this.onWalkmanMessage(e);
            window.addEventListener('message', this.walkmanListener);
            this.walkmanTimer = setInterval(() => {
                if (!this.walkmanReady || (!this.isPlaying && !this.walkmanLibDirty)) return;
                this.pushWalkmanState();
            }, 1000);

            // The card draws the walkman edge to edge, so the widget's frame IS
            // the device's silver bezel: the height is always the width over 2
            // (the model is 0.300 x 0.150 m). It is DERIVED, never stored — a
            // saved height from the old corner grip (e.g. 500 px on a 732 px
            // wide card) made the stage taller than 2:1, which shrinks the
            // camera's horizontal span below the 0.300 m body and cropped the
            // deck on both sides. Width is the only free dimension; the card's
            // own bezel drag posts column changes back to us.
            const adopt = () => {
                const el = this.$el;
                if (!el || !el.id) return;
                // clientWidth, not getBoundingClientRect: the first adopt() runs
                // while the widget's entry animation has it scaled to ~0.98, and a
                // rect read there left the stage a few px short of 2:1 for good
                // (the observer watches the border box, so it never corrected).
                const w = el.clientWidth || el.getBoundingClientRect().width;
                if (w > 40) {
                    const next = Math.max(120, Math.round(w / 2));
                    if (next !== this.walkmanBaseH) this.walkmanBaseH = next;
                }
            };
            this.walkmanResizeListener = adopt;
            adopt();
            window.addEventListener('resize', this.walkmanResizeListener);
            if (window.ResizeObserver) {
                this.walkmanFitObserver = new ResizeObserver(adopt);
                this.walkmanFitObserver.observe(this.$el);
            }

            if (this.initialTracks && this.initialTracks.length > 0) {
                // Explicit library/playlist/favorites/smart-mix queue supplied by music_hub
                this.resolvedType = 'queue';
                this.streamStatus = this.queueLabel || '';
                const landed = this.enqueue(this.initialTracks);
                if (landed > 0) {
                    this.playAt(0, { auto: true });
                    return;
                }
            }

            const term = this.genreFilter || 'lo-fi';
            // Routing tags "X music" phrasing kind=genre and named acts
            // kind=artist. Unknown → genre first: the genre pipeline is strict
            // (returns nothing rather than garbage), so a band name that isn't
            // a genre falls through to the artist mix in failover().
            this.startStream(term, this.kind === 'artist' ? 'artist' : 'genre');
        },

        // Every fetch gets a hard timeout so a hung endpoint can never
        // leave the widget stuck on "Searching signals...".
        async fetchJson(url, timeoutMs = 12000) {
            const ctrl = new AbortController();
            const timer = setTimeout(() => ctrl.abort(), timeoutMs);
            try {
                const res = await fetch(url, { signal: ctrl.signal });
                if (!res.ok) return null;
                return await res.json();
            } catch (e) {
                console.warn(`[MusicPlayer] Fetch failed/timed out: ${url}`, e);
                return null;
            } finally {
                clearTimeout(timer);
            }
        },

        asTrack(v) {
            if (v && v.isYoutube === false) {
                const localPath = v.path || v.id || '';
                return {
                    id: v.id || localPath,
                    title: v.title || localPath,
                    artist: v.artist || 'Unknown Artist',
                    album: v.album || '',
                    duration: Number(v.duration) || 0,
                    path: localPath,
                    isYoutube: false,
                    source: v.source || 'local',
                };
            }
            const vid = v.id || v.youtubeId || (typeof v.track_id === 'string' && v.track_id.startsWith('youtube://') ? v.track_id.slice(10) : '');
            return {
                id: vid,
                title: v.title,
                artist: v.artist || v.uploader || 'YouTube Music',
                duration: Number(v.duration) || 0,
                path: vid,
                isYoutube: true
            };
        },

        /** Return canonical blockable artist name, keeping real artists like Channel Tres while stripping channel wrappers. */
        canonicalArtistKey(track) {
            if (!track) return '';
            const rawArtist = String(track.artist || '').replace(/\s*-\s*Topic$/i, '').trim();
            const isPlaceholder = !rawArtist || /^(youtube(?:\s+music)?|various\s+artists)$/i.test(rawArtist);
            const isChannelWrapper = isPlaceholder
                || /\s+(?:vault|records|official|channel)$/i.test(rawArtist)
                || /^music\s+video\s+vault$/i.test(rawArtist)
                || /^[a-z0-9_]+(?:vids|uploads|hd|tv)$/i.test(rawArtist);
            if (!isChannelWrapper) return rawArtist;
            const title = String(track.title || '').trim();
            const sep = title.indexOf(' - ');
            if (sep > 0) {
                const candidate = title.slice(0, sep).replace(/\s*-\s*Topic$/i, '').trim();
                if (candidate && !/^(youtube(?:\s+music)?|various\s+artists)$/i.test(candidate)) return candidate;
            }
            return isPlaceholder ? '' : rawArtist;
        },

        isTrackBlocked(track) {
            if (!track || !this.blockedArtists || !this.blockedArtists.size) return false;
            const k = this.canonicalArtistKey(track);
            return !!(k && this.blockedArtists.has(k.toLowerCase()));
        },

        findNextUnblockedIndex(fromIdx, step = 1, allowWrap = true) {
            const len = this.queue ? this.queue.length : 0;
            if (!len) return -1;
            const maxSteps = allowWrap ? len : (step > 0 ? len - 1 - fromIdx : fromIdx);
            for (let s = 1; s <= maxSteps; s++) {
                const idx = allowWrap ? (((fromIdx + s * step) % len) + len) % len : (fromIdx + s * step);
                if (idx >= 0 && idx < len && !this.isTrackBlocked(this.queue[idx])) return idx;
            }
            return -1;
        },

        /** Append fresh (unseen) tracks to the queue. Returns how many landed. */
        enqueue(raw) {
            const blocked = this.blockedArtists;
            const fresh = (raw || [])
                .map(v => v ? this.asTrack(v) : null)
                .filter(t => {
                    if (!t || !t.id || this.seenIds.has(t.id)) return false;
                    const artistLower = this.canonicalArtistKey(t).toLowerCase();
                    return !(blocked && artistLower && blocked.has(artistLower));
                });
            fresh.forEach(t => this.seenIds.add(t.id));
            this.queue.push(...fresh);
            if (fresh.length) {
                this.walkmanLibDirty = true;
                this.pruneAhead();
            }
            return fresh.length;
        },

        /**
         * Consume the music-player mix over SSE: tracks arrive artist-by-artist
         * as the pipeline resolves them, so playback starts on the FIRST batch
         * instead of racing a timeout against the whole ~18s cold pipeline
         * (the race that used to end in Burzum for "smooth jazz").
         * type=artist is served by the same endpoint as a single tracks+done
         * pair, so one code path covers both kinds.
         */
        startStream(term, type, { refresh = false } = {}) {
            this.closeStream();
            this.resolvedType = type;
            this.streamStatus = 'Tuning in…';
            const url = `${this.base}/api/youtube/mix/${encodeURIComponent(term)}/stream`
                      + `?type=${type}${refresh ? '&refresh=1' : ''}`;
            let gotTracks = false;
            let transportRetried = false;

            const armIdleWatchdog = () => {
                if (this.idleWatchdogTimer) {
                    clearTimeout(this.idleWatchdogTimer);
                    this.idleWatchdogTimer = null;
                }
                // 45s = 3 missed 15s server heartbeats → stream wedged/dead.
                this.idleWatchdogTimer = setTimeout(() => {
                    this.closeStream();
                    if (!gotTracks) this.failover(term, type, { errorCode: 'timeout', errorMessage: 'Mix stream timed out.' });
                }, 45000);
            };

            armIdleWatchdog();
            // 90s first-track deadline even if heartbeats continue.
            this.watchdogTimer = setTimeout(() => {
                if (!gotTracks) {
                    this.closeStream();
                    this.failover(term, type, { errorCode: 'timeout', errorMessage: 'Mix stream timed out waiting for tracks.' });
                }
            }, 90000);

            this.es = new EventSource(url);
            this.es.addEventListener('status', e => {
                armIdleWatchdog();
                try { this.streamStatus = JSON.parse(e.data).message || ''; } catch {}
            });
            this.es.addEventListener('heartbeat', e => {
                armIdleWatchdog();
                try {
                    const d = JSON.parse(e.data);
                    if (d && d.phase && !gotTracks) {
                        const sec = typeof d.elapsed_s === 'number' ? ` · ${Math.round(d.elapsed_s)}s` : '';
                        this.streamStatus = `${d.phase}${sec}`;
                    }
                } catch {}
            });
            this.es.addEventListener('artists', () => {
                armIdleWatchdog();
            });
            this.es.addEventListener('tracks', e => {
                armIdleWatchdog();
                let d = {};
                try { d = JSON.parse(e.data); } catch { return; }
                const landed = this.enqueue(d.tracks);
                if (d.progress) this.streamStatus = `Loading artists ${d.progress}`;
                // A "provisional" batch is the fast-first seed (2 tracks from
                // one direct search, sent before the real discovery). It may
                // START playback, but must NOT count toward gotTracks: for an
                // artist ask like "GWAR" the genre pipeline seeds fine but
                // then fails discovery, and treating the seed as a real queue
                // suppressed the artist-mix failover — the user got 2 songs
                // and nothing else.
                if (landed > 0 && !this.isPlaying && !this.currentTrack) {
                    this.playAt(this.currentIndex >= 0 ? this.currentIndex : 0, { auto: true });
                }
                if (!gotTracks && landed > 0 && !d.provisional) {
                    gotTracks = true;
                    this.error = '';
                    if (this.watchdogTimer) {
                        clearTimeout(this.watchdogTimer);
                        this.watchdogTimer = null;
                    }
                }
            });
            this.es.addEventListener('done', () => {
                this.streamStatus = '';
                // CRITICAL: close on done. EventSource auto-reconnects after a
                // server-side close, which would re-run the entire discovery
                // pipeline in a loop and burn the service's 10/min mix limit.
                this.closeStream();
                if (!gotTracks) this.failover(term, type, { errorCode: 'empty' });
            });
            this.es.addEventListener('error', e => {
                // Server-sent terminal error event carries JSON e.data with
                // {code, message}; transport drops have no e.data and are
                // handled by es.onerror below.
                if (!e || typeof e.data !== 'string' || !e.data.length) return;
                let code = '';
                let message = '';
                try {
                    const payload = JSON.parse(e.data);
                    code = String(payload.code || '').toLowerCase();
                    message = String(payload.message || '');
                } catch {}
                this.closeStream();
                if (!gotTracks) this.failover(term, type, { errorCode: code, errorMessage: message });
            });
            this.es.onerror = () => {
                // Transport-level failure. Allow ONE built-in reconnect (flaky
                // proxy blip); a second means the service is down or the stream
                // closed uncleanly — stop and fail over if nothing played yet.
                if (!this.es) return;
                if (gotTracks) {
                    this.closeStream();
                    return;
                }
                if (!transportRetried) { transportRetried = true; return; }
                this.closeStream();
                this.failover(term, type, { transportDead: true });
            };
        },

        closeStream() {
            if (this.watchdogTimer) {
                clearTimeout(this.watchdogTimer);
                this.watchdogTimer = null;
            }
            if (this.idleWatchdogTimer) {
                clearTimeout(this.idleWatchdogTimer);
                this.idleWatchdogTimer = null;
            }
            if (this.es) {
                this.es.close();
                this.es = null;
            }
        },

        /**
         * Fallback ladder, in order of honesty:
         *   genre empty + unknown kind → artist mix (covers "Jungle" the band)
         *   transient/service errors (timeout, llm_down, scrape_down, ai_disabled) → honest error, no failover
         *   artist miss → plain YouTube search
         *   still nothing + user named something → say so and STOP. Never dump
         *     the personal library for a named genre — that's the Burzum bug.
         *   bare query only → full local library.
         *   service unreachable → offline message (the library lives on the
         *     same host, so it can't help either).
         */
        async failover(term, type, { transportDead = false, errorCode = '', errorMessage = '' } = {}) {
            this.streamStatus = '';
            if (transportDead) {
                this.error = 'Music service is offline.';
                return;
            }
            const code = String(errorCode || '').toLowerCase();
            if (code && code !== 'empty') {
                this.error = errorMessage || `Couldn't build "${term}" mix (${code}).`;
                return;
            }
            if (type === 'genre' && !this.triedArtistFallback && !this.kind && (!code || code === 'empty')) {
                this.triedArtistFallback = true;
                console.warn(`[MusicPlayer] Genre mix empty for "${term}" — retrying as artist.`);
                this.startStream(term, 'artist');
                return;
            }
            // Plain search: cheap, returns the single top hit.
            const searchData = await this.fetchJson(
                `${this.base}/api/youtube/search?query=${encodeURIComponent(term + ' music')}`, 15000);
            const hits = Array.isArray(searchData) ? searchData : (searchData ? [searchData] : []);
            if (this.enqueue(hits) > 0) {
                this.playAt(0, { auto: true });
                return;
            }
            if (this.genreFilter) {
                this.error = errorMessage || `Couldn't find "${term}" — try a different genre or artist.`;
                return;
            }
            // Bare rehydrated widget with no query at all: the library is fine.
            const localData = await this.fetchJson(`${this.base}/api/tracks`, 15000);
            const local = ((localData && localData.tracks) || [])
                .map(t => ({ id: t.path || t.id, title: t.title, artist: t.artist, path: t.path, isYoutube: false }));
            if (local.length) {
                this.queue.push(...local);
                this.walkmanLibDirty = true;
                this.playAt(0, { auto: true });
            } else {
                this.error = 'No tracks found. Music service may be offline.';
            }
        },

        /**
         * Background refill when the queue runs low. Calls the bounded
         * endless-mix/next-batch endpoint with genre + exclude IDs instead of
         * forcing a full pipeline refresh (which used to block on 600s research).
         * Floored at 90s between attempts.
         */
        maybeRefill() {
            const remaining = this.queue.length - this.currentIndex - 1;
            if (!this.isEndless || remaining > 5 || this.refillInFlight || !this.genreFilter) return;
            if (Date.now() - this.lastRefillAt < 90000) return;
            const gen = this.mixGeneration || 0;
            this.refillInFlight = true;
            this.lastRefillAt = Date.now();
            const params = new URLSearchParams();
            if (this.resolvedType === 'genre') {
                params.set('genre', this.genreFilter);
            }
            const excludeIds = this.queue
                .filter(t => t && t.isYoutube && t.id)
                .map(t => t.id)
                .slice(-50);
            if (excludeIds.length) {
                params.set('exclude', excludeIds.join(','));
            }
            this.fetchJson(
                `${this.base}/api/music/history/smart/endless-mix/next-batch?${params.toString()}`, 95000)
                .then(d => {
                    if (gen !== (this.mixGeneration || 0)) return;
                    const batch = Array.isArray(d) ? d : ((d && d.tracks) || []);
                    const landed = this.enqueue(batch);
                    if (landed) console.log(`[MusicPlayer] Refilled queue with ${landed} tracks.`);
                })
                .finally(() => { this.refillInFlight = false; });
        },

        beginPlaySession(track) {
            this.activePlayTrack = track || null;
            this.activePlayDuration = (track && Number(track.duration)) || 0;
            this.activePlayStartedAt = 0;
            this.activePlayAccumulated = 0;
            this.activePlayReported = false;
            this.duration = this.activePlayDuration;
            this.currentTime = 0;
        },

        buildStreamUrl(track, ticket = '') {
            if (track.isYoutube) {
                const streamUrl = `${this.base}/api/youtube/stream/${encodeURIComponent(track.id)}`;
                return ticket ? `${streamUrl}?ticket=${encodeURIComponent(ticket)}` : streamUrl;
            }
            const encodedPath = encodeURIComponent(track.path);
            const baseLocal = `${this.base}/api/music/stream?path=${encodedPath}`;
            return ticket ? `${baseLocal}&ticket=${encodeURIComponent(ticket)}` : baseLocal;
        },

        loadTrack({ shouldPlay = false } = {}) {
            this.pruneAhead();
            if (!this.currentTrack) return;
            if (!this.audio) {
                this.audio = new Audio();
            }
            const track = this.currentTrack;
            this.beginPlaySession(track);
            this.audio.volume = this.isMuted ? 0 : this.volume;
            const resource = track.isYoutube ? track.id : track.path;
            const ticketFresh = this.streamTicket
                && this.streamTicketResource === resource
                && (Date.now() - this.streamTicketMintedAt) < 45000;
            if (this.streamAuthEnabled && !ticketFresh) {
                const seq = ++this.ticketLoadSeq;
                this.fetchJson(`/api/hub/music/stream-ticket?resource=${encodeURIComponent(resource)}`, 5000)
                    .then(d => {
                        if (seq !== this.ticketLoadSeq || !this.audio || this.currentTrack !== track) return;
                        const tok = (d && d.ticket) || '';
                        this.streamTicket = tok;
                        this.streamTicketResource = resource;
                        this.streamTicketMintedAt = tok ? Date.now() : 0;
                        this.audio.src = this.buildStreamUrl(track, tok);
                        if (shouldPlay) {
                            this.audio.play().catch(e => {
                                console.warn('[MusicPlayer] Autoplay prevented by browser policy.', e);
                                this.isPlaying = false;
                            });
                        }
                    });
            } else {
                this.audio.src = this.buildStreamUrl(track, this.streamTicket);
            }
            this.recordPlayHistory(track);
            this.maybeRefill();
        },

        /** Jump to an absolute queue index. The one entry point for playback. */
        playAt(i, { auto = false } = {}) {
            if (!auto) this.cancelHandoff();
            if (i < 0 || i >= this.queue.length) return;
            if (this.activePlayTrack && this.activePlayTrack !== this.queue[i]) {
                this.flushPlayEvent(auto ? 'skip' : 'replace');
            }
            this.currentIndex = i;
            const shouldPlay = auto ? this.autoplayWanted : true;
            this.loadTrack({ shouldPlay });
            const track = this.currentTrack;
            const resource = track ? (track.isYoutube ? track.id : track.path) : '';
            const awaitingFreshTicket = this.streamAuthEnabled && !(
                this.streamTicket
                && this.streamTicketResource === resource
                && (Date.now() - this.streamTicketMintedAt) < 45000
            );
            if (shouldPlay && this.audio && !awaitingFreshTicket) {
                this.audio.play().catch(e => {
                    console.warn('[MusicPlayer] Autoplay prevented by browser policy.', e);
                    this.isPlaying = false;
                });
            }
        },

        /** Remove an upcoming track. The playing track isn't removable. */
        removeAt(i) {
            if (i === this.currentIndex || i < 0 || i >= this.queue.length) return;
            this.queue.splice(i, 1);
            if (i < this.currentIndex) this.currentIndex--;
            this.walkmanLibDirty = true;
        },

        playPause() {
            this.cancelHandoff();
            // Nothing of ours is loaded yet but the previous widget's music is
            // still going: the button controls what the user actually hears.
            if (this.carry && !this.currentTrack) {
                const a = this.carry.audio;
                if (a) a.paused ? a.play() : a.pause();
                return;
            }
            if (!this.audio.src) return;
            if (this.audio.paused) {
                this.audio.play();
            } else {
                this.audio.pause();
            }
        },

        nextTrack({ auto = false } = {}) {
            // Auto-advance (track ended, or a stream the CDN refused) must NOT
            // abandon a pending handoff — only a deliberate "next" does.
            if (!auto) {
                this.cancelHandoff();
                this.flushPlayEvent('skip');
            }
            if (this.queue.length === 0) return;
            const wasPlaying = this.isPlaying;
            const shouldResume = wasPlaying || auto;
            const nextFwd = this.findNextUnblockedIndex
                ? this.findNextUnblockedIndex(this.currentIndex, 1, false)
                : (this.currentIndex + 1 < this.queue.length ? this.currentIndex + 1 : -1);
            if (nextFwd >= 0) {
                this.currentIndex = nextFwd;
            } else if (this.isEndless && this.moreLikeCurrent) {
                const startGen = this.mixGeneration || 0;
                void this.moreLikeCurrent({ autoPlayNext: true, resumePlayback: shouldResume }).then((landed) => {
                    if (landed !== 0 || startGen !== (this.mixGeneration || 0) || !this.queue || this.queue.length === 0) return;
                    const wrapIdx = this.findNextUnblockedIndex
                        ? this.findNextUnblockedIndex(this.currentIndex, 1, true)
                        : ((this.currentIndex + 1) % this.queue.length);
                    if (wrapIdx < 0) {
                        this.stopPlayback();
                        return;
                    }
                    this.currentIndex = wrapIdx;
                    this.loadTrack();
                    if (shouldResume && this.audio) {
                        this.audio.play().catch(e => {
                            console.warn('[MusicPlayer] Play failed on wrap fallback:', e);
                            this.isPlaying = false;
                        });
                    }
                });
                return;
            } else {
                const wrapIdx = this.findNextUnblockedIndex
                    ? this.findNextUnblockedIndex(this.currentIndex, 1, true)
                    : ((this.currentIndex + 1) % this.queue.length);
                if (wrapIdx < 0) {
                    this.stopPlayback();
                    return;
                }
                this.currentIndex = wrapIdx;
            }
            this.loadTrack();
            if (shouldResume && this.audio) {
                this.audio.play().catch(e => {
                    console.warn('[MusicPlayer] Play failed on advance:', e);
                    this.isPlaying = false;
                });
            }
        },

        prevTrack() {
            this.cancelHandoff();
            if (this.queue.length === 0) return;
            // Standard player behavior: >3s in, "previous" means restart.
            if (this.audio && this.audio.currentTime > 3) {
                this.audio.currentTime = 0;
                return;
            }
            this.flushPlayEvent('skip');
            const wasPlaying = this.isPlaying;
            const prevIdx = this.findNextUnblockedIndex
                ? this.findNextUnblockedIndex(this.currentIndex, -1, true)
                : ((this.currentIndex - 1 + this.queue.length) % this.queue.length);
            if (prevIdx < 0) {
                this.stopPlayback();
                return;
            }
            this.currentIndex = prevIdx;
            this.loadTrack();
            if (wasPlaying) this.audio.play();
        },

        seek(percent) {
            if (this.audio && this.duration) {
                this.audio.currentTime = (percent / 100) * this.duration;
            }
        },

        handleSeek(e) {
            const rect = e.currentTarget.getBoundingClientRect();
            const percent = ((e.clientX - rect.left) / rect.width) * 100;
            this.seek(percent);
        },

        // Walk forward from `i` until a track probes playable, discarding the
        // refused ones as it goes. Returns the index to play, or -1.
        async settleOnPlayable(i, maxProbes = 25) {
            let probes = 0;
            while (i < this.queue.length && probes < maxProbes) {
                const t = this.queue[i];
                if (!t || !t.isYoutube || t.probed) return i;
                t.probed = true;
                probes++;
                if (await this.probePlayable(t.id)) return i;
                if (this.queue[i] === t) {
                    this.queue.splice(i, 1);   // dead: the next slides into i
                    this.walkmanLibDirty = true;
                    this.streamStatus = 'Skipping tracks the source refused...';
                } else {
                    i++;                        // queue moved under us
                }
            }
            return i < this.queue.length ? i : -1;
        },

        // Drop tracks the CDN will not serve BEFORE they are heard.
        //
        // Roughly three quarters of YouTube tracks currently return only their
        // first ~1MB (AUDIO_PIPELINE.md item 4), and the reactive skip in
        // handleStreamError only reacts once a track has already failed —
        // audible as a stutter. Probing the upcoming few turns that into
        // nothing at all. The probe lives on the music-player API because the
        // one request that discriminates, `Range: bytes=0-`, needs a CORS
        // preflight from a browser.
        async pruneAhead(lookahead = 4) {
            if (this.pruneInFlight) return;
            this.pruneInFlight = true;
            try {
                for (let n = 1; n <= lookahead; n++) {
                    const i = this.currentIndex + n;
                    if (i >= this.queue.length) break;
                    const t = this.queue[i];
                    if (!t || !t.isYoutube || t.probed) continue;
                    t.probed = true;
                    const playable = await this.probePlayable(t.id);
                    if (!playable && this.queue[i] === t) {
                        this.queue.splice(i, 1);
                        this.walkmanLibDirty = true;
                        n--;  // the next track slid into this slot
                    }
                }
            } finally {
                this.pruneInFlight = false;
            }
        },

        async probePlayable(id) {
            if (!id) return true;
            const ctrl = new AbortController();
            const timer = setTimeout(() => ctrl.abort(), 20000);
            try {
                const res = await fetch(`${this.base}/api/youtube/stream-info/${encodeURIComponent(id)}`,
                                        { signal: ctrl.signal });
                if (!res.ok) return true;
                const d = await res.json();
                return d.found !== false;
            } catch (e) {
                // Unknown, not dead — a blip must never discard a good track.
                return true;
            } finally {
                clearTimeout(timer);
            }
        },

        // A stream the CDN will not serve must not end the session: step to the
        // next track and keep playing. Called by the audio `error` listener.
        handleStreamError() {
            // destroy() sets src='' which itself fires `error` — skipping on
            // that would resurrect a widget the user just closed.
            if (!this.audio || !this.audio.src) return;

            this.deadInARow++;
            const canSkip = this.queue.length > 1 && this.deadInARow <= this.maxDeadInARow;
            if (canSkip) {
                this.error = '';
                this.streamStatus = 'Skipping a track the source refused...';
                this.nextTrack({ auto: true });
                // nextTrack only resumes when it thought it was playing; a
                // failed track may already have cleared that.
                if (!this.isPlaying && this.audio) this.audio.play();
                return;
            }
            this.error = this.queue.length > 1
                ? 'Nothing in this queue would play. The source is refusing these streams.'
                : 'Audio playback error.';
            this.isPlaying = false;
        },

        // A track that actually plays clears the budget, so a later bad patch
        // gets its own full set of retries.
        notePlaybackStarted() {
            this.deadInARow = 0;
            // Track N just started: warm the stream-info cache for the next
            // five queue entries — N+1 immediately (the most likely next
            // click), then N+2..N+5 staggered so a user jumping to any
            // nearby song still hits a warm cache. Each GET only primes the
            // music service's 5h extraction cache — replies are discarded
            // and every error is swallowed, so playback is never touched.
            this.prefetchUpcoming(1);
            (this.prefetchTimers || []).forEach(clearTimeout);
            clearTimeout(this.prefetchTimer);
            // Stagger 2-5 over ~45s: scraper-service extractions cost 8-15s
            // each, and firing five at once would queue them against
            // whatever extraction the player itself needs right now.
            const delays = [15000, 25000, 35000, 45000];
            this.prefetchTimers = delays.map((ms, i) => setTimeout(() => {
                this.prefetchUpcoming(2 + i);
            }, ms));
            this.prefetchTimer = setTimeout(() => {
                this.prefetchTimer = null;
                this.prefetchUpcoming(1);
            }, 30000);
        },

        // Fire-and-forget prefetch of the upcoming tracks' stream-info. Pure
        // cache warming on the music service; failures are expected (offline
        // service, dead id, aborted page) and silently ignored by design.
        prefetchUpcoming(depth) {
            try {
                for (let n = 1; n <= depth; n++) {
                    const t = this.queue[this.currentIndex + n];
                    if (!t || !t.isYoutube || !t.id) continue;
                    fetch(`${this.base}/api/youtube/stream-info/${encodeURIComponent(t.id)}`)
                        .catch(() => {});
                }
            } catch (e) { /* never let prefetch throw into the audio path */ }
        },

        recordPlayHistory(track) {
            if (!track || !track.id || track.id === this.lastLoggedTrackId) return;
            this.lastLoggedTrackId = track.id;
            console.log(`[MusicPlayer] 🎵 Now Playing: "${track.title || 'Unknown'}" by "${track.artist || 'Unknown'}" (ID: ${track.id})`);

            // Cache locally in localStorage['hn_music_history'] immediately so the
            // drawer shows what's playing. Server POST to /api/music/history happens
            // in flushPlayEvent() when the track ends or is replaced (G3 / L1), so
            // we never record bogus completion_rate: 0 start events.
            try {
                const historyItem = {
                    id: track.id,
                    title: track.title || 'Unknown',
                    artist: track.artist || 'Unknown',
                    isYoutube: !!track.isYoutube,
                    path: track.path || track.id,
                    playedAt: new Date().toISOString()
                };
                let history = [];
                const raw = localStorage.getItem('hn_music_history');
                if (raw) history = JSON.parse(raw);
                history = [historyItem, ...history.filter(h => h.id !== track.id)].slice(0, 50);
                localStorage.setItem('hn_music_history', JSON.stringify(history));
                this.recentHistory = history;
                this.walkmanLibDirty = true;
            } catch (e) {
                console.warn('[MusicPlayer] LocalStorage history error:', e);
            }
        },

        getActiveListenedSeconds() {
            let elapsed = this.activePlayAccumulated || 0;
            if (this.activePlayStartedAt) {
                elapsed += Math.max(0, (Date.now() - this.activePlayStartedAt) / 1000);
            }
            const audioPos = (this.audio && isFinite(this.audio.currentTime)) ? (this.audio.currentTime || 0) : 0;
            return Math.max(elapsed, audioPos, this.currentTime || 0);
        },

        flushPlayEvent(endReason = 'skip') {
            const track = this.activePlayTrack;
            if (!track || !track.id || this.activePlayReported) return;
            if (this.activePlayStartedAt) {
                this.activePlayAccumulated += Math.max(0, (Date.now() - this.activePlayStartedAt) / 1000);
                this.activePlayStartedAt = 0;
            }
            let listened = this.getActiveListenedSeconds();
            const dur = this.activePlayDuration || Number(track.duration) || 0;
            if (endReason === 'complete' && dur > 0) {
                listened = Math.max(listened, dur);
            }
            this.activePlayReported = true;
            // Ignore sub-second accidental blips unless the track ended cleanly
            if (listened < 1 && endReason !== 'complete') return;

            try {
                fetch(`${this.base}/api/music/history`, {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify(this.buildPlayEvent(track, {
                        listenedSeconds: listened,
                        duration: dur,
                        endReason,
                    }))
                }).catch(err => console.warn('[MusicPlayer] Failed to POST /api/music/history:', err));
            } catch {}
        },

        buildPlayEvent(track, { listenedSeconds = 0, duration = null, endReason = 'skip' } = {}) {
            // crypto.randomUUID exists only in secure contexts; the NAS serves
            // plain http, so fall back to a time+random id.
            const uid = (typeof crypto !== 'undefined' && crypto.randomUUID)
                ? crypto.randomUUID()
                : `hn-${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 10)}`;
            const trackId = track.isYoutube
                ? `youtube://${track.id}`
                : (track.path || track.id);
            const dur = Math.round(duration != null ? duration : (track.duration || this.duration || 0));
            const listened = Math.max(0, Number(listenedSeconds) || 0);
            const rate = dur > 0
                ? Math.min(listened / dur, 1.0)
                : (endReason === 'complete' ? 1.0 : 0);
            const genreKey = (this.resolvedType === 'genre' && this.genreFilter)
                ? String(this.genreFilter).toLowerCase().trim()
                : null;
            return {
                id: uid,
                track_id: trackId,
                artist: track.artist || 'Unknown',
                title: track.title || 'Unknown',
                album: track.album || '',
                timestamp: new Date().toISOString(),
                duration: dur,
                completion_rate: Number(rate.toFixed(3)),
                listened_seconds: Number(listened.toFixed(2)),
                end_reason: endReason,
                genre_key: genreKey,
                source: track.isYoutube ? 'youtube' : 'local',
                context: 'html-notes'
            };
        },

        // /api/music/history/recent returns a bare list of
        // {track_id, artist, title, album, source, last_played}.
        mapServerHistory(rows) {
            const list = Array.isArray(rows) ? rows : (rows && Array.isArray(rows.history) ? rows.history : []);
            return list.filter(h => h && h.track_id).map(h => {
                const yt = String(h.track_id).startsWith('youtube://');
                const id = yt ? String(h.track_id).slice('youtube://'.length) : h.track_id;
                return {
                    id,
                    title: h.title,
                    artist: h.artist,
                    isYoutube: yt || h.source === 'youtube',
                    path: h.track_id,
                    playedAt: h.last_played
                };
            });
        },

        async fetchHistory() {
            try {
                const res = await this.fetchJson(`${this.base}/api/music/history/recent?limit=20`, 8000);
                const serverTracks = this.mapServerHistory(res);
                if (serverTracks.length) {
                    const existingIds = new Set(serverTracks.map(t => t.id));
                    const merged = [...serverTracks];
                    (this.recentHistory || []).forEach(localTrack => {
                        if (!existingIds.has(localTrack.id)) {
                            merged.push(localTrack);
                            existingIds.add(localTrack.id);
                        }
                    });
                    this.recentHistory = merged.slice(0, 50);
                    this.walkmanLibDirty = true;
                    localStorage.setItem('hn_music_history', JSON.stringify(this.recentHistory));
                }
            } catch (e) {
                console.warn('[MusicPlayer] Error fetching history:', e);
            }
        },

        playHistoryTrack(track) {
            if (!track) return;
            const idx = this.queue.findIndex(t => t.id === track.id);
            if (idx >= 0) {
                this.playAt(idx);
            } else {
                const t = this.asTrack(track);
                this.queue.splice(this.currentIndex + 1, 0, t);
                this.walkmanLibDirty = true;
                this.playAt(this.currentIndex + 1);
            }
        },

        // ---- Thumbs feedback (artist -> music-player, video -> wallgarden) ----

        // Re-run whenever the current track changes (x-effect on the thumb
        // buttons): load THIS SONG's persisted rating and reset the transient
        // status line. Keyed by track id — a rating used to be stored per
        // artist, so liking one song lit the thumb on every song by them.
        syncThumbState(track) {
            this.thumbState = this.loadThumbPref(track && track.id);
            this.thumbStatus = '';
        },

        loadThumbPref(trackId) {
            if (!trackId) return null;
            try {
                const prefs = JSON.parse(localStorage.getItem('hn_music_song_prefs') || '{}');
                return prefs[trackId] || null;
            } catch (e) {
                return null;
            }
        },

        persistThumbPref(trackId, sentiment) {
            try {
                const prefs = JSON.parse(localStorage.getItem('hn_music_song_prefs') || '{}');
                if (sentiment) prefs[trackId] = sentiment;
                else delete prefs[trackId];
                localStorage.setItem('hn_music_song_prefs', JSON.stringify(prefs));
            } catch (e) {}
        },

        showThumbStatus(text) {
            this.thumbStatus = text;
            clearTimeout(this.thumbStatusTimer);
            this.thumbStatusTimer = setTimeout(() => { this.thumbStatus = ''; }, 2500);
        },

        // Thumbs rate the SONG that is playing (user rule 2026-10-11: "it
        // should be the song not the artist"). Optimistic: UI + storage first,
        // then fire-and-forget feeds whose failures are swallowed — feedback
        // must never disturb playback.
        //   up    → the song joins music-player's favorites (the same
        //           `youtube://<id>` entry the full app writes), and wallgarden
        //           rates the video +5
        //   down  → the song leaves favorites, posts a song-level
        //           (`target: 'song'`) dislike to `/api/radio/feedback`, and
        //           wallgarden rates the video -5
        //   clear → the song leaves favorites
        sendThumb(sentiment) {
            const track = this.currentTrack;
            if (!track || !track.id) return;

            const previous = this.thumbState;
            this.thumbState = previous === sentiment ? null : sentiment;
            this.persistThumbPref(track.id, this.thumbState);
            this.showThumbStatus(
                this.thumbState === 'up' ? 'Song saved to favorites.'
                : this.thumbState === 'down' ? 'Noted — less of this song.'
                : 'Rating cleared.'
            );

            const favPath = track.isYoutube ? `youtube://${track.id}` : (track.path || track.id);
            if (this.thumbState === 'up') {
                fetch(`${this.base}/api/favorites`, {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({
                        path: favPath,
                        title: track.title,
                        artist: track.artist,
                        source: track.isYoutube ? 'youtube' : 'local',
                        youtube_id: track.isYoutube ? track.id : null,
                        rating: 5,
                    }),
                }).catch(() => {});
            } else if (previous === 'up') {
                fetch(`${this.base}/api/favorites`, {
                    method: 'DELETE',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({ path: favPath }),
                }).catch(() => {});
            }

            if (this.thumbState === 'down' && track.artist) {
                fetch(`${this.base}/api/radio/feedback`, {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({
                        artist: track.artist,
                        title: track.title || '',
                        track_id: favPath,
                        sentiment: 'disliked',
                        target: 'song',
                        genre: this.resolvedType === 'genre' && this.genreFilter ? this.genreFilter : null,
                        context: 'html-notes',
                    }),
                }).catch(() => {});
            }

            if (this.thumbState === null) return; // toggled off: nothing else to rate

            // Wallgarden feed: route through html-notes same-origin proxy (avoids cross-origin CORS issues).
            if (track.isYoutube) {
                fetch('/api/hub/wallgarden/feedback', {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({
                        action: sentiment === 'up' ? 'like' : 'dislike',
                        video_id: track.id,
                        title: track.title || '',
                        channel_name: track.artist || '',
                    }),
                }).catch(() => {});
            }
        },

        requestMix(query) {
            const q = String(query || '').trim();
            if (!q) return;
            this.flushPlayEvent('replace');
            this.cancelHandoff();
            this.mixGeneration = (this.mixGeneration || 0) + 1;
            this.lastRefillAt = 0;
            this.moreInFlight = false;
            this.moreInFlightPromise = null;
            this.pendingAutoAdvance = null;
            this.lastMoreLanded = null;
            this.refillInFlight = false;
            if (this.audio) {
                this.audio.pause();
                this.audio.src = '';
            }
            this.isPlaying = false;
            this.genreFilter = q;
            this.kind = '';
            this.resolvedType = 'genre';
            this.triedArtistFallback = false;
            this.error = '';
            this.queue = [];
            this.currentIndex = -1;
            this.seenIds = new Set();
            this.walkmanLibDirty = true;
            this.startStream(q, 'genre');
        },

        async moreLikeCurrent({ autoPlayNext = false, resumePlayback } = {}) {
            const gen = this.mixGeneration || 0;
            if (this.moreInFlightPromise) {
                if (autoPlayNext) {
                    this.pendingAutoAdvance = { gen, startIdx: this.currentIndex, startTrack: this.currentTrack, resumePlayback };
                }
                await this.moreInFlightPromise;
                if (gen !== (this.mixGeneration || 0)) return null;
                if (autoPlayNext && this.lastMoreLanded === 0) return 0;
                return 'deferred';
            }
            const startIdx = this.currentIndex;
            const startTrack = this.currentTrack;
            this.moreInFlight = true;
            this.lastMoreLanded = null;
            this.pendingAutoAdvance = autoPlayNext ? { gen, startIdx, startTrack, resumePlayback } : null;
            let resolveInFlight;
            this.moreInFlightPromise = new Promise(r => { resolveInFlight = r; });
            try {
                const params = new URLSearchParams();
                if (this.genreFilter && this.resolvedType === 'genre') params.set('genre', this.genreFilter);
                const t = startTrack;
                const tArt = this.canonicalArtistKey ? this.canonicalArtistKey(t).toLowerCase() : '';
                if (t && !(this.blockedArtists && tArt && this.blockedArtists.has(tArt))) {
                    params.set('seed_track_id', t.isYoutube ? `youtube://${t.id}` : (t.path || t.id));
                    if (t.artist) params.set('seed_artist', t.artist);
                }
                const excludeIds = this.queue.filter(x => x && x.isYoutube && x.id).map(x => x.id).slice(-50);
                if (excludeIds.length) params.set('exclude', excludeIds.join(','));
                const d = await this.fetchJson(
                    `${this.base}/api/music/history/smart/endless-mix/next-batch?${params.toString()}`, 95000);
                if (gen !== (this.mixGeneration || 0)) return null;
                const batch = Array.isArray(d) ? d : ((d && d.tracks) || []);
                const prevLen = this.queue.length;
                const landed = this.enqueue(batch);
                this.lastMoreLanded = landed;
                const pending = (this.pendingAutoAdvance && this.pendingAutoAdvance.gen === gen) ? this.pendingAutoAdvance : null;
                this.pendingAutoAdvance = null;
                if (landed) {
                    this.streamStatus = `Added ${landed} more tracks.`;
                    if (pending && this.currentIndex === pending.startIdx && this.currentTrack === pending.startTrack) {
                        const resume = pending.resumePlayback !== undefined ? pending.resumePlayback : (this.isPlaying || true);
                        this.currentIndex = prevLen;
                        this.loadTrack();
                        if (resume && this.audio) {
                            this.audio.play().catch(e => {
                                console.warn('[MusicPlayer] Play failed on refill advance:', e);
                                this.isPlaying = false;
                            });
                        }
                    }
                } else {
                    this.streamStatus = 'No additional tracks found.';
                }
                return landed;
            } finally {
                this.moreInFlightPromise = null;
                if (gen === (this.mixGeneration || 0)) this.moreInFlight = false;
                if (resolveInFlight) resolveInFlight();
            }
        },

        toggleEndless(forced) {
            this.isEndless = typeof forced === 'boolean' ? forced : !this.isEndless;
            this.showThumbStatus(this.isEndless ? 'Endless mix on.' : 'Endless mix off.');
            if (this.isEndless) this.maybeRefill();
        },

        blockCurrentArtist() {
            const track = this.currentTrack;
            const artist = this.canonicalArtistKey ? this.canonicalArtistKey(track) : (track && String(track.artist || '').trim());
            if (!artist) {
                this.showThumbStatus('Cannot identify artist to block.');
                return;
            }
            const artistLower = artist.toLowerCase();
            if (!this.blockedArtists) this.blockedArtists = new Set();
            this.blockedArtists.add(artistLower);
            this.cancelHandoff();
            this.flushPlayEvent('skip');
            if (this.audio && !this.audio.paused) this.audio.pause();
            this.isPlaying = false;
            const trackId = track.isYoutube ? `youtube://${track.id}` : (track.path || track.id);
            fetch(`${this.base}/api/radio/feedback`, {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({
                    artist,
                    title: track.title || '',
                    track_id: trackId,
                    sentiment: 'disliked',
                    target: 'artist',
                    genre: null,
                    context: 'html-notes',
                }),
            }).catch(() => {});
            this.queue = this.queue.filter(t => t === track || !this.isTrackBlocked(t));
            this.walkmanLibDirty = true;
            const keptIdx = this.queue.indexOf(track);
            if (keptIdx >= 0) this.currentIndex = keptIdx;
            this.showThumbStatus(`Blocked ${artist}.`);
            const nextFwd = this.findNextUnblockedIndex(this.currentIndex, 1, false);
            if (nextFwd >= 0) {
                this.nextTrack({ auto: true });
            } else if (this.isEndless) {
                const startGen = this.mixGeneration || 0;
                void this.moreLikeCurrent({ autoPlayNext: true, resumePlayback: true }).then((landed) => {
                    if (landed === 0 && startGen === (this.mixGeneration || 0)) this.stopPlayback();
                });
            } else {
                const wrapIdx = this.findNextUnblockedIndex(this.currentIndex, 1, true);
                if (wrapIdx >= 0) {
                    this.nextTrack({ auto: true });
                } else {
                    this.stopPlayback();
                }
            }
        },

        // Hand the current track off to the full music-player app: open it at
        // the same position, then stop playing here so the two are not doubled.
        // The widget itself stays on the canvas so playback can resume locally.
        openInFullPlayer() {
            const track = this.currentTrack;
            if (!track) return;

            let url = this.webBase;
            let handoffId = null;
            if (track.isYoutube) {
                handoffId = this.newHandoffId();
                // Read the position BEFORE pausing.
                const params = new URLSearchParams({
                    track: track.id,
                    t: String(Math.floor((this.audio && this.audio.currentTime) || 0)),
                    autoplay: '1',
                    handoff: handoffId,
                });
                if (track.title) params.set('title', track.title);
                if (track.artist) params.set('artist', track.artist);
                if (this.genreFilter) params.set('genre', this.genreFilter);
                url = `${this.webBase}/?${params.toString()}`;
            }

            // Synchronous, so it counts as the user's gesture and no popup
            // blocker fires. With noopener the handle is null even on success,
            // so nothing below may depend on the returned handle.
            window.open(url, '_blank', 'noopener,noreferrer');

            if (!handoffId) {
                // Nothing to hand over (local file) — just stop.
                if (this.audio && !this.audio.paused) this.audio.pause();
                return;
            }
            this.awaitHandoff(handoffId);
        },

        newHandoffId() {
            if (window.crypto && window.crypto.randomUUID) {
                return window.crypto.randomUUID().replace(/-/g, '');
            }
            return `h${Date.now().toString(36)}${Math.random().toString(36).slice(2, 12)}`;
        },

        // KEEP PLAYING until the other tab is genuinely playing, then stop.
        //
        // The new tab is a different origin and cannot inherit the click that
        // opened it, so the browser usually refuses to autoplay there. Pausing
        // on faith is what produced silence on BOTH sides: this side stopped,
        // that side never started. The rendezvous record on the music-player
        // API is the only channel the two tabs share.
        //
        // While waiting we park the live position, so the other tab resumes
        // from where the music ACTUALLY got to, not from where it was when the
        // link was built.
        awaitHandoff(handoffId, timeoutMs = 45000) {
            const base = this.base;
            const started = Date.now();
            this.handoffPending = handoffId;
            this.streamStatus = 'Opening in Music Player...';

            const stop = () => {
                if (this.handoffTimer) clearInterval(this.handoffTimer);
                this.handoffTimer = null;
                this.handoffPending = null;
            };

            const tick = async () => {
                // A new track here means the listener moved on; the handoff is
                // stale and must not silence what they are playing now.
                if (this.handoffPending !== handoffId) return stop();
                if (Date.now() - started > timeoutMs) {
                    this.streamStatus = '';
                    return stop();
                }
                const position = (this.audio && this.audio.currentTime) || 0;
                try {
                    const res = await fetch(`${base}/api/handoff/${handoffId}`, {
                        method: 'PUT',
                        headers: { 'Content-Type': 'application/json' },
                        body: JSON.stringify({ track: this.currentTrack ? this.currentTrack.id : null, position }),
                    });
                    const rec = res.ok ? await res.json() : null;
                    // Re-check AFTER the await: the listener may have picked a
                    // different track while this request was in flight, and a
                    // late "started" must not silence what they just chose.
                    if (this.handoffPending !== handoffId) return stop();
                    if (rec && rec.started) {
                        stop();
                        this.streamStatus = 'Playing in Music Player';
                        if (this.audio && !this.audio.paused) this.audio.pause();
                    }
                } catch (e) {
                    // The other tab may still be loading; keep playing and retry.
                }
            };

            if (this.handoffTimer) clearInterval(this.handoffTimer);
            this.handoffTimer = setInterval(tick, 700);
            tick();
        },

        // Any deliberate change of track abandons a pending handoff — otherwise
        // the other tab starting later would pause music the listener just
        // chose here.
        cancelHandoff() {
            this.handoffPending = null;
            if (this.handoffTimer) clearInterval(this.handoffTimer);
            this.handoffTimer = null;
        },

        setVolume(vol) {
            const parsed = parseFloat(vol);
            const v = isFinite(parsed) ? Math.max(0, Math.min(1, parsed)) : 0;
            this.volume = v;
            this.isMuted = (v === 0);
            if (v > 0) this.prevVolume = v;
            const eff = this.isMuted ? 0 : this.volume;
            if (this.audio) {
                this.audio.volume = eff;
            }
            if (this.carry && this.carry.audio) {
                this.carry.audio.volume = eff;
            }
            try {
                localStorage.setItem('hn_music_volume', String(this.volume));
                localStorage.setItem('hn_music_muted', this.isMuted ? '1' : '0');
            } catch {}
        },

        toggleMute() {
            if (this.isMuted) {
                this.isMuted = false;
                this.volume = (this.prevVolume && this.prevVolume > 0) ? this.prevVolume : 1.0;
            } else {
                if (this.volume > 0) this.prevVolume = this.volume;
                this.isMuted = true;
                this.volume = 0;
            }
            const eff = this.isMuted ? 0 : this.volume;
            if (this.audio) {
                this.audio.volume = eff;
            }
            if (this.carry && this.carry.audio) {
                this.carry.audio.volume = eff;
            }
            try {
                localStorage.setItem('hn_music_volume', String(this.isMuted ? (this.prevVolume || 1.0) : this.volume));
                localStorage.setItem('hn_music_muted', this.isMuted ? '1' : '0');
            } catch {}
        },

        toggleShuffle() {
            // Shuffle only what hasn't played: history order stays intact and
            // the current track doesn't jump out from under the listener.
            this.isShuffle = !this.isShuffle;
            if (!this.isShuffle) return;
            const head = this.queue.slice(0, this.currentIndex + 1);
            const tail = this.queue.slice(this.currentIndex + 1);
            for (let i = tail.length - 1; i > 0; i--) {
                const j = Math.floor(Math.random() * (i + 1));
                [tail[i], tail[j]] = [tail[j], tail[i]];
            }
            this.queue = [...head, ...tail];
            this.walkmanLibDirty = true;
        },

        toggleRepeat() {
            this.isRepeat = !this.isRepeat;
        },

        // ---- walkman card bridge ----
        // Widget → card: setTrack (title/duration/position/playing/shuffle),
        // setLibrary (what the drawer lists) and openQueue.
        // Card → widget: action = prev | play | stop | next | select | shuffle
        // | toggle | ended.
        onWalkmanLoad() {
            this.walkmanReady = true;
            this.walkmanLibDirty = true;
            this.pushWalkmanLibrary(true);
            this.pushWalkmanState(true);
        },

        walkmanPost(msg) {
            const f = this.$refs.walkman;
            if (!f || !f.contentWindow) return;
            try { f.contentWindow.postMessage({ type: 'walkman', ...msg }, '*'); } catch (e) {}
        },

        walkmanLibrary() {
            const src = this.walkmanLibraryMode === 'history' ? (this.recentHistory || []) : (this.queue || []);
            return src.map(t => {
                const c = this.cleanTrack(t);
                return { artist: c.artist, title: c.title, duration: Math.round(t.duration || 0) };
            });
        },

        pushWalkmanLibrary(force = false) {
            if (!this.walkmanReady) return;
            if (!force && !this.walkmanLibDirty) return;
            this.walkmanLibDirty = false;
            const lib = this.walkmanLibrary();
            const sig = this.walkmanLibraryMode + '|' + lib.map(t => `${t.artist}:${t.title}`).join('|');
            if (!force && sig === this.walkmanLibLast) return;
            this.walkmanLibLast = sig;
            this.walkmanPost({ setLibrary: lib });
        },

        // One identity on the LCD: a track is printed once. YouTube tracks
        // carry the CHANNEL in `artist` ("Music Video Vault",
        // "morrisoncoursevids") and often the artist already inside the title,
        // so a plain `${artist} — ${title}` reads twice or shows a channel.
        // YouTube tracks carry the CHANNEL in `artist` ("Music Video Vault",
        // "morrisoncoursevids", "… - Topic") and often the artist inside the
        // title already. Split the real artist from the channel once, here.
        cleanTrack(track) {
            const rawArtist = String(track.artist || '').replace(/\s*-\s*Topic$/i, '').trim();
            const title = String(track.title || '')
                .replace(/\s*[\(\[][^\)\]]*(official|lyric|audio|video|hd|4k|remaster|restored|version|single)[^\)\]]*[\)\]]/gi, '')
                .replace(/\s+/g, ' ')
                .trim();
            const channelish = !rawArtist
                || /^[a-z0-9_.\-]+$/.test(rawArtist)        // handle: morrisoncoursevids
                || /vault|topic|records|official|channel$/i.test(rawArtist);
            return { artist: channelish ? '' : rawArtist, title };
        },

        lcdLabel(track) {
            if (!track) return 'Searching signals…';
            const { artist, title } = this.cleanTrack(track);
            if (!title) return artist || 'Searching signals…';
            if (!artist) return title;
            const first = artist.split(/\s+/)[0].toLowerCase();
            if (first.length > 2 && title.toLowerCase().includes(first)) return title;
            return `${artist} — ${title}`;
        },

        pushWalkmanState(force = false, { forceLibrary = false } = {}) {
            if (!this.walkmanReady) return;
            this.pushWalkmanLibrary(forceLibrary);
            const t = this.currentTrack;
            const title = this.lcdLabel(t);
            const sig = [
                title, Math.round(this.duration || 0), Math.round(this.currentTime || 0),
                this.isPlaying ? 1 : 0, this.isShuffle ? 1 : 0, this.isEndless ? 1 : 0,
                this.thumbState || '', this.isMuted ? 1 : 0,
                Math.round((this.volume ?? 1) * 100),
            ].join('|');
            if (!force && sig === this.walkmanLast) return;
            this.walkmanLast = sig;
            this.walkmanPost({ setTrack: {
                title,
                artist: t ? (t.artist || '') : '',
                duration: Math.round(this.duration || 0),
                position: Math.round(this.currentTime || 0),
                playing: !!this.isPlaying,
                shuffle: !!this.isShuffle,
                endless: !!this.isEndless,
                // steady lights on the deck's secondary keys
                thumb: this.thumbState || null,
                muted: !!this.isMuted,
                volume: this.isMuted ? (this.prevVolume || 0.78) : this.volume,
            } });
        },

        onWalkmanMessage(e) {
            const d = e.data;
            if (!d || d.type !== 'walkman') return;
            const f = this.$refs.walkman;
            if (f && f.contentWindow && e.source && e.source !== f.contentWindow) return;
            switch (d.action) {
                case 'prev': this.prevTrack(); break;
                case 'play': this.playPause(); break;
                case 'stop': this.stopPlayback(); break;
                case 'next': this.nextTrack(); break;
                case 'shuffle': this.toggleShuffle(); break;
                case 'select': this.walkmanSelect(d.index); break;
                case 'toggle': this.walkmanOpen = !!d.queueOpen; break;
                case 'ended': this.nextTrack({ auto: true }); break;
                case 'request_mix': this.requestMix(d.query); break;
                case 'more_like': void this.moreLikeCurrent(); break;
                case 'toggle_endless': this.toggleEndless(d.endless); break;
                case 'block_artist': this.blockCurrentArtist(); break;
                // the six secondary keys on the deck + 3D silver volume fader
                case 'thumb_up': this.sendThumb('up'); break;
                case 'thumb_down': this.sendThumb('down'); break;
                case 'history': this.toggleWalkmanHistory(); break;
                case 'mute': this.toggleMute(); break;
                case 'volume': this.setVolume(d.volume); break;
                // the card's silver bezel is this widget's resize grip; a drag
                // fires this at pointer rate, so it never falls through to the
                // state push below.
                case 'resize': return this.walkmanResize(d);
                case 'open': this.openInFullPlayer(); break;
                case 'close': window.WidgetManager.dismiss(this.$el); break;
                default: return;
            }
            this.pushWalkmanState(true);
        },

        // Resize from the deck's own silver bezel. The card (player.html) owns
        // the pointer capture and posts {phase:'start'|'move'|'end'|'reset',
        // dx, dy} in ITS OWN viewport coordinates; the iframe's top-left edge
        // never moves during a resize, so those deltas are stable. Width snaps
        // to grid columns (the layout is the grid); height is never touched
        // here — walkmanBaseH follows the width (2:1) through ResizeObserver.
        walkmanResize(d) {
            const el = this.$el;
            const resizer = window.WidgetResizer;
            if (!el || !el.id || !resizer) return;
            const grid = el.closest('.dashboard-grid');
            if (!grid) return;

            if (d.phase === 'reset') {
                resizer.saveSize(el.id, null);
                el.style.removeProperty('grid-column');
                // Never strip the height here: if the width does not change,
                // Alpine's :style binding does not re-fire and the deck would
                // fall back to the CSS auto height (min 180 / max 540). The
                // binding owns it, and adopt() re-derives it when the width does.
                window.dispatchEvent(new Event('resize'));
                return;
            }

            if (d.phase === 'start') {
                const rect = el.getBoundingClientRect();
                this._bezelDrag = {
                    startW: rect.width,
                    metrics: resizer.metrics(grid),
                    cols: null,
                    // Which half of the deck the drag began on: pulling the
                    // top/left bezel outward must GROW the widget, so the raw
                    // delta is flipped for that side.
                    dirX: (d.x ?? rect.width / 2) < rect.width / 2 ? -1 : 1,
                    dirY: (d.y ?? rect.height / 2) < rect.height / 2 ? -1 : 1,
                };
                el.classList.add('is-resizing-bezel');
                return;
            }

            const drag = this._bezelDrag;
            if (!drag) return;
            const raw = Math.abs(d.dx || 0) + Math.abs(d.dy || 0);
            // A click that never moved is not a resize: on a compact/mobile
            // layout the widget renders one column wide, and sizing it from
            // that would shrink it for good.
            if (raw <= 3) {
                if (d.phase === 'end') {
                    el.classList.remove('is-resizing-bezel');
                    this._bezelDrag = null;
                }
                return;
            }
            // The deck scales as one object, so either axis drives the width:
            // follow whichever one the pointer moved furthest along, with the
            // vertical axis doubled (a 2:1 body grows 2 px wide per 1 px tall).
            const dx = (d.dx || 0) * drag.dirX;
            const dy = (d.dy || 0) * drag.dirY;
            const grow = Math.abs(dx) >= Math.abs(dy * 2) ? dx : dy * 2;
            const { colWidth, gap, trackCount } = drag.metrics;
            let cols = Math.round((drag.startW + grow + gap) / (colWidth + gap));
            cols = Math.min(Math.max(cols, resizer.MIN_COLS),
                            Math.min(resizer.MAX_COLS, trackCount));
            el.style.gridColumn = `span ${cols}`;
            drag.cols = cols;

            if (d.phase === 'end') {
                if (drag.cols !== null && d.moved !== false) {
                    resizer.saveSize(el.id, { cols: drag.cols });
                }
                el.classList.remove('is-resizing-bezel');
                this._bezelDrag = null;
                // Charts/masonry re-measure on window resize; the widget's own
                // height already followed through ResizeObserver.
                window.dispatchEvent(new Event('resize'));
            }
        },

        stopPlayback() {
            this.cancelHandoff();
            this.flushPlayEvent('skip');
            if (this.audio) {
                try { this.audio.pause(); } catch (e) {}
                this.audio.currentTime = 0;
            }
            this.currentTime = 0;
            this.isPlaying = false;
            this.pushWalkmanState(true);
        },

        walkmanSelect(i) {
            if (i == null || i < 0) return;
            if (this.walkmanLibraryMode === 'history') {
                this.playHistoryTrack((this.recentHistory || [])[i]);
            } else {
                this.playAt(i);
            }
            this.pushWalkmanState(true);
        },

        // The drawer lists the queue by default; this swaps it to the recent
        // history (same drawer, same search) and opens it.
        async toggleWalkmanHistory() {
            this.walkmanLibraryMode = this.walkmanLibraryMode === 'history' ? 'queue' : 'history';
            this.walkmanLibDirty = true;
            if (this.walkmanLibraryMode === 'history') await this.fetchHistory();
            this.pushWalkmanLibrary(true);
            this.walkmanOpen = true;
            this.walkmanPost({ openQueue: true });
        },

        formatTime(sec) {
            if (!sec || isNaN(sec)) return '0:00';
            const m = Math.floor(sec / 60);
            const s = Math.floor(sec % 60);
            return `${m}:${s < 10 ? '0' : ''}${s}`;
        },

        destroy() {
            // Fires on close-button dismissal AND when the media singleton
            // swaps this widget for a new one. Closing the SSE stream here is
            // load-bearing: an orphaned EventSource keeps auto-reconnecting
            // and re-running the discovery pipeline against the rate limit.
            this.closeStream();
            this.cancelHandoff();
            if (this.walkmanListener) {
                window.removeEventListener('message', this.walkmanListener);
                this.walkmanListener = null;
            }
            if (this.walkmanTimer) { clearInterval(this.walkmanTimer); this.walkmanTimer = null; }
            if (this.walkmanFitObserver) { this.walkmanFitObserver.disconnect(); this.walkmanFitObserver = null; }
            if (this.walkmanResizeListener) {
                window.removeEventListener('resize', this.walkmanResizeListener);
                this.walkmanResizeListener = null;
            }
            // A swap (a new music ask) must not cut to silence while the new
            // mix is still being discovered — that can take 5-20 s. Park what
            // is audible for the replacement to adopt; it stops once the new
            // widget's first track actually plays. A user dismissal stops
            // everything at once (WidgetManager.dismiss marks the element).
            const dismissed = !!(this.$el && this.$el.dataset
                && this.$el.dataset.userDismissed === '1');
            if (!dismissed) {
                if (this.audio && this.audio.src && !this.audio.paused) {
                    this.releaseCarry();
                    this.parkForSuccessor();
                    return;
                }
                if (this.carry) {
                    // Replaced again before our own track started: hand the
                    // still-playing inherited music on, don't drop it.
                    const c = this.carry;
                    this.carry = null;
                    c.park();
                    this.stopAudio();
                    return;
                }
            }
            this.flushPlayEvent('replace');
            this.releaseCarry();
            this.stopAudio();
        },

        stopAudio() {
            if (this.audio) {
                this.audio.pause();
                this.audio.src = '';
                this.audio = null;
            }
        },

        // Leave this widget's audio playing in a page-level slot. Nobody
        // claiming it within the window means the widget was removed, not
        // replaced — then it stops.
        parkForSuccessor() {
            const owner = this;
            const carry = {
                audio: this.audio,
                track: this.currentTrack,
                timer: null,
                park() {
                    const prev = window.__hnMusicCarry;
                    if (prev && prev !== carry) prev.stop();
                    clearTimeout(carry.timer);
                    carry.timer = setTimeout(() => carry.stop(), 2000);
                    window.__hnMusicCarry = carry;
                },
                stop() {
                    clearTimeout(carry.timer);
                    if (window.__hnMusicCarry === carry) window.__hnMusicCarry = null;
                    owner.stopAudio();
                },
            };
            carry.park();
        },

        adoptCarry() {
            const carry = window.__hnMusicCarry;
            if (!carry) return;
            clearTimeout(carry.timer);
            window.__hnMusicCarry = null;
            this.carry = carry;
            const t = carry.track;
            if (t && t.title) console.log(`[MusicPlayer] Keeping "${t.title}" playing until the new mix starts.`);
        },

        releaseCarry() {
            const c = this.carry;
            this.carry = null;
            if (!c) return;
            c.stop();
            // carry.stop() reaches the parking widget's stopAudio(); stop the
            // element we actually hold too, so a carry whose owner was already
            // torn down cannot keep playing after this widget is gone.
            if (c.audio) {
                c.audio.pause();
                c.audio.src = '';
            }
        }
        };
    });

    // 5. YouTube Player Widget
    // candidates: alternate video ids to try when a video refuses to embed
    // (music-label videos frequently block embedding — error 101/150).
    // The video itself lives INSIDE the CRT-TV card (app/static/crt/player.html):
    // the card owns the YouTube player, the channel-change static, the knobs
    // and the power-on flash; this component owns video resolution, the
    // candidate fallback and grid sizing — the same split as the music widget
    // and its walkman deck.
    Alpine.data('youtubePlayerWidget', (initialVideoId = '', title = 'YouTube Player', candidates = [], searchQuery = '') => {
        // The cabinet is one object: 0.600 x 0.330 m → aspect 1.8182
        // (.agents/PLAN-youtube-crt-tv.md). Height is DERIVED from the width,
        // never stored — a free height would break the camera fit and crop
        // the cabinet.
        const TV_ASPECT = 0.6 / 0.33;
        return {
        videoId: initialVideoId,
        isLoading: false,
        error: '',
        watchUrl: '',
        title: title || 'YouTube Player',
        candidates: Array.isArray(candidates) ? candidates.filter(Boolean) : [],
        searchQuery: searchQuery || '',
        attemptedIds: [],
        fetchedMoreCandidates: false,
        // Closed height; adopt() keeps it at width / TV_ASPECT. The card's
        // silver bezel is the resize grip (tvResize below), so WidgetResizer
        // never decorates a corner handle nor applies a stored height here.
        tvBaseH: 330,
        tvResizeListener: null,
        tvFitObserver: null,
        crtListener: null,
        // Knob settings the card reports; the card acts on them locally, we
        // just remember them (e.g. for a future state push).
        crtVolume: 100,
        crtPowerOn: true,
        wgState: '',
        get tvHeight() {
            // No drawer: the cabinet's height IS the widget's height.
            return this.tvBaseH;
        },

        init() {
            // The card is a separate document: it posts ready / embed-error /
            // channel-up / volume / power / resize; we post tune / error.
            this.crtListener = (e) => this.onCrtMessage(e);
            window.addEventListener('message', this.crtListener);

            // The widget's frame IS the cabinet, so the height always follows
            // the width. Same clientWidth-not-rect rule as the music deck:
            // the first adopt() runs while the entry animation scales the
            // widget to ~0.98, and a rect read there would size it short.
            const adopt = () => {
                const el = this.$el;
                if (!el || !el.id) return;
                const w = el.clientWidth || el.getBoundingClientRect().width;
                if (w > 40) {
                    const next = Math.max(120, Math.round(w / TV_ASPECT));
                    if (next !== this.tvBaseH) this.tvBaseH = next;
                }
            };
            this.tvResizeListener = adopt;
            adopt();
            window.addEventListener('resize', this.tvResizeListener);
            if (window.ResizeObserver) {
                this.tvFitObserver = new ResizeObserver(adopt);
                this.tvFitObserver.observe(this.$el);
            }

            if (this.videoId) {
                this.resolveVideo();
            }
        },

        destroy() {
            if (this.crtListener) {
                window.removeEventListener('message', this.crtListener);
                this.crtListener = null;
            }
            if (this.tvFitObserver) { this.tvFitObserver.disconnect(); this.tvFitObserver = null; }
            if (this.tvResizeListener) {
                window.removeEventListener('resize', this.tvResizeListener);
                this.tvResizeListener = null;
            }
        },

        // ── CRT card plumbing ────────────────────────────────────────────
        sendCrt(msg) {
            const f = this.$refs.crt;
            if (!f || !f.contentWindow) return;
            try { f.contentWindow.postMessage({ type: 'crt', ...msg }, '*'); } catch (e) {}
        },

        // The card draws every state (static, NO SIGNAL, OSD) — the parent has
        // no overlays any more — so each error set must reach the card.
        setError(msg) {
            this.error = msg;
            if (msg) this.sendCrt({ action: 'error', message: msg, watchUrl: this.watchUrl || '' });
        },

        onCrtMessage(e) {
            const d = e.data;
            if (!d || d.type !== 'crt') return;
            const f = this.$refs.crt;
            if (!f || !f.contentWindow || e.source !== f.contentWindow) return;
            switch (d.action) {
                case 'ready':
                    // The card just (re)loaded; anything posted before its
                    // listener existed was dropped — re-send the current tune
                    // (only once resolveVideo() has actually tuned an ID via
                    // playById, never a raw "query:..." string mid-search).
                    if (this.crtVolume !== 100) {
                        this.sendCrt({ action: 'state', volume: this.crtVolume });
                    }
                    if (this.error) {
                        this.sendCrt({ action: 'error', message: this.error,
                                       watchUrl: this.watchUrl || '' });
                    } else if (this.videoId && this.attemptedIds.length > 0) {
                        this.sendCrt({ action: 'tune', video: this.videoId, title: this.title,
                                       channel: Math.max(0, this.attemptedIds.indexOf(this.videoId)) });
                    }
                    return;
                case 'embed-error': return this.handleEmbedError(d.code);
                case 'channel-up': return this.channelUp();
                // knobs work inside the card; we only remember the settings
                case 'volume': this.crtVolume = d.volume; return;
                case 'power': this.crtPowerOn = !!d.playing; return;
                // the cabinet's bezel is this widget's resize grip
                case 'resize': return this.tvResize(d);
                default: return;
            }
        },

        // The channel knob: advance like a TV would. Next unattempted
        // candidate → one-shot re-search (same rule as handleEmbedError) →
        // wrap around the channels already discovered so the dial never
        // dead-ends or double-fetches.
        async channelUp() {
            let next = this.candidates.find(id => !this.attemptedIds.includes(id));
            if (!next && !this.fetchedMoreCandidates && (this.searchQuery || this.title)) {
                this.fetchedMoreCandidates = true;
                try {
                    const q = this.searchQuery || this.title;
                    const res = await fetch(`/api/youtube/candidates?query=${encodeURIComponent(q)}&limit=8`);
                    if (res.ok) {
                        const data = await res.json();
                        for (const id of ((data && data.results) || []).map(r => r.id).filter(Boolean)) {
                            if (!this.candidates.includes(id)) this.candidates.push(id);
                        }
                        next = this.candidates.find(id => !this.attemptedIds.includes(id));
                    }
                } catch (e) {}
            }
            if (next) {
                this.playById(next);
                return;
            }
            if (this.attemptedIds.length > 0) {
                const idx = this.attemptedIds.indexOf(this.videoId);
                const wrap = this.attemptedIds[(idx + 1) % this.attemptedIds.length];
                if (wrap) this.playById(wrap);
            }
        },

        async resolveVideo() {
            let query = this.videoId;
            if (query.startsWith('query:')) {
                query = query.substring(6);
            }

            const isYtId = /^[a-zA-Z0-9_-]{11}$/.test(query);
            const isUrl = query.includes('youtube.com') || query.includes('youtu.be');

            if (isYtId) {
                this.playById(query);
                return;
            }

            if (isUrl) {
                const extracted = this.extractYoutubeId(query);
                if (extracted) {
                    this.playById(extracted);
                    return;
                }
            }

            if (query && query.trim() !== '') {
                this.searchQuery = this.searchQuery || query;
                this.isLoading = true;
                this.error = '';
                try {
                    const res = await fetch(`/api/youtube/candidates?query=${encodeURIComponent(query)}`);
                    if (res.ok) {
                        const data = await res.json();
                        const results = (data && data.results) || [];
                        if (results.length > 0) {
                            this.candidates = results.map(r => r.id).filter(Boolean);
                            if (results[0].title) this.title = results[0].title;
                            this.playById(this.candidates.shift());
                        } else {
                            this.setError('No videos found for this search.');
                        }
                    } else {
                        this.setError('Failed to find video.');
                    }
                } catch (err) {
                    this.setError('Search connection error.');
                } finally {
                    this.isLoading = false;
                }
            }
        },

        playById(id) {
            this.videoId = id;
            this.error = '';
            this.watchUrl = '';
            this.wgState = '';
            this.attemptedIds.push(id);
            // The card owns everything YouTube: the static burst, the dial
            // spin, the iframe swap, the power-on flash and the OSD. channel
            // is this attempt's 0-based index into the tuning history.
            this.sendCrt({ action: 'tune', video: id, title: this.title, channel: this.attemptedIds.length - 1 });
            // Sync watched event back to Wallgarden through same-origin hub proxy
            if (id && typeof fetch === 'function') {
                fetch('/api/hub/wallgarden/feedback', {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({ action: 'watched', video_id: id, title: this.title || '' }),
                }).catch(() => {});
            }
        },

        wallgardenFeedback(action) {
            if (!this.videoId || !action || typeof fetch !== 'function') return;
            this.wgState = action;
            fetch('/api/hub/wallgarden/feedback', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({
                    action,
                    video_id: this.videoId,
                    title: this.title || '',
                }),
            }).catch(() => {});
            if (action === 'dislike') {
                this.channelUp();
            }
        },

        // Resize from the cabinet's own bezel. The card (crt/player.html) owns
        // the pointer capture and posts {phase:'start'|'move'|'end'|'reset',
        // dx, dy, x, y} in ITS OWN viewport coordinates; the iframe's top-left
        // edge never moves during a resize, so those deltas are stable. Width
        // snaps to grid columns (the layout is the grid); height is never
        // touched here — tvBaseH follows the width (1.8182:1) through
        // ResizeObserver.
        tvResize(d) {
            const el = this.$el;
            const resizer = window.WidgetResizer;
            if (!el || !el.id || !resizer) return;
            const grid = el.closest('.dashboard-grid');
            if (!grid) return;

            if (d.phase === 'reset') {
                resizer.saveSize(el.id, null);
                el.style.removeProperty('grid-column');
                // Never strip the height here: if the width does not change,
                // Alpine's :style binding does not re-fire and the cabinet
                // would fall back to the CSS auto height. The binding owns
                // it, and adopt() re-derives it when the width does.
                window.dispatchEvent(new Event('resize'));
                return;
            }

            if (d.phase === 'start') {
                const rect = el.getBoundingClientRect();
                this._bezelDrag = {
                    startW: rect.width,
                    metrics: resizer.metrics(grid),
                    cols: null,
                    moved: false,
                    // Which half of the cabinet the drag began on: pulling the
                    // top/left bezel outward must GROW the widget, so the raw
                    // delta is flipped for that side.
                    dirX: (d.x ?? rect.width / 2) < rect.width / 2 ? -1 : 1,
                    dirY: (d.y ?? rect.height / 2) < rect.height / 2 ? -1 : 1,
                };
                el.classList.add('is-resizing-bezel');
                return;
            }

            const drag = this._bezelDrag;
            if (!drag) return;
            const raw = Math.abs(d.dx || 0) + Math.abs(d.dy || 0);
            if (raw > 3 || d.moved === true) drag.moved = true;
            // A click that never moved is not a resize: on a compact/mobile
            // layout the widget renders one column wide, and sizing it from
            // that would shrink it for good.
            if (!drag.moved && raw <= 3) {
                if (d.phase === 'end') {
                    el.classList.remove('is-resizing-bezel');
                    this._bezelDrag = null;
                }
                return;
            }
            // The cabinet scales as one object, so either axis drives the
            // width: follow whichever one the pointer moved furthest along,
            // with the vertical axis scaled by the cabinet aspect (1.818 px
            // wide per 1 px tall).
            const dx = (d.dx || 0) * drag.dirX;
            const dy = (d.dy || 0) * drag.dirY;
            const grow = Math.abs(dx) >= Math.abs(dy * TV_ASPECT) ? dx : dy * TV_ASPECT;
            const { colWidth, gap, trackCount } = drag.metrics;
            let cols = Math.round((drag.startW + grow + gap) / (colWidth + gap));
            cols = Math.min(Math.max(cols, resizer.MIN_COLS),
                            Math.min(resizer.MAX_COLS, trackCount));
            el.style.gridColumn = `span ${cols}`;
            drag.cols = cols;

            if (d.phase === 'end') {
                if (drag.cols !== null && drag.moved && d.moved !== false) {
                    resizer.saveSize(el.id, { cols: drag.cols });
                }
                el.classList.remove('is-resizing-bezel');
                this._bezelDrag = null;
                // Charts/masonry re-measure on window resize; the widget's own
                // height already followed through ResizeObserver.
                window.dispatchEvent(new Event('resize'));
            }
        },

        async handleEmbedError(code) {
            console.warn(`[YouTubePlayer] Embed error ${code} for ${this.videoId} — trying next candidate.`);
            // 101/150 = embedding disabled, 100 = removed/private, 2 = bad id
            let next = this.candidates.find(id => !this.attemptedIds.includes(id));
            if (!next && !this.fetchedMoreCandidates && (this.searchQuery || this.title)) {
                this.fetchedMoreCandidates = true;
                try {
                    const q = this.searchQuery || this.title;
                    const res = await fetch(`/api/youtube/candidates?query=${encodeURIComponent(q)}&limit=8`);
                    if (res.ok) {
                        const data = await res.json();
                        this.candidates.push(...((data && data.results) || []).map(r => r.id).filter(Boolean));
                        next = this.candidates.find(id => !this.attemptedIds.includes(id));
                    }
                } catch (e) {}
            }
            if (next) {
                this.playById(next);
            } else {
                this.watchUrl = `https://www.youtube.com/watch?v=${this.videoId || this.attemptedIds[0]}`;
                // The card answers with static + "NO SIGNAL · PLEASE STAND BY".
                this.setError('This video blocks embedding.');
            }
        },

        extractYoutubeId(url) {
            const regExp = /^.*(youtu.be\/|v\/|u\/\w\/|embed\/|watch\?v=|\&v=)([^#\&\?]*).*/;
            const match = url.match(regExp);
            return (match && match[2].length === 11) ? match[2] : null;
        }
        };
    });

    // Confirm card for a destructive container action. The action is already
    // parked server-side; this button is the ONLY thing that fires it, and the
    // server consumes the pending id so a double-click cannot run it twice.
    Alpine.data('actionConfirmWidget', (initial) => ({
        pendingId: (initial && initial.pendingId) || '',
        label: (initial && initial.label) || '',
        busy: false,
        done: false,
        ok: false,
        message: '',

        async run() {
            if (this.busy || this.done || !this.pendingId) return;
            this.busy = true;
            try {
                const res = await fetch('/api/actions/run', {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({ pending_id: this.pendingId }),
                });
                const data = await res.json();
                this.ok = Boolean(data && data.success);
                this.message = this.ok
                    ? `${this.label} started.`
                    : (data && (data.error || data.detail)) || 'Action failed.';
            } catch (e) {
                this.ok = false;
                this.message = 'Could not reach the server.';
            } finally {
                this.busy = false;
                this.done = true;
            }
        },

        cancel() {
            this.done = true;
            this.ok = false;
            this.message = 'Cancelled — nothing ran.';
            // Tell the server to drop it so it cannot be fired later.
            fetch('/api/actions/cancel', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ pending_id: this.pendingId }),
            }).catch(() => {});
        },
    }));

    // App Hub launcher grid. Initial app list is baked server-side (paints
    // immediately); a 45s poll of /api/services refreshes status dots and picks
    // up newly registered services IN PLACE — Alpine state only, never a canvas
    // repaint, so live media elsewhere on the canvas is untouched.
    // The session's standing asks (watches). Cancel is a session-scoped
    // DELETE; the list re-syncs from /api/watches when the event stream says
    // a watch fired or was removed.
    Alpine.data('watchListWidget', (initial) => ({
        watches: Array.isArray(initial) ? initial : [],
        init() {
            this._onSync = () => this.resync();
            window.addEventListener('hn:watches', this._onSync);
        },
        destroy() {
            if (this._onSync) window.removeEventListener('hn:watches', this._onSync);
        },
        cadence(w) {
            const s = Number(w.interval_s || 0);
            const every = s >= 3600 ? `${Math.round(s / 3600)}h` : s >= 60 ? `${Math.round(s / 60)}m` : `${s}s`;
            return `${w.kind.replace('_', ' ')} · every ${every}` + (w.fire_count ? ` · fired ${w.fire_count}×` : '');
        },
        _session() {
            try { return localStorage.getItem('html_notes_session_id') || ''; } catch (e) { return ''; }
        },
        async resync() {
            try {
                const res = await fetch(`/api/watches?session_id=${encodeURIComponent(this._session())}`);
                if (res.ok) { const d = await res.json(); if (d && Array.isArray(d.watches)) this.watches = d.watches; }
            } catch (e) { /* keep what we have */ }
        },
        async cancel(id) {
            this.watches = this.watches.filter(w => w.id !== id);   // optimistic
            try {
                await fetch(`/api/watches/${encodeURIComponent(id)}?session_id=${encodeURIComponent(this._session())}`,
                            { method: 'DELETE' });
            } catch (e) { this.resync(); }
        },
    }));

    // Live widget chrome (scoreboard, weather, stock, crypto): a ⟳ button, an
    // auto toggle and "updated Ns ago". On its TTL it asks the server to
    // re-pull and re-render THIS widget in place (HN.refreshWidget → POST
    // /api/widget/<session>/<id>/refresh); the reply is painted through the
    // normal versioned reconciler, so only a changed widget's node moves and
    // a playing video elsewhere never stutters. Paused while the tab is hidden.
    // A nested x-data scope: it lives inside widgets that have their own.
    Alpine.data('liveWidget', (opts) => ({
        ttl: Math.max(15, Number(opts && opts.ttl) || 0),
        auto: true,
        busy: false,
        updatedAt: Date.now(),
        ago: 'just now',
        _timer: null,
        _tick: null,
        _onVis: null,

        init() {
            this._tick = setInterval(() => this._updateAgo(), 5000);
            this._arm();
            this._onVis = () => {
                if (document.hidden) { this._disarm(); return; }
                this._arm();
                if (this.auto && Date.now() - this.updatedAt > this.ttl * 1000) this.refresh();
            };
            document.addEventListener('visibilitychange', this._onVis);
        },

        destroy() {
            this._disarm();
            if (this._tick) { clearInterval(this._tick); this._tick = null; }
            if (this._onVis) document.removeEventListener('visibilitychange', this._onVis);
        },

        _arm() {
            this._disarm();
            if (this.auto && this.ttl > 0) {
                this._timer = setInterval(() => { if (!document.hidden) this.refresh(); }, this.ttl * 1000);
            }
        },

        _disarm() {
            if (this._timer) { clearInterval(this._timer); this._timer = null; }
        },

        toggle() {
            this.auto = !this.auto;
            this._arm();
        },

        _updateAgo() {
            const s = Math.round((Date.now() - this.updatedAt) / 1000);
            this.ago = s < 10 ? 'just now' : s < 60 ? `${s}s ago` : `${Math.round(s / 60)}m ago`;
        },

        async refresh() {
            if (this.busy) return;
            const w = this.$el.closest('.widget-container');
            if (!w || !w.id || !window.HN || !HN.refreshWidget) return;
            this.busy = true;
            try {
                const r = await HN.refreshWidget(w.id);
                if (r && r.ok) this.updatedAt = Date.now();
            } finally {
                this.busy = false;
                this._updateAgo();
            }
        },
    }));

    Alpine.data('appGridWidget', (initial) => ({
        apps: (initial && initial.apps) || [],
        stale: Boolean(initial && initial.stale),
        iconStyle: (window.HN && window.HN.getIconStyle) ? window.HN.getIconStyle() : 'vector',
        _timer: null,
        _onIconStyle: null,

        init() {
            this._timer = setInterval(() => this.refresh(), 45000);
            this._onIconStyle = (e) => {
                this.iconStyle = (e.detail && e.detail.style) || this.iconStyle;
            };
            window.addEventListener('hn:iconstyle', this._onIconStyle);
        },

        destroy() {
            if (this._timer) { clearInterval(this._timer); this._timer = null; }
            if (this._onIconStyle) window.removeEventListener('hn:iconstyle', this._onIconStyle);
        },

        visibleApps() {
            return this.apps.filter(a => !a.hidden && a.launch_url);
        },

        async refresh() {
            try {
                const res = await fetch('/api/services');
                if (!res.ok) return;
                const data = await res.json();
                if (data && Array.isArray(data.apps)) {
                    this.apps = data.apps;
                    this.stale = Boolean(data.stale);
                }
            } catch (e) {
                // Portal or html-notes hiccup — keep showing what we have.
                this.stale = true;
            }
        },

        async _override(app, body) {
            try {
                const res = await fetch(`/api/services/${encodeURIComponent(app.id)}/override`, {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify(body),
                });
                if (res.ok) this.refresh();
            } catch (e) {
                console.warn('[AppGrid] override failed', e);
            }
        },

        togglePin(app) {
            app.pinned = !app.pinned;   // optimistic; refresh() reconciles
            this._override(app, { pinned: app.pinned });
        },

        hideApp(app) {
            app.hidden = true;
            this._override(app, { hidden: true });
        },
    }));

});
