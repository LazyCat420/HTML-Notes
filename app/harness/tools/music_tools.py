"""Full Music Player Hub tools (`music-player:8002`) for html-notes."""
from __future__ import annotations

import logging
from typing import Any, Dict, Literal, Optional

from pydantic import BaseModel, Field

from app.harness.hooks import CommittedWidget, HarnessTurnContext
from app.harness.hydration import commit_widget_to_canvas
from app.harness.registry import ToolRegistry, tool_registry
from app.services.hub.music_hub import VALID_SMART_MIXES, music_hub

logger = logging.getLogger("html_notes.harness.tools.music")


class MusicBrowseArgs(BaseModel):
    section: Literal["summary", "playlists", "favorites", "artists", "genres", "history", "smart_mixes"] = Field(
        default="summary",
        description="Library section to inspect from music-player.",
    )
    limit: int = Field(default=25, ge=1, le=50)


class MusicSearchArgs(BaseModel):
    query: str = Field(..., description="Artist, song title, album, genre, or playlist name to search in the user's music-player library and favorites.")
    limit: int = Field(default=20, ge=1, le=50)


class MusicPlayArgs(BaseModel):
    query: str = Field(
        default="",
        description="Artist, track, genre, playlist name, or smart mix name ('flow-state', 'morning-mix', 'late-night', 'rediscovery', 'discovery-weekly', 'youtube-likes').",
    )
    mode: Literal["auto", "local", "favorites", "playlist", "smart_mix", "radio"] = Field(
        default="auto",
        description=(
            "Playback mode: 'auto' prefers matching local library/favorites/playlists before falling back to YouTube SSE radio; "
            "'favorites' plays your favorites; 'playlist' plays a saved playlist; 'smart_mix' plays a music-player smart mix; "
            "'local' plays local library matches; 'radio' launches music-player's endless genre/artist mix stream."
        ),
    )
    kind: Literal["", "genre", "artist"] = Field(
        default="",
        description="Hint for radio mode ('genre' or 'artist').",
    )


def register_music_tools(registry: ToolRegistry = tool_registry) -> None:
    if registry.get("music_browse") is not None:
        return

    @registry.register(
        name="music_browse",
        description="Inspect the user's music-player library: saved playlists, favorites (local + Wallgarden YouTube likes), artists, genres, recent listening history, and available smart mixes.",
        args_model=MusicBrowseArgs,
        category="music",
        side_effect="read",
    )
    async def _music_browse(args: MusicBrowseArgs, ctx: HarnessTurnContext) -> Dict[str, Any]:
        return await music_hub.browse_library(section=args.section, limit=args.limit)

    @registry.register(
        name="music_search",
        description="Search the user's local NAS music library, favorites, and saved playlists in music-player.",
        args_model=MusicSearchArgs,
        category="music",
        side_effect="read",
    )
    async def _music_search(args: MusicSearchArgs, ctx: HarnessTurnContext) -> Dict[str, Any]:
        return await music_hub.search_local_and_favorites(args.query, limit=args.limit)

    @registry.register(
        name="music_play",
        description=(
            "Play music in the canvas 3D Walkman player backed by music-player (:8002). "
            "Supports local NAS library tracks, saved playlists, favorites, smart mixes "
            "(morning-mix, late-night, flow-state, rediscovery, discovery-weekly, youtube-likes), "
            "and endless genre/artist radio. In 'auto' mode, prefers matching local library/favorites first."
        ),
        args_model=MusicPlayArgs,
        category="music",
        side_effect="ui_mutate",
    )
    async def _music_play(args: MusicPlayArgs, ctx: HarnessTurnContext) -> Dict[str, Any]:
        mode = args.mode
        q = (args.query or "").strip()
        q_norm = q.lower().replace("_", "-").replace(" ", "-")

        tracks = []
        queue_label = ""
        resolved_mode = mode

        # Auto-detect explicit smart mix names even when mode == "auto"
        if mode == "smart_mix" or (mode == "auto" and q_norm in VALID_SMART_MIXES):
            mix_key = q_norm if q_norm in VALID_SMART_MIXES else "flow-state"
            res = await music_hub.get_smart_mix(mix_key, limit=30)
            if res.get("is_error"):
                return res
            tracks = res.get("tracks") or []
            queue_label = mix_key.replace("-", " ").title()
            resolved_mode = "smart_mix"

        elif mode == "favorites" or (mode == "auto" and q.lower() in ("favorites", "my favorites", "liked songs", "my likes")):
            tracks = await music_hub.get_favorites(limit=50)
            queue_label = "Your Favorites"
            resolved_mode = "favorites"

        elif mode == "playlist":
            res = await music_hub.get_playlist_tracks(q)
            if res.get("is_error"):
                return res
            tracks = res.get("tracks") or []
            queue_label = f"Playlist: {res.get('name') or q}"
            resolved_mode = "playlist"

        elif mode in ("auto", "local") and q:
            # Local-first: check saved playlist exact match, then local library & favorites
            search = await music_hub.search_local_and_favorites(q, limit=30)
            if search.get("playlist_matches"):
                pl_name = search["playlist_matches"][0].get("name") or q
                pl_res = await music_hub.get_playlist_tracks(pl_name)
                if not pl_res.get("is_error") and pl_res.get("tracks"):
                    tracks = pl_res["tracks"]
                    queue_label = f"Playlist: {pl_name}"
                    resolved_mode = "playlist"
            if not tracks and search.get("tracks"):
                tracks = search["tracks"]
                src_note = "Library & Favorites" if search.get("local_count") and search.get("favorite_count") else (
                    "Local Library" if search.get("local_count") else "Favorites"
                )
                queue_label = f"{q} ({src_note})"
                resolved_mode = "local_library"
            elif not tracks and mode == "local":
                return {
                    "is_error": True,
                    "error": f"No local library or favorite tracks matched '{q}'. Try mode='radio' to stream a YouTube mix instead.",
                }

        # Build Walkman widget config: explicit track queue OR SSE genre/artist radio
        if tracks:
            ticket_info = await music_hub.mint_stream_ticket(tracks[0].get("path") or tracks[0].get("id") or "")
            cfg: Dict[str, Any] = {
                "title": queue_label or q or "Music Library",
                "genre": q,
                "kind": args.kind,
                "autoplay": True,
                "tracks": tracks[:40],
                "queueLabel": queue_label,
                "endless": False,
                "stream_ticket": ticket_info.get("ticket", ""),
            }
        else:
            resolved_mode = "radio"
            term = q or "lo-fi"
            cfg = {
                "title": term,
                "genre": term,
                "kind": args.kind,
                "autoplay": True,
                "endless": True,
            }

        rid, evt, wtype, final_cfg = await commit_widget_to_canvas(
            ctx.session_id,
            "mini_music_player",
            cfg,
            widget_id="music-player",
            req_seq=ctx.req_seq,
            user_message=ctx.user_message,
        )
        if not evt:
            return {"is_error": True, "error": "Failed to mount Walkman player on canvas."}

        ctx.canvas_mutated = True
        ctx.committed_widgets.append(
            CommittedWidget(
                widget_id=rid,
                widget_type=wtype,
                title=final_cfg.get("queueLabel") or final_cfg.get("genre") or "Walkman",
                config=final_cfg,
            )
        )
        ctx.emit_raw_sse(evt)
        return {
            "success": True,
            "widget_id": rid,
            "mode": resolved_mode,
            "label": final_cfg.get("queueLabel") or final_cfg.get("genre") or "",
            "queued_tracks": len(tracks),
            "first_track": (
                {"title": tracks[0].get("title"), "artist": tracks[0].get("artist"), "source": tracks[0].get("source")}
                if tracks
                else None
            ),
        }
