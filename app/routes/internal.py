"""Standalone widget iframe routes (map, traffic tiles, custom sandbox, reader embed) & user memory."""
from fastapi import APIRouter, Request, HTTPException, Response
import sys
import app.main as main

sys.modules[__name__].__dict__.update(main.__dict__)

router = APIRouter()


@router.get("/widgets/map", include_in_schema=False)
async def widget_map(d: str = ""):
    """Standalone Leaflet page for the map widget's <iframe>."""
    payload = {"center": {"lat": 39.5, "lon": -98.35}, "zoom": 4, "markers": []}
    if d:
        try:
            raw = _base64.urlsafe_b64decode(d.encode("ascii"))
            payload = map_payload(json.loads(raw))
        except Exception as e:
            logger.warning(f"/widgets/map bad payload: {e}")
    tiles_url = ""
    if payload.get("traffic") and await _fetch_secret("TOMTOM_API_KEY"):
        tiles_url = "/widgets/map/traffic/{z}/{x}/{y}.png"
    return HTMLResponse(
        map_document_html(payload, traffic_tiles_url=tiles_url),
        headers={"Cache-Control": "public, max-age=3600"},
    )


@router.get("/widgets/custom/{widget_id}", include_in_schema=False)
async def widget_custom(widget_id: str):
    """Sandboxed iframe document behind a `custom` widget."""
    from app.widgets.factory import custom_document_html

    raw = database.get_widget_state(f"custom:{widget_id}")
    if not raw:
        raise HTTPException(status_code=404, detail="no such custom widget")
    try:
        cfg = json.loads(raw)
    except Exception:
        raise HTTPException(status_code=404, detail="corrupt custom widget")
    return HTMLResponse(
        custom_document_html(widget_id, cfg),
        headers={
            "Cache-Control": "no-store",
            "Content-Security-Policy": "sandbox allow-scripts",
            "X-Content-Type-Options": "nosniff",
        },
    )


@router.get("/widgets/map/traffic/{z}/{x}/{y}.png", include_in_schema=False)
async def widget_traffic_tile(z: int, x: int, y: int):
    """Server-side proxy for TomTom traffic-flow tiles."""
    key = await _fetch_secret("TOMTOM_API_KEY")
    if not key:
        if _tomtom_last_status.get("_") != -1:
            _tomtom_last_status["_"] = -1
            logger.warning("[TRAFFIC] no TOMTOM_API_KEY — serving blank tiles")
        return Response(content=_BLANK_PNG, media_type="image/png", headers={"Cache-Control": "no-store"})
    url = (
        f"https://api.tomtom.com/traffic/map/4/tile/flow/relative0-dark/"
        f"{z}/{x}/{y}.png?key={urllib.parse.quote(key)}&tileSize=256"
    )
    try:
        async with httpx.AsyncClient(timeout=8.0) as c:
            r = await c.get(url)
        if _tomtom_last_status.get("_") != r.status_code:
            _tomtom_last_status["_"] = r.status_code
            if r.status_code == 200:
                logger.info("[TRAFFIC] TomTom tiles OK (200)")
            else:
                logger.warning(f"[TRAFFIC] TomTom returned {r.status_code} ({r.text[:160]!r})")
        if r.status_code == 200 and r.headers.get("content-type", "").startswith("image"):
            return Response(
                content=r.content,
                media_type="image/png",
                headers={"Cache-Control": "public, max-age=120"},
            )
    except Exception as e:
        if _tomtom_last_status.get("_") != -2:
            _tomtom_last_status["_"] = -2
            logger.warning(f"[TRAFFIC] TomTom tile fetch failed: {e}")
    return Response(content=_BLANK_PNG, media_type="image/png", headers={"Cache-Control": "no-store"})


@router.get("/widgets/embed", include_in_schema=False)
async def widget_embed(u: str = ""):
    """Same-origin reader view for the App Window iframe."""
    url = urllib.parse.unquote(u or "").strip()
    if not re.match(r"^https?://", url):
        body = "<p class='muted'>No valid URL was provided.</p>"
    else:
        try:
            page = await read_web_page(url, max_chars=12000)
        except Exception as e:
            logger.warning(f"/widgets/embed fetch failed for {url!r}: {e}")
            page = {"is_error": True}
        if page.get("is_error"):
            body = (
                "<p class='muted'>Couldn't load this page in the reader.</p>"
                f"<p><a href='{esc(url)}' target='_blank' rel='noopener'>Open it in a new tab ↗</a></p>"
            )
        else:
            body = (
                f"<div class='src'><a href='{esc(url)}' target='_blank' rel='noopener'>"
                f"{esc(_host_of(url))} ↗</a></div>"
                + _render_markdown(page.get("content") or "")
            )
    doc = f"""<!doctype html><html><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<style>
  :root {{ color-scheme: dark; }}
  body {{ margin:0; padding:20px 24px; background:#0b1020; color:#e6e9f2;
    font:15px/1.65 -apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,sans-serif; }}
  a {{ color:#a78bfa; }} .muted {{ color:#94a3b8; }}
  .src {{ font-size:12px; margin-bottom:14px; opacity:.8; }}
  img {{ max-width:100%; height:auto; border-radius:8px; }}
  h1,h2,h3 {{ line-height:1.25; }} hr {{ border:none; border-top:1px solid rgba(255,255,255,.1); }}
  pre {{ overflow:auto; background:#111827; padding:12px; border-radius:8px; }}
  code {{ background:#111827; padding:2px 5px; border-radius:4px; }}
</style></head><body>{body}</body></html>"""
    return HTMLResponse(doc, headers={"Cache-Control": "public, max-age=600"})


def _require_hn_client_request(request: Request = None) -> None:
    """Reject cross-origin / null-origin / direct form calls against /user/memory."""
    if request is None:
        return
    origin = (request.headers.get("origin") or "").strip().lower()
    if origin == "null" or request.headers.get("x-hn-client") != "1":
        raise HTTPException(status_code=403, detail="forbidden")


@router.get("/user/memory", include_in_schema=False)
async def get_user_memory(request: Request = None):
    """Persistent user profile remembered across sessions."""
    _require_hn_client_request(request)
    return database.get_user_facts()


@router.delete("/user/memory", include_in_schema=False)
async def forget_user(request: Request = None):
    """Wipe persistent user profile."""
    _require_hn_client_request(request)
    try:
        n = database.wipe_user_facts()
        return {"ok": True, "forgotten": n}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))
