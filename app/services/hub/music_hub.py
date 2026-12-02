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

logger = logging.getLogger("html_notes.hub.music")

VALID_SMART_MIXES = (
    "morning-mix",
    "late-night",
    "flow-state",
    "rediscovery",
    "discovery-weekly",
    "youtube-likes",
)

_CATALOG_TTL_S = 60.0


def normalize_track(raw: Dict[str, Any], *, default_source: str = "local") -> Optional[Dict[str, Any]]:
    """Convert any music-player track/favorite/smart-mix row into Walkman queue shape."""
    if not isinstance(raw, dict):
        return None

    path = str(raw.get("path") or raw.get("track_id") or "").strip()
    yt_id = str(raw.get("youtube_id") or raw.get("video_id") or "").strip()
    source = str(raw.get("source") or default_source).strip().lower()

    if not yt_id and path.startswith("youtube://"):
        yt_id = path[len("youtube://"):]

    is_youtube = bool(yt_id) or source == "youtube"
    if is_youtube:
        tid = yt_id or str(raw.get("id") or path)
        if not tid:
            return None
        return {
            "id": tid,
            "path": tid,
            "title": str(raw.get("title") or tid).strip(),
            "artist": str(raw.get("artist") or raw.get("uploader") or "Unknown Artist").strip(),
            "album": str(raw.get("album") or "YouTube").strip(),
            "duration": float(raw.get("duration") or 0),
            "isYoutube": True,
            "source": "youtube",
        }

    if not path:
        return None
    return {
        "id": path,
        "path": path,
        "title": str(raw.get("title") or raw.get("filename") or os.path.basename(path)).strip(),
        "artist": str(raw.get("artist") or "Unknown Artist").strip(),
        "album": str(raw.get("album") or "").strip(),
        "genre": str(raw.get("genre") or "").strip(),
        "duration": float(raw.get("duration") or 0),
        "rating": raw.get("rating"),
        "isYoutube": False,
        "source": "local",
    }


class MusicHub:
    """Client for `music-player:8002` local library, playlists, favorites, and smart mixes."""

    def __init__(self, base_url: Optional[str] = None) -> None:
        from app import config as _cfg

        self.base_url = (
            base_url
            or getattr(_cfg, "MUSIC_PLAYER_URL", None)
            or os.getenv("MUSIC_PLAYER_URL", "http://10.0.0.16:8002")
        ).rstrip("/")
        self._auth_enabled: Optional[bool] = None
        self._auth_checked_at: float = 0.0
        self._bearer_token: str = ""
        self._tracks_cache: Optional[Tuple[float, List[Dict[str, Any]]]] = None
        self._favorites_cache: Optional[Tuple[float, List[Dict[str, Any]]]] = None

    def invalidate_cache(self) -> None:
        self._tracks_cache = None
        self._favorites_cache = None

    async def _auth_headers(self) -> Dict[str, str]:
        """Return Bearer headers if `music-player` has `auth_enabled=true`."""
        from app import config as _cfg

        now = time.time()
        if self._auth_enabled is None or (now - self._auth_checked_at) > 300:
            try:
                async with httpx.AsyncClient(timeout=3.0) as client:
                    r = await client.get(f"{self.base_url}/api/auth/status")
                    if r.status_code == 200:
                        self._auth_enabled = bool((r.json() or {}).get("auth_enabled"))
                        self._auth_checked_at = now
            except Exception:
                self._auth_enabled = False

        if not self._auth_enabled:
            return {}

        if not self._bearer_token:
            tok = (getattr(_cfg, "MUSIC_PLAYER_API_TOKEN", "") or os.getenv("MUSIC_PLAYER_API_TOKEN", "")).strip()
            if tok:
                self._bearer_token = tok
            else:
                pw = (getattr(_cfg, "MUSIC_PLAYER_PASSWORD", "") or os.getenv("MUSIC_PLAYER_PASSWORD", "")).strip()
                if pw:
                    try:
                        async with httpx.AsyncClient(timeout=5.0) as client:
                            r = await client.post(f"{self.base_url}/api/auth/login", json={"password": pw})
                            if r.status_code == 200:
                                self._bearer_token = str((r.json() or {}).get("access_token") or "")
                    except Exception as e:
                        logger.warning("music-player login failed: %s", e)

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
                if r.status_code == 200:
                    data = r.json() or {}
                    return {"auth_enabled": True, "ticket": str(data.get("ticket") or "")}
        except Exception as e:
            logger.warning("music-player stream-ticket mint failed: %s", e)
        return {"auth_enabled": bool(self._auth_enabled), "ticket": ""}

    async def _get_json(self, path: str, *, params: Optional[Dict[str, Any]] = None, timeout: float = 8.0) -> Optional[Any]:
        headers = await self._auth_headers()
        try:
            async with httpx.AsyncClient(timeout=httpx.Timeout(timeout, connect=3.0)) as client:
                resp = await client.get(f"{self.base_url}{path}", params=params, headers=headers)
                if resp.status_code == 200:
                    return resp.json()
                logger.debug("music-player GET %s -> HTTP %s", path, resp.status_code)
        except Exception as e:
            logger.debug("music-player GET %s failed: %s", path, e)
        return None

    async def get_local_tracks(self, *, force: bool = False) -> List[Dict[str, Any]]:
        now = time.time()
        if not force and self._tracks_cache and (now - self._tracks_cache[0]) < _CATALOG_TTL_S:
            return self._tracks_cache[1]
        data = await self._get_json("/api/tracks", timeout=12.0)
        raw_list = data.get("tracks", []) if isinstance(data, dict) else (data if isinstance(data, list) else [])
        tracks = [t for t in (normalize_track(r, default_source="local") for r in raw_list) if t]
        self._tracks_cache = (now, tracks)
        return tracks

    async def get_favorites(self, *, limit: int = 50, force: bool = False) -> List[Dict[str, Any]]:
        now = time.time()
        if not force and self._favorites_cache and (now - self._favorites_cache[0]) < _CATALOG_TTL_S:
            return self._favorites_cache[1][:limit]
        data = await self._get_json("/api/favorites", timeout=8.0)
        raw_list = data if isinstance(data, list) else (data.get("favorites", []) if isinstance(data, dict) else [])
        favs = [t for t in (normalize_track(r, default_source="local") for r in raw_list) if t]
        self._favorites_cache = (now, favs)
        return favs[:limit]

    async def list_playlists(self) -> List[Dict[str, Any]]:
        data = await self._get_json("/api/playlists", timeout=6.0)
        return data if isinstance(data, list) else (data.get("playlists", []) if isinstance(data, dict) else [])

    async def get_playlist_tracks(self, playlist_id_or_name: str) -> Dict[str, Any]:
        playlists = await self.list_playlists()
        q = (playlist_id_or_name or "").strip().lower()
        match = None
        for pl in playlists:
            if str(pl.get("id")) == q or str(pl.get("name") or "").strip().lower() == q:
                match = pl
                break
        if match is None:
            for pl in playlists:
                if q and q in str(pl.get("name") or "").strip().lower():
                    match = pl
                    break
        if match is None:
            return {"is_error": True, "error": f"Playlist '{playlist_id_or_name}' not found.", "available": [p.get("name") for p in playlists]}
        pid = match["id"]
        data = await self._get_json(f"/api/playlists/{pid}/tracks", timeout=8.0)
        raw_list = data if isinstance(data, list) else (data.get("tracks", []) if isinstance(data, dict) else [])
        tracks = [t for t in (normalize_track(r, default_source="local") for r in raw_list) if t]
        return {"id": pid, "name": match.get("name"), "tracks": tracks, "count": len(tracks)}

    async def get_smart_mix(self, mix_type: str, *, limit: int = 30) -> Dict[str, Any]:
        key = (mix_type or "").strip().lower().replace("_", "-").replace(" ", "-")
        if key not in VALID_SMART_MIXES:
            return {"is_error": True, "error": f"Unknown smart mix '{mix_type}'. Valid: {', '.join(VALID_SMART_MIXES)}"}
        data = await self._get_json(f"/api/music/history/smart/{key}", timeout=12.0)
        raw_list = data if isinstance(data, list) else (data.get("tracks", []) if isinstance(data, dict) else [])
        tracks = [t for t in (normalize_track(r, default_source="local") for r in raw_list) if t][:limit]
        return {"mix_type": key, "tracks": tracks, "count": len(tracks)}

    async def get_history(self, *, kind: str = "recent", limit: int = 20) -> Dict[str, Any]:
        endpoint = "/api/music/history/popular" if kind == "popular" else "/api/music/history/recent"
        data = await self._get_json(endpoint, params={"limit": limit}, timeout=6.0)
        items = data if isinstance(data, list) else (data.get("items") or data.get("tracks") or [] if isinstance(data, dict) else [])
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
            artists = await self._get_json("/api/artists", timeout=8.0)
            if isinstance(artists, dict):
                artists = artists.get("artists", [])
            out["artists"] = (artists or [])[:limit]
        if sec in ("summary", "genres"):
            genres = await self._get_json("/api/genres", timeout=6.0)
            if isinstance(genres, dict):
                genres = genres.get("genres", [])
            out["genres"] = (genres or [])[:limit]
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
        local_tracks = await self.get_local_tracks()
        favorites = await self.get_favorites(limit=500)
        playlists = await self.list_playlists()

        def _score(t: Dict[str, Any]) -> int:
            hay = f"{t.get('artist', '')} {t.get('title', '')} {t.get('album', '')} {t.get('genre', '')}".lower()
            if q in hay:
                return 100
            matched = sum(1 for tok in tokens if tok in hay)
            return int((matched / len(tokens)) * 80) if matched == len(tokens) else 0

        fav_scored = [(s, t) for t in favorites if (s := _score(t)) > 0]
        fav_scored.sort(key=lambda x: x[0], reverse=True)
        local_scored = [(s, t) for t in local_tracks if (s := _score(t)) > 0]
        local_scored.sort(key=lambda x: x[0], reverse=True)

        # Merge favorites + local tracks deduped by id, preferring local files when same title+artist
        merged: List[Dict[str, Any]] = []
        seen_ids = set()
        for _, t in local_scored[:limit]:
            if t["id"] not in seen_ids:
                seen_ids.add(t["id"])
                merged.append(t)
        for _, t in fav_scored[:limit]:
            if t["id"] not in seen_ids:
                seen_ids.add(t["id"])
                merged.append(t)

        pl_matches = [
            p for p in playlists
            if q in str(p.get("name") or "").lower()
        ]

        return {
            "source": "music_player",
            "query": query,
            "tracks": merged[:limit],
            "local_count": len(local_scored),
            "favorite_count": len(fav_scored),
            "playlist_matches": pl_matches[:5],
            "total_matches": len(merged),
        }


music_hub = MusicHub()
