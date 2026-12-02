"""Bidirectional YouTube Wallgarden Hub connector.

Connects `html-notes` directly to `youtube-wallgarden` (`:8007`) over LAN HTTP:
- READ: `/sync/global` (ratings/likes/dislikes, queue, playlists, watched,
  avoided, blocked_channels, mined topics, taste profile) and
  `/sync/brain/recommendations` (PPR-scored personalized topics).
- FILTER: Automatically strips Wallgarden blocked channels, avoided videos, and
  disliked videos (`r <= -5`) from EVERY YouTube search & discovery call.
- DISCOVER: Uses Wallgarden queue, taste profile, brain topics, and
  `/api/wallgarden/similar` to surface concrete playable video IDs for vague asks.
- WRITE: Proxies like/dislike/watched/queue/block-channel updates back to
  `PUT :8007/sync/global` (LWW merge semantics) and invalidates local read cache.
"""
from __future__ import annotations

import logging
import os
import re
import time
from typing import Any, Dict, List, Optional, Set

import httpx

logger = logging.getLogger("html_notes.hub.wallgarden")

_STATE_CACHE_TTL_S = 30.0


def _norm_channel(name: str) -> str:
    return re.sub(r"[^a-z0-9]", "", (name or "").lower())


class WallgardenHub:
    """Read/write hub connector for `youtube-wallgarden` (`:8007`)."""

    def __init__(self, base_url: Optional[str] = None, scraper_url: Optional[str] = None) -> None:
        from app import config as _cfg

        self.base_url = (
            base_url
            or getattr(_cfg, "WALLGARDEN_URL", None)
            or os.getenv("WALLGARDEN_URL", "http://10.0.0.16:8007")
        ).rstrip("/")
        self.scraper_url = (
            scraper_url
            or getattr(_cfg, "SCRAPER_SERVICE_URL", None)
            or os.getenv("SCRAPER_SERVICE_URL", "http://10.0.0.16:8001")
        ).rstrip("/")
        self._state_cache: Optional[Dict[str, Any]] = None
        self._state_fetched_at: float = 0.0

    def invalidate_cache(self) -> None:
        self._state_cache = None
        self._state_fetched_at = 0.0

    async def get_state(self, *, force: bool = False) -> Dict[str, Any]:
        """Fetch `GET /sync/global` fields dict with 30s TTL cache. Fails open to {}."""
        now = time.time()
        if not force and self._state_cache is not None and (now - self._state_fetched_at) < _STATE_CACHE_TTL_S:
            return self._state_cache
        try:
            async with httpx.AsyncClient(timeout=httpx.Timeout(6.0, connect=2.5)) as client:
                resp = await client.get(f"{self.base_url}/sync/global")
                if resp.status_code == 200:
                    payload = resp.json() or {}
                    fields = payload.get("fields") if isinstance(payload.get("fields"), dict) else payload
                    self._state_cache = fields
                    self._state_fetched_at = now
                    return fields
        except Exception as e:
            logger.debug("Wallgarden /sync/global read failed: %s", e)
        return self._state_cache or {}

    async def get_brain_recommendations(self, n: int = 15) -> Dict[str, Any]:
        """Fetch PPR-scored personalized topics from `/sync/brain/recommendations`."""
        try:
            async with httpx.AsyncClient(timeout=httpx.Timeout(6.0, connect=2.5)) as client:
                resp = await client.get(f"{self.base_url}/sync/brain/recommendations", params={"n": n})
                if resp.status_code == 200:
                    return resp.json() or {}
        except Exception as e:
            logger.debug("Wallgarden /sync/brain/recommendations failed: %s", e)
        return {}

    async def get_filter_sets(self) -> Dict[str, Set[str]]:
        """Extract active blocked channel IDs/names, avoided/disliked video IDs, and watched IDs."""
        fields = await self.get_state()
        blocked_ids: Set[str] = set()
        blocked_names: Set[str] = set()
        disliked_ids: Set[str] = set()
        watched_ids: Set[str] = set()

        for key, entry in (fields.get("blocked_channels") or {}).items():
            if not isinstance(entry, dict) or not entry.get("blocked", True):
                continue
            if entry.get("id"):
                blocked_ids.add(str(entry["id"]).strip())
            if entry.get("name"):
                blocked_names.add(_norm_channel(str(entry["name"])))
            if key:
                blocked_names.add(_norm_channel(str(key)))

        for vid, entry in (fields.get("avoided") or {}).items():
            if vid:
                disliked_ids.add(str(vid).strip())

        for vid, entry in (fields.get("ratings") or {}).items():
            if isinstance(entry, dict) and (entry.get("r") or 0) <= -5:
                disliked_ids.add(str(vid).strip())

        for vid in (fields.get("watched") or {}).keys():
            if vid:
                watched_ids.add(str(vid).strip())

        return {
            "blocked_channel_ids": blocked_ids,
            "blocked_channel_names": blocked_names,
            "disliked_video_ids": disliked_ids,
            "watched_video_ids": watched_ids,
        }

    async def filter_videos(
        self,
        videos: List[Dict[str, Any]],
        *,
        exclude_watched: bool = False,
    ) -> List[Dict[str, Any]]:
        """Filter candidate videos against Wallgarden blocked channels, avoided, dislikes, and optional watched."""
        if not videos:
            return []
        sets = await self.get_filter_sets()
        blocked_ids = sets["blocked_channel_ids"]
        blocked_names = sets["blocked_channel_names"]
        disliked_ids = sets["disliked_video_ids"]
        watched_ids = sets["watched_video_ids"]

        kept: List[Dict[str, Any]] = []
        for v in videos:
            if not isinstance(v, dict):
                continue
            vid = str(v.get("video_id") or v.get("id") or "").strip()
            ch_id = str(v.get("channel_id") or v.get("channelId") or "").strip()
            ch_name = _norm_channel(str(v.get("channel") or v.get("channelName") or ""))
            if vid and vid in disliked_ids:
                continue
            if exclude_watched and vid and vid in watched_ids:
                continue
            if ch_id and ch_id in blocked_ids:
                continue
            if ch_name and ch_name in blocked_names:
                continue
            kept.append(v)
        return kept

    async def get_library(self, *, section: str = "all", limit: int = 20) -> Dict[str, Any]:
        """Read stored Wallgarden user data: queue, playlists, likes, watched, taste profile, brain topics."""
        fields = await self.get_state()
        sec = (section or "all").strip().lower()
        out: Dict[str, Any] = {"source": "youtube_wallgarden"}

        if sec in ("all", "queue"):
            q_items = []
            for vid, entry in (fields.get("queue") or {}).items():
                if not isinstance(entry, dict) or entry.get("p") != 1:
                    continue
                v = entry.get("v") or {}
                q_items.append({
                    "video_id": vid,
                    "title": v.get("title") or vid,
                    "channel": v.get("channelName") or "",
                    "duration": v.get("duration"),
                    "thumbnail": v.get("thumbnailUrl") or f"https://i.ytimg.com/vi/{vid}/hqdefault.jpg",
                    "added_at": entry.get("t", 0),
                })
            q_items.sort(key=lambda x: x.get("added_at", 0), reverse=True)
            out["queue"] = q_items[:limit]

        if sec in ("all", "likes", "ratings"):
            likes = []
            for vid, entry in (fields.get("ratings") or {}).items():
                if not isinstance(entry, dict) or (entry.get("r") or 0) < 5:
                    continue
                v = entry.get("v") or {}
                likes.append({
                    "video_id": vid,
                    "title": v.get("title") or vid,
                    "channel": v.get("channelName") or "",
                    "duration": v.get("duration"),
                    "thumbnail": v.get("thumbnailUrl") or f"https://i.ytimg.com/vi/{vid}/hqdefault.jpg",
                    "rated_at": entry.get("t", 0),
                })
            likes.sort(key=lambda x: x.get("rated_at", 0), reverse=True)
            out["likes"] = likes[:limit]

        if sec in ("all", "playlists"):
            pls = []
            for pl_id, pl in (fields.get("playlists") or {}).items():
                if not isinstance(pl, dict) or pl.get("deleted"):
                    continue
                vids = []
                for vid, ve in (pl.get("videos") or {}).items():
                    if isinstance(ve, dict) and ve.get("p") == 1:
                        v = ve.get("v") or {}
                        vids.append({
                            "video_id": vid,
                            "title": v.get("title") or vid,
                            "channel": v.get("channelName") or "",
                            "added_at": ve.get("t", 0),
                        })
                vids.sort(key=lambda x: x.get("added_at", 0), reverse=True)
                pls.append({
                    "id": pl_id,
                    "name": pl.get("name") or pl_id,
                    "count": len(vids),
                    "videos": vids[:limit],
                })
            out["playlists"] = pls

        if sec in ("all", "profile", "taste"):
            prof = fields.get("profile") or {}
            out["taste_profile"] = {
                "text": str(prof.get("text") or "")[:1200],
                "like_count": prof.get("likeCount", 0),
                "clusters": (prof.get("clusters") or [])[:10],
            }
            brain = await self.get_brain_recommendations(n=12)
            out["brain_recommendations"] = [
                {"topic": r.get("topic"), "score": r.get("score"), "role": r.get("role")}
                for r in (brain.get("recommendations") or [])[:12]
                if isinstance(r, dict)
            ]

        if sec == "watched":
            watched = sorted(
                ((vid, ts) for vid, ts in (fields.get("watched") or {}).items()),
                key=lambda kv: kv[1] or 0,
                reverse=True,
            )
            out["watched"] = [{"video_id": vid, "watched_at": ts} for vid, ts in watched[:limit]]

        return out

    async def discover_videos(self, *, query: str = "", limit: int = 6) -> Dict[str, Any]:
        """Personalized video discovery grounded in Wallgarden taste, brain topics, and queue."""
        import app.main as main

        q = (query or "").strip()
        topics_used: List[str] = []

        # 1. If user gave a mood/subject, ask Wallgarden's similar-topic engine; else read brain recommendations
        if q:
            try:
                async with httpx.AsyncClient(timeout=httpx.Timeout(25.0, connect=3.0)) as client:
                    resp = await client.post(
                        f"{self.base_url}/api/wallgarden/similar",
                        json={"query": q},
                    )
                    if resp.status_code == 200:
                        data = resp.json() or {}
                        topics_used = [str(t) for t in (data.get("topics") or []) if t][:3]
            except Exception as e:
                logger.debug("Wallgarden /api/wallgarden/similar unavailable: %s", e)
            if not topics_used:
                topics_used = [q]
        else:
            brain = await self.get_brain_recommendations(n=10)
            topics_used = [
                str(r.get("topic"))
                for r in (brain.get("recommendations") or [])
                if isinstance(r, dict) and r.get("topic")
            ][:3]

        # Also check unplayed Wallgarden queue items as instant high-confidence picks
        lib = await self.get_library(section="queue", limit=limit)
        queue_picks = await self.filter_videos(lib.get("queue") or [], exclude_watched=True)

        discovered: List[Dict[str, Any]] = []
        seen_ids: Set[str] = set()
        for t in topics_used[:2]:
            hits = await main.search_youtube_videos(t, limit=max(limit, 6))
            filtered = await self.filter_videos(hits or [], exclude_watched=True)
            for h in filtered:
                vid = str(h.get("video_id") or h.get("id") or "")
                if vid and vid not in seen_ids:
                    seen_ids.add(vid)
                    discovered.append({**h, "matched_topic": t})
                if len(discovered) >= limit:
                    break
            if len(discovered) >= limit:
                break

        return {
            "source": "youtube_wallgarden",
            "query": q,
            "topics_used": topics_used,
            "queue_picks": queue_picks[:limit],
            "videos": discovered[:limit],
            "count": len(discovered[:limit]),
        }

    async def sync_feedback(
        self,
        *,
        action: str,
        video_id: str = "",
        title: str = "",
        channel_name: str = "",
        channel_id: str = "",
        duration: int = 0,
        thumbnail_url: str = "",
    ) -> Dict[str, Any]:
        """Write LWW feedback (`like`, `dislike`, `watched`, `queue_add`, `queue_remove`, `block_channel`) to Wallgarden."""
        act = (action or "").strip().lower()
        vid = (video_id or "").strip()
        now_ms = int(time.time() * 1000)

        meta = {
            "id": vid,
            "title": title or vid,
            "channelName": channel_name or "",
            "channelId": channel_id or "",
            "duration": duration or 0,
            "thumbnailUrl": thumbnail_url or (f"https://i.ytimg.com/vi/{vid}/hqdefault.jpg" if vid else ""),
        }

        fields_patch: Dict[str, Any] = {}
        if act == "like":
            if not vid:
                return {"is_error": True, "error": "video_id required for like"}
            fields_patch["ratings"] = {vid: {"r": 5, "t": now_ms, "v": meta}}
        elif act == "dislike":
            if not vid:
                return {"is_error": True, "error": "video_id required for dislike"}
            fields_patch["ratings"] = {vid: {"r": -5, "t": now_ms, "v": meta}}
        elif act == "watched":
            if not vid:
                return {"is_error": True, "error": "video_id required for watched"}
            fields_patch["watched"] = {vid: now_ms}
        elif act == "queue_add":
            if not vid:
                return {"is_error": True, "error": "video_id required for queue_add"}
            fields_patch["queue"] = {vid: {"p": 1, "t": now_ms, "v": meta}}
        elif act == "queue_remove":
            if not vid:
                return {"is_error": True, "error": "video_id required for queue_remove"}
            fields_patch["queue"] = {vid: {"p": 0, "t": now_ms, "v": meta}}
        elif act == "block_channel":
            key = channel_id or (channel_name or "").strip().lower()
            if not key:
                return {"is_error": True, "error": "channel_id or channel_name required for block_channel"}
            fields_patch["blocked_channels"] = {
                key: {"id": channel_id, "name": channel_name or key, "t": now_ms, "blocked": True}
            }
        else:
            return {"is_error": True, "error": f"Unsupported Wallgarden action: {action}"}

        try:
            async with httpx.AsyncClient(timeout=httpx.Timeout(8.0, connect=3.0)) as client:
                resp = await client.put(f"{self.base_url}/sync/global", json={"fields": fields_patch})
                if resp.status_code == 200:
                    self.invalidate_cache()
                    return {"success": True, "action": act, "video_id": vid, "channel": channel_name}
                return {"is_error": True, "error": f"Wallgarden sync returned HTTP {resp.status_code}"}
        except Exception as e:
            logger.warning("Wallgarden sync_feedback(%s) failed: %s", act, e)
            return {"is_error": True, "error": f"Wallgarden unreachable: {e}"}

    async def get_direct_stream_url(self, video_id: str) -> Dict[str, Any]:
        """Resolve a direct mp4/audio stream URL via scraper-service `/stream/{video_id}` (embed-block fallback)."""
        vid = (video_id or "").strip()
        if not vid:
            return {"is_error": True, "error": "video_id required"}
        try:
            async with httpx.AsyncClient(timeout=httpx.Timeout(12.0, connect=3.0)) as client:
                resp = await client.get(f"{self.scraper_url}/stream/{vid}")
                if resp.status_code == 200:
                    return resp.json()
                return {"is_error": True, "error": f"Stream resolver returned HTTP {resp.status_code}"}
        except Exception as e:
            return {"is_error": True, "error": f"Stream resolver unavailable: {e}"}


wallgarden_hub = WallgardenHub()
