// ═══════════════════════════════════════════════════════════
// HTML Notes PWA — Service Worker
// Cache-first for heavy immutable static assets (3D models, vendor libs,
// posters); network-first for app shell; bypasses API/SSE endpoints.
// ═══════════════════════════════════════════════════════════

// DEV GUARD: Self-destruct on localhost to prevent stale cache issues
if (
    self.location.hostname === 'localhost' ||
    self.location.hostname === '127.0.0.1'
) {
    self.addEventListener('install', () => self.skipWaiting());
    self.addEventListener('activate', (event) => {
        event.waitUntil(self.registration.unregister());
    });
    // Block ALL fetch interception in dev mode
    self.addEventListener('fetch', () => {});
} else {
    const CACHE_NAME = 'html-notes-v2';
    const APP_SHELL = [
        '/',
        '/static/manifest.json',
    ];
    const BYPASS_PREFIXES = ['/api/', '/session/', '/health', '/models', '/execute/'];
    const IMMUTABLE_STATIC_PREFIXES = [
        '/static/vendor/',
        '/static/lib/',
        '/static/walkman/models/',
        '/static/crt/models/',
        '/static/walkman/poster.webp',
        '/static/crt/poster.webp',
    ];

    // ── Install: Pre-cache the app shell ──
    self.addEventListener('install', (event) => {
        event.waitUntil(
            caches.open(CACHE_NAME).then((cache) => cache.addAll(APP_SHELL))
        );
        self.skipWaiting();
    });

    // ── Activate: Clean up old caches ──
    self.addEventListener('activate', (event) => {
        event.waitUntil(
            caches.keys().then((keys) =>
                Promise.all(
                    keys
                        .filter((key) => key !== CACHE_NAME)
                        .map((key) => caches.delete(key))
                )
            )
        );
        self.clients.claim();
    });

    // ── Fetch: cache-first for heavy 3D/vendor assets; network-first for shell ──
    self.addEventListener('fetch', (event) => {
        if (event.request.method !== 'GET') return;
        const url = new URL(event.request.url);
        if (url.origin !== self.location.origin) return;
        const accept = event.request.headers.get('accept') || '';
        if (accept.includes('text/event-stream')) return;
        if (BYPASS_PREFIXES.some((p) => url.pathname.startsWith(p))) return;

        if (IMMUTABLE_STATIC_PREFIXES.some((p) => url.pathname.startsWith(p))) {
            event.respondWith(
                caches.open(CACHE_NAME).then((cache) =>
                    cache.match(event.request).then((cached) => {
                        if (cached) return cached;
                        return fetch(event.request).then((response) => {
                            if (response && response.ok) {
                                cache.put(event.request, response.clone());
                            }
                            return response;
                        });
                    })
                )
            );
            return;
        }

        event.respondWith(
            fetch(event.request)
                .then((response) => {
                    if (response && response.ok) {
                        const clone = response.clone();
                        caches.open(CACHE_NAME).then((cache) => cache.put(event.request, clone));
                    }
                    return response;
                })
                .catch(() =>
                    caches.match(event.request).then(
                        (cached) => cached || caches.match('/')
                    )
                )
        );
    });
}
