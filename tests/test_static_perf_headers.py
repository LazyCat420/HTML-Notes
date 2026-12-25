from fastapi.testclient import TestClient

from app.main import app


client = TestClient(app)


def test_retired_3d_assets_are_gone():
    for path in (
        "/static/vendor/model-viewer.min.js",
        "/static/vendor/studio.hdr",
        "/static/walkman/poster.webp",
        "/static/crt/poster.webp",
        "/static/walkman/models/player-body-v3-lite.glb",
    ):
        res = client.get(path)
        assert res.status_code == 404, f"retired asset {path} should be gone, got {res.status_code}"


def test_active_static_assets_serve_with_cache_control():
    for path in (
        "/static/icons/icon-192.png",
        "/static/walkman/player.html?v=5",
        "/static/crt/player.html?v=4",
        "/static/js/widgets.js",
    ):
        res = client.get(path)
        assert res.status_code == 200, f"expected 200 for {path}, got {res.status_code}"
        cc = res.headers.get("cache-control", "")
        assert "public" in cc, f"unexpected Cache-Control for {path}: {cc!r}"
    # ?v= fingerprinted cards get the long cache TTL.
    res = client.get("/static/walkman/player.html?v=5")
    assert "max-age=86400" in res.headers.get("cache-control", "")
    # The mounted /icons/ prefix is long-lived; static/icons is short-lived.
    res = client.get("/icons/icon-192.png")
    assert res.status_code == 200 and "max-age=86400" in res.headers.get("cache-control", "")
    res = client.get("/static/icons/icon-192.png")
    assert res.status_code == 200 and "max-age=300" in res.headers.get("cache-control", "")


def test_static_js_is_gzip_compressed_when_accepted():
    res = client.get("/static/js/widgets.js", headers={"Accept-Encoding": "gzip"})
    assert res.status_code == 200
    assert res.headers.get("content-encoding") == "gzip"
    assert "accept-encoding" in res.headers.get("vary", "").lower()
    assert len(res.content) > 1000


def test_binary_images_skip_gzip_overhead():
    res = client.get("/static/icons/icon-192.png", headers={"Accept-Encoding": "gzip"})
    assert res.status_code == 200
    assert res.headers.get("content-encoding") is None


def test_sse_accept_header_bypasses_gzip():
    # Any request carrying Accept: text/event-stream must bypass SafeGZipMiddleware
    res = client.get("/static/index.js", headers={"Accept-Encoding": "gzip", "Accept": "text/event-stream"})
    assert res.status_code == 200
    assert res.headers.get("content-encoding") is None


def test_sw_app_shell_urls_return_200():
    import pathlib, re

    sw = (pathlib.Path(__file__).resolve().parent.parent / "app" / "static" / "sw.js").read_text()
    m = re.search(r"APP_SHELL\s*=\s*\[([^\]]+)\]", sw)
    assert m, "APP_SHELL array missing from sw.js"
    urls = re.findall(r"['\"]([^'\"]+)['\"]", m.group(1))
    assert urls, "APP_SHELL is empty"
    for url in urls:
        res = client.get(url)
        assert res.status_code == 200, f"SW APP_SHELL URL {url!r} returned {res.status_code}"
