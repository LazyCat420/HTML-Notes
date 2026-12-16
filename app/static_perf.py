"""Static asset compression and HTTP Cache-Control helpers for html-notes."""

from fastapi.staticfiles import StaticFiles
from starlette.middleware.gzip import GZipMiddleware

_GZIP_SKIP_PREFIXES = ("/session/message", "/api/youtube/mix/")
_GZIP_SKIP_SUFFIXES = (
    ".webp", ".png", ".jpg", ".jpeg", ".gif", ".woff2", ".mp3", ".mp4", ".webm",
)
_LONG_CACHE_PREFIXES = (
    "/static/vendor/",
    "/static/lib/",
    "/static/walkman/models/",
    "/static/crt/models/",
    "/static/walkman/poster.webp",
    "/static/crt/poster.webp",
    "/icons/",
)


class SafeGZipMiddleware:
    """Apply GZip compression while never wrapping SSE or pre-compressed binary media.

    Starlette's GZipMiddleware buffers StreamingResponse chunks, which breaks
    real-time SSE delivery. Bypassing SSE paths / Accept: text/event-stream
    and pre-compressed image/media suffixes keeps static JS/CSS/HDR/HTML ~3-4x
    smaller without affecting streaming endpoints.
    """

    def __init__(self, asgi_app, minimum_size: int = 1024):
        self._raw_app = asgi_app
        self._gzip_app = GZipMiddleware(asgi_app, minimum_size=minimum_size)

    async def __call__(self, scope, receive, send):
        if scope.get("type") != "http":
            await self._raw_app(scope, receive, send)
            return
        path = (scope.get("path") or "").lower()
        if path.startswith(_GZIP_SKIP_PREFIXES) or path.endswith(_GZIP_SKIP_SUFFIXES):
            await self._raw_app(scope, receive, send)
            return
        for k, v in scope.get("headers") or ():
            if k.lower() == b"accept" and b"text/event-stream" in v.lower():
                await self._raw_app(scope, receive, send)
                return
        await self._gzip_app(scope, receive, send)


class CachedStaticFiles(StaticFiles):
    """StaticFiles mount with sensible Cache-Control headers.

    Immutable 3D models, shared vendor bundles, posters, and ?v= fingerprinted
    assets cache for 24h (+7d stale-while-revalidate) so simultaneous Walkman
    and CRT iframes share one cached copy instead of re-fetching megabytes.
    """

    async def get_response(self, path: str, scope):
        response = await super().get_response(path, scope)
        if response.status_code == 200 and "cache-control" not in response.headers:
            req_path = (scope.get("path") or "").lower()
            query = (scope.get("query_string") or b"").decode("latin1")
            if req_path.startswith(_LONG_CACHE_PREFIXES) or "v=" in query:
                response.headers["Cache-Control"] = "public, max-age=86400, stale-while-revalidate=604800"
            else:
                response.headers["Cache-Control"] = "public, max-age=300, must-revalidate"
        return response
