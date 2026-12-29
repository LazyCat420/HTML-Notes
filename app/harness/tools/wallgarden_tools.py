"""Bidirectional YouTube Wallgarden Hub tools for html-notes."""
from __future__ import annotations

import logging
import re
from typing import Any, Dict, List, Literal, Optional

from pydantic import BaseModel, Field

from app.harness.hooks import CommittedWidget, HarnessTurnContext
from app.harness.hydration import claim_and_commit_widget, commit_widget_to_canvas
from app.harness.registry import ToolRegistry, ToolSpec, tool_registry
from app.services.hub.wallgarden_hub import wallgarden_hub

logger = logging.getLogger("html_notes.harness.tools.wallgarden")


class WallgardenLibraryArgs(BaseModel):
    section: Literal["all", "queue", "playlists", "likes", "profile", "watched"] = Field(
        default="all",
        description="Which Wallgarden section to read: queue, playlists, likes, profile (taste + brain recommendations), watched, or all.",
    )
    limit: int = Field(default=15, ge=1, le=40)


class WallgardenDiscoverArgs(BaseModel):
    query: str = Field(
        default="",
        description="Optional mood or topic ('something to watch', 'space documentaries'). Leave blank to recommend from the user's Wallgarden taste brain & queue.",
    )
    limit: int = Field(default=6, ge=1, le=12)
    auto_play: bool = Field(default=True, description="Load the top recommended video directly into the canvas TV player.")


class YouTubeSearchArgs(BaseModel):
    query: str = Field(..., description="Specific video search query, creator/channel name, or live stream request.")
    order: Literal["relevance", "date", "live"] = Field(default="relevance")
    freshness: Literal["any", "new", "newest"] = Field(
        default="any",
        description="Use 'new' or 'newest' for latest/recent uploads from a creator so their channel uploads feed is queried directly.",
    )
    format: Literal["any", "short", "video"] = Field(
        default="any",
        description="Filter by 'short' (YouTube Shorts) or 'video' (long-form only).",
    )
    limit: int = Field(default=6, ge=1, le=12)
    auto_play: bool = Field(default=True, description="Load the top filtered video directly into the canvas TV player.")


class WallgardenSyncArgs(BaseModel):
    action: Literal["like", "dislike", "watched", "queue_add", "queue_remove", "block_channel"] = Field(
        ..., description="Feedback action to persist back into youtube-wallgarden."
    )
    video_id: str = Field(default="", description="YouTube video ID (required for all actions except block_channel).")
    title: str = Field(default="", description="Optional video title.")
    channel_name: str = Field(default="", description="Optional channel name (required for block_channel if channel_id omitted).")
    channel_id: str = Field(default="", description="Optional YouTube channel ID.")


async def _mount_crt_player(ctx: HarnessTurnContext, videos: list, query: str) -> Optional[str]:
    if not videos:
        return None
    top = videos[0]
    vid = str(top.get("video_id") or top.get("id") or "")
    if not vid:
        return None
    cfg = {
        "video_id": vid,
        "title": str(top.get("title") or query or "YouTube"),
        "channel": str(top.get("channel") or top.get("channelTitle") or ""),
        "query": query,
        "candidates": [
            str(v.get("video_id") or v.get("id"))
            for v in videos[1:6]
            if (v.get("video_id") or v.get("id"))
        ],
    }
    rid, evt, wtype, final_cfg, claimed = await claim_and_commit_widget(
        ctx,
        "youtube_player",
        cfg,
        widget_id="youtube-player",
        commit_fn=commit_widget_to_canvas,
    )
    if claimed and evt:
        ctx.canvas_mutated = True
        ctx.record_committed_widget(
            CommittedWidget(widget_id=rid, widget_type=wtype, title=final_cfg.get("title", "YouTube"), config=final_cfg)
        )
        ctx.emit_raw_sse(evt)
        return rid
    return None


async def _try_network_live_pick(args: YouTubeSearchArgs, main: Any) -> List[Dict[str, Any]]:
    if args.order != "live" and not main.is_network_live_ask(args.query):
        return []
    try:
        net_cfg = await main.pick_news_network_live(args.query)
        if net_cfg and net_cfg.get("video_id"):
            return [net_cfg]
    except Exception as e:
        logger.debug("pick_news_network_live failed for %s: %s", args.query, e)
    return []


async def _try_creator_channel_uploads(args: YouTubeSearchArgs, main: Any) -> List[Dict[str, Any]]:
    form_arg = "short" if args.format == "short" else ("long" if args.format == "video" else None)
    is_recent = args.freshness in ("new", "newest")
    if not (is_recent or args.order == "date" or form_arg is not None):
        return []
    try:
        chans = await main._resolve_youtube_channels(args.query, limit=3)
        top_cid = chans[0].get("channel_id") if chans else None
        if top_cid:
            return list(await main._youtube_channel_uploads(top_cid, limit=max(args.limit, 8), form=form_arg) or [])
    except Exception as e:
        logger.debug("channel upload lookup failed for %s: %s", args.query, e)
    return []


async def _wallgarden_library(args: WallgardenLibraryArgs, ctx: HarnessTurnContext) -> Dict[str, Any]:
    return await wallgarden_hub.get_library(section=args.section, limit=args.limit)


async def _wallgarden_discover(args: WallgardenDiscoverArgs, ctx: HarnessTurnContext) -> Dict[str, Any]:
    data = await wallgarden_hub.discover_videos(query=args.query, limit=args.limit)
    picks = data.get("videos") or data.get("queue_picks") or []
    if args.auto_play and picks:
        wid = await _mount_crt_player(ctx, picks, args.query or "wallgarden discovery")
        if wid:
            data["canvas_widget_id"] = wid
    return data


async def _youtube_search(args: YouTubeSearchArgs, ctx: HarnessTurnContext) -> Dict[str, Any]:
    import app.main as main

    raw = await _try_network_live_pick(args, main)
    if not raw:
        raw = await _try_creator_channel_uploads(args, main)
    if not raw:
        is_recent = args.freshness in ("new", "newest")
        eff_order = "date" if (is_recent and args.order == "relevance") else args.order
        raw = await main.search_youtube_videos(
            args.query,
            limit=max(args.limit * 2, 10),
            order=eff_order,
            strict_recency=(args.order == "date" or is_recent),
        ) or []

    filtered = await wallgarden_hub.filter_videos(raw, exclude_watched=False)
    # Prefer recorded footage when the request describes an actual event.
    simulated = re.compile(r"\b(?:animations?|animated|simulations?|recreations?|reenactments?|cgi)\b", re.I)
    request = ctx.user_message or args.query
    if not simulated.search(request) and re.search(r"\b(?:footage|landing|launch|eclipse|recording)\b", request, re.I):
        filtered = sorted(filtered, key=lambda v: bool(simulated.search(v.get("title") or "")))
    videos = filtered[: args.limit]
    out: Dict[str, Any] = {
        "query": args.query,
        "filtered_out_by_wallgarden": max(0, len(raw) - len(filtered)),
        "videos": videos,
        "results": videos,
        "count": len(videos),
    }
    if args.format == "short" and videos and not any(v.get("is_short") for v in videos):
        out["note"] = "No YouTube Shorts matched directly; fell back to standard videos."
    if args.auto_play and videos:
        wid = await _mount_crt_player(ctx, videos, args.query)
        if wid:
            out["canvas_widget_id"] = wid
    return out


async def _wallgarden_sync(args: WallgardenSyncArgs, ctx: HarnessTurnContext) -> Dict[str, Any]:
    return await wallgarden_hub.sync_feedback(
        action=args.action,
        video_id=args.video_id,
        title=args.title,
        channel_name=args.channel_name,
        channel_id=args.channel_id,
    )


_WALLGARDEN_SPECS = (
    ToolSpec(
        "wallgarden_library",
        "Read the user's stored youtube-wallgarden data: play queue, saved playlists, liked videos, watch history, taste profile, and personalized brain topic recommendations.",
        WallgardenLibraryArgs,
        _wallgarden_library,
        "wallgarden",
        "read",
    ),
    ToolSpec(
        "wallgarden_discover",
        "Find personalized YouTube videos informed by the user's Wallgarden taste profile, brain topics, and queue — automatically filtering out blocked channels, avoided videos, dislikes, and already-watched videos. Use for vague asks like 'something to watch' or 'recommend a video'.",
        WallgardenDiscoverArgs,
        _wallgarden_discover,
        "wallgarden",
        "read",
    ),
    ToolSpec(
        "youtube_search",
        "Search YouTube for a specific video, channel upload, or live stream (ONLY when the user actually wants to watch/find videos). Results are automatically filtered against the user's Wallgarden blocked channels and disliked/avoided videos.",
        YouTubeSearchArgs,
        _youtube_search,
        "wallgarden",
        "read",
    ),
    ToolSpec(
        "wallgarden_sync",
        "Save user feedback back to youtube-wallgarden: like, dislike, mark watched, add/remove from queue, or block a channel.",
        WallgardenSyncArgs,
        _wallgarden_sync,
        "wallgarden",
        "write",
    ),
)


def register_wallgarden_tools(registry: ToolRegistry = tool_registry) -> None:
    if registry.get("wallgarden_library") is not None:
        return
    for spec in _WALLGARDEN_SPECS:
        registry.register_spec(spec)
