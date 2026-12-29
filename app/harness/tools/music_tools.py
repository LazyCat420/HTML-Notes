"""Full Music Player Hub tools (`music-player:8002`) for html-notes."""
from __future__ import annotations

import logging
from typing import Any, Dict, List, Literal, Optional, Tuple

from pydantic import BaseModel, Field

from app.harness.hooks import CommittedWidget, HarnessTurnContext
from app.harness.hydration import claim_and_commit_widget, commit_widget_to_canvas
from app.harness.registry import ToolRegistry, ToolSpec, tool_registry
from app.services.hub.genre_queue import genre_queue, shuffled_library
from app.services.hub.music_hub import VALID_SMART_MIXES, music_hub

logger = logging.getLogger("html_notes.harness.tools.music")

_FAVORITES_QUERIES = frozenset({"favorites", "my favorites", "liked songs", "my likes"})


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


async def _music_browse(args: MusicBrowseArgs, ctx: HarnessTurnContext) -> Dict[str, Any]:
    return await music_hub.browse_library(section=args.section, limit=args.limit)


async def _music_search(args: MusicSearchArgs, ctx: HarnessTurnContext) -> Dict[str, Any]:
    return await music_hub.search_local_and_favorites(args.query, limit=args.limit)


async def _resolve_auto_or_local_queue(
    mode: str, q: str
) -> Tuple[List[Dict[str, Any]], str, str, Optional[Dict[str, Any]]]:
    search = await music_hub.search_local_and_favorites(q, limit=30)
    if search.get("playlist_matches"):
        pl_name = search["playlist_matches"][0].get("name") or q
        pl_res = await music_hub.get_playlist_tracks(pl_name)
        if not pl_res.get("is_error") and pl_res.get("tracks"):
            return pl_res["tracks"], f"Playlist: {pl_name}", "playlist", None
    if search.get("tracks"):
        has_local = bool(search.get("local_count"))
        has_fav = bool(search.get("favorite_count"))
        src_note = "Library & Favorites" if (has_local and has_fav) else ("Local Library" if has_local else "Favorites")
        return search["tracks"], f"{q} ({src_note})", "local_library", None
    if mode == "local":
        return [], "", mode, {
            "is_error": True,
            "error": f"No local library or favorite tracks matched '{q}'. Try mode='radio' to stream a YouTube mix instead.",
        }
    return [], "", mode, None


async def _resolve_smart_mix(q_norm: str) -> Tuple[List[Dict[str, Any]], str, str, Optional[Dict[str, Any]]]:
    mix_key = q_norm or "flow-state"
    res = await music_hub.get_smart_mix(mix_key, limit=30)
    if res.get("is_error"):
        return [], "", "smart_mix", res
    tracks = res.get("tracks") or []
    if not tracks:
        return [], "", "smart_mix", {
            "is_error": True,
            "error": f"Smart mix '{mix_key}' returned no tracks.",
        }
    return tracks, mix_key.replace("-", " ").title(), "smart_mix", None


async def _resolve_favorites() -> Tuple[List[Dict[str, Any]], str, str, Optional[Dict[str, Any]]]:
    favs = await music_hub.get_favorites(limit=50)
    if not favs:
        return [], "", "favorites", {
            "is_error": True,
            "error": "No favorite tracks were found in music-player.",
        }
    return sorted(favs, key=lambda t: bool(t.get("isYoutube"))), "Your Favorites", "favorites", None


async def _resolve_playlist(q: str) -> Tuple[List[Dict[str, Any]], str, str, Optional[Dict[str, Any]]]:
    res = await music_hub.get_playlist_tracks(q)
    if res.get("is_error"):
        return [], "", "playlist", res
    tracks = res.get("tracks") or []
    label = res.get("name") or q
    if not tracks:
        return [], "", "playlist", {
            "is_error": True,
            "error": f"Playlist '{label}' has no tracks.",
        }
    return tracks, f"Playlist: {label}", "playlist", None


async def _resolve_music_queue(
    args: MusicPlayArgs,
) -> Tuple[List[Dict[str, Any]], str, str, Optional[Dict[str, Any]]]:
    mode = args.mode
    q = (args.query or "").strip()
    q_norm = q.lower().replace("_", "-").replace(" ", "-")

    if mode == "smart_mix" or (mode == "auto" and q_norm in VALID_SMART_MIXES):
        return await _resolve_smart_mix(q_norm)
    if mode == "favorites" or (mode == "auto" and q.lower() in _FAVORITES_QUERIES):
        return await _resolve_favorites()
    if mode == "playlist":
        return await _resolve_playlist(q)
    if mode == "local" and not q:
        tracks = shuffled_library(await music_hub.get_local_tracks())
        if not tracks:
            return [], "", mode, {"is_error": True, "error": "No local tracks were available."}
        return tracks, "Local library shuffle", mode, None
    if mode in ("auto", "local", "radio") and args.kind == "genre" and q:
        matches = genre_queue(await music_hub.get_local_tracks(), q)
        if matches:
            return matches, f"{q} (Local Library)", mode, None
        if mode == "local":
            return [], "", mode, {"is_error": True, "error": f"No local genre matched {q}."}
        if await music_hub.radio_empty(q):
            return [], "", mode, {"is_error": True, "no_match": True,
                                  "error": f"I couldn't find {q} tracks in the library or radio catalog."}
        return [], "", "radio", None
    if mode in ("auto", "local") and q:
        return await _resolve_auto_or_local_queue(mode, q)
    return [], "", "radio", None


async def _build_walkman_config(
    args: MusicPlayArgs, tracks: List[Dict[str, Any]], queue_label: str
) -> Tuple[Dict[str, Any], bool]:
    q = (args.query or "").strip()
    if tracks:
        ticket_info = await music_hub.mint_stream_ticket(tracks[0].get("path") or tracks[0].get("id") or "")
        return {
            "title": queue_label or q or "Music Library",
            "genre": q,
            "kind": args.kind,
            "autoplay": True,
            "tracks": tracks[:40],
            "queueLabel": queue_label,
            "endless": args.mode == "radio",
            "stream_ticket": ticket_info.get("ticket", ""),
            "auth_enabled": bool(ticket_info.get("auth_enabled")),
        }, False
    term = q or "lo-fi"
    return {
        "title": term,
        "genre": term,
        "kind": args.kind,
        "autoplay": True,
        "endless": True,
    }, True


async def _music_play(args: MusicPlayArgs, ctx: HarnessTurnContext) -> Dict[str, Any]:
    tracks, queue_label, resolved_mode, err = await _resolve_music_queue(args)
    if err is not None:
        return err

    cfg, is_radio = await _build_walkman_config(args, tracks, queue_label)
    if is_radio:
        resolved_mode = "radio"

    rid, evt, wtype, final_cfg, claimed = await claim_and_commit_widget(
        ctx,
        "mini_music_player",
        cfg,
        widget_id="music-player",
        commit_fn=commit_widget_to_canvas,
    )
    if not claimed:
        return {
            "is_error": True,
            "error": f"Turn widget limit reached ({ctx.max_turn_widgets} widgets already mounted).",
        }
    if not evt:
        return {"is_error": True, "error": "Failed to mount Walkman player on canvas."}

    ctx.canvas_mutated = True
    ctx.record_committed_widget(
        CommittedWidget(
            widget_id=rid,
            widget_type=wtype,
            title=final_cfg.get("queueLabel") or final_cfg.get("genre") or "Walkman",
            config=final_cfg,
        )
    )
    ctx.emit_raw_sse(evt)
    first = (
        {"title": tracks[0].get("title"), "artist": tracks[0].get("artist"), "source": tracks[0].get("source")}
        if tracks
        else None
    )
    return {
        "success": True,
        "widget_id": rid,
        "mode": resolved_mode,
        "label": final_cfg.get("queueLabel") or final_cfg.get("genre") or "",
        "queued_tracks": len(tracks[:40]),
        "first_track": first,
    }


_MUSIC_SPECS = (
    ToolSpec(
        name="music_browse",
        description="Inspect the user's music-player library: saved playlists, favorites (local + Wallgarden YouTube likes), artists, genres, recent listening history, and available smart mixes.",
        args_model=MusicBrowseArgs,
        handler=_music_browse,
        category="music",
        side_effect="read",
    ),
    ToolSpec(
        name="music_search",
        description="Search the user's local NAS music library, favorites, and saved playlists in music-player.",
        args_model=MusicSearchArgs,
        handler=_music_search,
        category="music",
        side_effect="read",
    ),
    ToolSpec(
        name="music_play",
        description="Play music in the canvas 2D Paper Negative music card backed by music-player (:8002). Supports local NAS library tracks, saved playlists, favorites, smart mixes (morning-mix, late-night, flow-state, rediscovery, discovery-weekly, youtube-likes), and endless genre/artist radio. In 'auto' mode, prefers matching local library/favorites first.",
        args_model=MusicPlayArgs,
        handler=_music_play,
        category="music",
        side_effect="ui_mutate",
    ),
)


def register_music_tools(registry: ToolRegistry = tool_registry) -> None:
    if registry.get("music_browse") is not None:
        return
    for spec in _MUSIC_SPECS:
        registry.register_spec(spec)
