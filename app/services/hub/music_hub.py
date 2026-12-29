"""Full Music Player Hub connector (`apps/media/music-player` on `:8002`).

Provides local-first library search, saved playlists, favorites (including
Wallgarden-synced YouTube music likes), listening history, smart mixes
(`morning-mix`, `late-night`, `flow-state`, `rediscovery`, `discovery-weekly`,
`youtube-likes`), and optional auth/stream-ticket minting when `music-player`
has `AUTH_ENABLED=true`.
"""
from __future__ import annotations

import logging
import os
import time
from typing import Any, Dict, List, Optional, Tuple

import httpx

from app.intent_lexicon import VALID_SMART_MIXES

logger = logging.getLogger("html_notes.hub.music")

_CATALOG_TTL_S = 60.0


def _first_str(raw: Dict[str, Any], *keys: str, default: str = "") -> str:
    for k in keys:
        val = raw.get(k)
        if val:
            return str(val).strip()
    return default


def _build_youtube_track(raw: Dict[str, Any], tid: str) -> Dict[str, Any]:
    return {
        "id": tid,
        "path": tid,
        "title": _first_str(raw, "title", default=tid),
        "artist": _first_str(raw, "artist", "uploader", default="Unknown Artist"),
        "album": _first_str(raw, "album", default="YouTube"),
        "duration": float(raw.get("duration") or 0),
        "isYoutube": True,
        "source": "youtube",
    }


def _build_local_track(raw: Dict[str, Any], path: str) -> Dict[str, Any]:
    return {
        "id": path,
        "path": path,
        "title": _first_str(raw, "title", "filename", default=os.path.basename(path)),
        "artist": _first_str(raw, "artist", default="Unknown Artist"),
        "album": _first_str(raw, "album"),
        "genre": _first_str(raw, "genre"),
        "duration": float(raw.get("duration") or 0),
        "rating": raw.get("rating"),
        "isYoutube": False,
        "source": "local",
    }


def normalize_track(raw: Dict[str, Any], *, default_source: str = "local") -> Optional[Dict[str, Any]]:
    """Convert any music-player track/favorite/smart-mix row into Walkman queue shape."""
    if not isinstance(raw, dict):
        return None
    path = _first_str(raw, "path", "track_id")
    yt_id = _first_str(raw, "youtube_id", "video_id")
    source = _first_str(raw, "source", default=default_source).lower()
    if not yt_id and path.startswith("youtube://"):
        yt_id = path[len("youtube://"):]

    if yt_id or source == "youtube":
        tid = yt_id or _first_str(raw, "id", default=path)
        return _build_youtube_track(raw, tid) if tid else None
    return _build_local_track(raw, path) if path else None


def _unwrap_list(data: Any, *keys: str) -> list:
    if isinstance(data, list):
        return data
    if isinstance(data, dict):
        for k in keys:
            val = data.get(k)
            if isinstance(val, list):
                return val
    return []


def _find_playlist(playlists: List[Dict[str, Any]], query: str) -> Optional[Dict[str, Any]]:
    q = (query or "").strip().lower()
    if not q:
        return None
    for pl in playlists:
        if str(pl.get("id")) == q or str(pl.get("name") or "").strip().lower() == q:
            return pl
    for pl in playlists:
        if q in str(pl.get("name") or "").strip().lower():
            return pl
    return None


def _score_tracks(tracks: List[Dict[str, Any]], q: str, tokens: List[str]) -> List[Tuple[int, Dict[str, Any]]]:
    scored: List[Tuple[int, Dict[str, Any]]] = []
    for t in tracks:
        hay = f"{t.get('artist', '')} {t.get('title', '')} {t.get('album', '')} {t.get('genre', '')}".lower()
        if q in hay:
            scored.append((100, t))
        else:
            matched = sum(1 for tok in tokens if tok in hay)
            if matched == len(tokens):
                scored.append((int((matched / len(tokens)) * 80), t))
    scored.sort(key=lambda x: x[0], reverse=True)
    return scored


def _merge_scored_tracks(
    primary: List[Tuple[int, Dict[str, Any]]],
    secondary: List[Tuple[int, Dict[str, Any]]],
    limit: int,
) -> List[Dict[str, Any]]:
    merged: List[Dict[str, Any]] = []
    seen: set[str] = set()
    for _, t in [*primary[:limit], *secondary[:limit]]:
        if t["id"] not in seen:
            seen.add(t["id"])
            merged.append(t)
    return merged[:limit]


from app.services.hub.base import BaseHubClient


class MusicHub(BaseHubClient):
    """Client for `music-player:8002` local library, playlists, favorites, and smart mixes."""

    def __init__(self, base_url: Optional[str] = None) -> None:
        super().__init__(
            "music-player",
            base_url,
            config_attr="MUSIC_PLAYER_URL",
            env_var="MUSIC_PLAYER_URL",
            default_url="http://10.0.0.16:8002",
        )
        self._auth_enabled: Optional[bool] = None
        self._auth_checked_at: float = 0.0
        self._bearer_token: str = ""
        self._tracks_cache: Optional[Tuple[float, List[Dict[str, Any]]]] = None
        self._favorites_cache: Optional[Tuple[float, List[Dict[str, Any]]]] = None

    def invalidate_cache(self) -> None:
        self._tracks_cache = None
        self._favorites_cache = None

    async def _probe_auth_enabled(self) -> bool:
        now = time.time()
        if self._auth_enabled is not None and (now - self._auth_checked_at) <= 300:
            return self._auth_enabled
        enabled = False
        try:
            async with httpx.AsyncClient(timeout=3.0) as client:
                r = await client.get(f"{self.base_url}/api/auth/status")
                if r.status_code == 200:
                    enabled = bool((r.json() or {}).get("auth_enabled"))
                else:
                    logger.warning("music-player /api/auth/status -> HTTP %s", r.status_code)
        except Exception as e:
            logger.warning("music-player /api/auth/status probe failed: %s", e)
        self._auth_enabled = enabled
        self._auth_checked_at = now
        return enabled

    async def _acquire_bearer_token(self) -> str:
        from app import config as _cfg

        tok = (getattr(_cfg, "MUSIC_PLAYER_API_TOKEN", "") or os.getenv("MUSIC_PLAYER_API_TOKEN", "")).strip()
        if tok:
            return tok
        pw = (getattr(_cfg, "MUSIC_PLAYER_PASSWORD", "") or os.getenv("MUSIC_PLAYER_PASSWORD", "")).strip()
        if not pw:
            return ""
        try:
            async with httpx.AsyncClient(timeout=5.0) as client:
                r = await client.post(f"{self.base_url}/api/auth/login", json={"password": pw})
                if r.status_code == 200:
                    return str((r.json() or {}).get("access_token") or "")
                logger.warning("music-player login -> HTTP %s", r.status_code)
        except Exception as e:
            logger.warning("music-player login failed: %s", e)
        return ""

    async def _auth_headers(self, *, force_refresh: bool = False) -> Dict[str, str]:
        """Return Bearer headers if `music-player` has `auth_enabled=true`."""
        if not await self._probe_auth_enabled():
            return {}
        if force_refresh:
            self._bearer_token = ""
        if not self._bearer_token:
            self._bearer_token = await self._acquire_bearer_token()
        return {"Authorization": f"Bearer {self._bearer_token}"} if self._bearer_token else {}

    async def mint_stream_ticket(self, resource: str) -> Dict[str, Any]:
        """Mint a 60s HMAC stream ticket when `music-player` auth is enabled (no-op when keyless)."""
        headers = await self._auth_headers()
        if not self._auth_enabled:
            return {"auth_enabled": False, "ticket": ""}
        try:
            async with httpx.AsyncClient(timeout=5.0) as client:
                r = await client.get(
                    f"{self.base_url}/api/auth/stream-ticket",
                    params={"resource": resource},
                    headers=headers,
                )
                if r.status_code in (401, 403):
                    headers = await self._auth_headers(force_refresh=True)
                    r = await client.get(
                        f"{self.base_url}/api/auth/stream-ticket",
                        params={"resource": resource},
                        headers=headers,
                    )
                if r.status_code == 200:
                    return {"auth_enabled": True, "ticket": str((r.json() or {}).get("ticket") or "")}
                logger.warning("music-player stream-ticket -> HTTP %s", r.status_code)
        except Exception as e:
            logger.warning("music-player stream-ticket mint failed: %s", e)
        return {"auth_enabled": bool(self._auth_enabled), "ticket": ""}

    async def _get_json(self, path: str, *, params: Optional[Dict[str, Any]] = None, timeout: float = 8.0) -> Optional[Any]:
        headers = await self._auth_headers()
        try:
            async with httpx.AsyncClient(timeout=httpx.Timeout(timeout, connect=3.0)) as client:
                resp = await client.get(f"{self.base_url}{path}", params=params, headers=headers)
                if resp.status_code in (401, 403) and self._auth_enabled:
                    logger.warning("music-player GET %s -> HTTP %s; refreshing bearer token", path, resp.status_code)
                    headers = await self._auth_headers(force_refresh=True)
                    resp = await client.get(f"{self.base_url}{path}", params=params, headers=headers)
                if resp.status_code == 200:
                    return resp.json()
                logger.warning("music-player GET %s -> HTTP %s", path, resp.status_code)
        except Exception as e:
            logger.debug("music-player GET %s failed: %s", path, e)
        return None

    async def radio_empty(self, genre: str) -> bool:
        """Only an explicit empty discovery result rules out the radio fallback."""
        try:
            headers = await self._auth_headers()
            async with httpx.AsyncClient(timeout=4.0) as client:
                response = await client.post(f"{self.base_url}/api/radio/genre",
                                             params={"genre": genre}, headers=headers)
                if response.status_code == 200:
                    data = response.json()
                    return isinstance(data, dict) and data.get("artists") == []
        except (httpx.HTTPError, ValueError):
            pass
        return False

    async def get_local_tracks(self, *, force: bool = False) -> List[Dict[str, Any]]:
        now = time.time()
        if not force and self._tracks_cache and (now - self._tracks_cache[0]) < _CATALOG_TTL_S:
            return self._tracks_cache[1]
        raw = await self._get_json("/api/tracks", timeout=12.0)
        if raw is None:
            return self._tracks_cache[1] if self._tracks_cache else []
        raw_list = _unwrap_list(raw, "tracks")
        tracks = [t for t in (normalize_track(r, default_source="local") for r in raw_list) if t]
        self._tracks_cache = (now, tracks)
        return tracks

    async def get_favorites(self, *, limit: int = 50, force: bool = False) -> List[Dict[str, Any]]:
        now = time.time()
        if not force and self._favorites_cache and (now - self._favorites_cache[0]) < _CATALOG_TTL_S:
            return self._favorites_cache[1][:limit]
        raw = await self._get_json("/api/favorites", timeout=8.0)
        if raw is None:
            return self._favorites_cache[1][:limit] if self._favorites_cache else []
        raw_list = _unwrap_list(raw, "favorites")
        favs = [t for t in (normalize_track(r, default_source="local") for r in raw_list) if t]
        self._favorites_cache = (now, favs)
        return favs[:limit]

    async def list_playlists(self) -> List[Dict[str, Any]]:
        return _unwrap_list(await self._get_json("/api/playlists", timeout=6.0), "playlists")

    async def get_playlist_tracks(self, playlist_id_or_name: str) -> Dict[str, Any]:
        playlists = await self.list_playlists()
        match = _find_playlist(playlists, playlist_id_or_name)
        if match is None:
            return {
                "is_error": True,
                "error": f"Playlist '{playlist_id_or_name}' not found.",
                "available": [p.get("name") for p in playlists],
            }
        pid = match["id"]
        raw_list = _unwrap_list(await self._get_json(f"/api/playlists/{pid}/tracks", timeout=8.0), "tracks")
        tracks = [t for t in (normalize_track(r, default_source="local") for r in raw_list) if t]
        return {"id": pid, "name": match.get("name"), "tracks": tracks, "count": len(tracks)}

    async def get_smart_mix(self, mix_type: str, *, limit: int = 30) -> Dict[str, Any]:
        key = (mix_type or "").strip().lower().replace("_", "-").replace(" ", "-")
        if key not in VALID_SMART_MIXES:
            return {"is_error": True, "error": f"Unknown smart mix '{mix_type}'. Valid: {', '.join(VALID_SMART_MIXES)}"}
        raw_list = _unwrap_list(await self._get_json(f"/api/music/history/smart/{key}", timeout=12.0), "tracks")
        tracks = [t for t in (normalize_track(r, default_source="local") for r in raw_list) if t][:limit]
        return {"mix_type": key, "tracks": tracks, "count": len(tracks)}

    async def get_history(self, *, kind: str = "recent", limit: int = 20) -> Dict[str, Any]:
        endpoint = "/api/music/history/popular" if kind == "popular" else "/api/music/history/recent"
        items = _unwrap_list(await self._get_json(endpoint, params={"limit": limit}, timeout=6.0), "items", "tracks")
        return {"kind": kind, "items": items[:limit], "count": len(items[:limit])}

    async def browse_library(self, *, section: str = "summary", limit: int = 25) -> Dict[str, Any]:
        sec = (section or "summary").strip().lower()
        out: Dict[str, Any] = {"source": "music_player"}
        if sec in ("summary", "playlists"):
            out["playlists"] = (await self.list_playlists())[:limit]
        if sec in ("summary", "favorites"):
            favs = await self.get_favorites(limit=limit)
            out["favorites_sample"] = favs[:limit]
            out["favorites_count"] = len(self._favorites_cache[1]) if self._favorites_cache else len(favs)
        if sec in ("summary", "artists"):
            out["artists"] = _unwrap_list(await self._get_json("/api/artists", timeout=8.0), "artists")[:limit]
        if sec in ("summary", "genres"):
            out["genres"] = _unwrap_list(await self._get_json("/api/genres", timeout=6.0), "genres")[:limit]
        if sec in ("summary", "history"):
            out["recent_history"] = (await self.get_history(kind="recent", limit=min(limit, 15))).get("items", [])
        if sec == "smart_mixes":
            out["smart_mixes"] = list(VALID_SMART_MIXES)
        return out

    async def search_local_and_favorites(self, query: str, *, limit: int = 25) -> Dict[str, Any]:
        """Search user's local NAS library and favorites FIRST before falling back to YouTube mix."""
        q = (query or "").strip().lower()
        if not q:
            return {"query": "", "local_matches": [], "favorite_matches": [], "playlist_matches": [], "total_matches": 0}

        tokens = [tok for tok in q.split() if len(tok) >= 2] or [q]
        local_scored = _score_tracks(await self.get_local_tracks(), q, tokens)
        fav_scored = _score_tracks(await self.get_favorites(limit=500), q, tokens)
        playlists = await self.list_playlists()
        merged = _merge_scored_tracks(local_scored, fav_scored, limit)
        pl_matches = [p for p in playlists if q in str(p.get("name") or "").lower()]

        return {
            "source": "music_player",
            "query": query,
            "tracks": merged,
            "local_count": len(local_scored),
            "favorite_count": len(fav_scored),
            "playlist_matches": pl_matches[:5],
            "total_matches": len(merged),
        }


music_hub = MusicHub()
