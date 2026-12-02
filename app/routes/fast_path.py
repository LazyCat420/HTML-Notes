"""Fast-path canvas helpers used by app.routes.message.

Widget placement, post-commit bookkeeping, the spoken summary, the list-build
guard and the list-vs-video arbitration live here so message.py stays a
reviewable size.

Everything is resolved through `app.main` at call time: main imports this
package's sibling `message` module late in its own import, so importing names
from main at module scope here would capture a partially initialized module.
"""
import re

import app.main as main

# A list noun must be named for the list lane to outrank a bare "movies" ask.
_LIST_NOUN_RE = re.compile(
    r'\b(lists?|checklist|watch ?list|to[- ]?do list|to-?dos?)\b')
_PLAY_VERB_RE = re.compile(r'\b(play|watch|show|pull up|put on|find)\b')
# "make a movies list" names a list through the verb, not a list kind.
# "list of movies to watch" is a list ask; "list of jackie chan movies worth
# watching" is a video ask. A purpose clause is what separates them.
_LIST_PURPOSE_RE = re.compile(
    r'\blist of\b[^.]*\bto (watch|see|read|try|do|buy|visit|binge|play)\b')
_CREATE_LIST_RE = re.compile(
    r'\b(make|create|write|start|give me|new|need|add|build|draft|put together|'
    r'generate|want)\b[^.]*\blists?\b')


def list_overrides_video(text_clean):
    """True when a list ask should win over a video ask.

    VIDEO_ASK_RE matches the bare noun "movies", so "make a watchlist of horror
    movies" would otherwise be a video. Only that bare-noun signal is overridden:
    an ask that also says video/youtube/clip/trailer/highlights keeps the video
    lane, and so does a play verb. The text must actually name a list, and a bare
    "list of jackie chan movies" deliberately stays in the video lane because it
    names no list kind and carries no list edit.
    """
    if not _LIST_NOUN_RE.search(text_clean):
        return False
    without_movies = re.sub(r'\bmovies?\b', ' ', text_clean)
    if main.EXPLICIT_VIDEO_RE.search(without_movies):
        return False
    # An explicit list shape wins outright, even when it carries a play verb:
    # "make a list of movies to watch" and "add the truman show to my movies
    # list" are lists, not video asks.
    if (main.LIST_EDIT_RE.search(text_clean)
            or main.LIST_ITEM_REMOVE_RE.search(text_clean)
            or _CREATE_LIST_RE.search(text_clean)
            or _LIST_PURPOSE_RE.search(text_clean)):
        return True
    # "make a watch list" is a list, not the verb "watch": strip the list noun
    # before looking for a play verb.
    if _PLAY_VERB_RE.search(_LIST_NOUN_RE.sub(' ', text_clean)):
        return False
    return bool(main.LIST_NAMED_RE.search(text_clean)
                or main.LIST_RESTORE_RE.search(text_clean))


async def resolve_fast_path_config(widget_type, base_config, config_builder):
    """Merge a fast-path builder's output into the base config.

    Returns (config, error_sse). A builder that cannot write its content
    (ListBuildUnavailable) yields the SSE text to stream instead of committing a
    blank widget; error_sse == "" means the config is usable.
    """
    cfg = dict(base_config or {})
    if not config_builder:
        return cfg, ""
    # Imported lazily: list_config imports app.main at module load, so a
    # top-level import would re-enter a partially initialized main.
    from app.list_config import ListBuildUnavailable
    try:
        built = await config_builder()
    except ListBuildUnavailable:
        main.logger.warning("[FAST-PATH] %s builder unavailable — "
                            "not committing a blank widget", widget_type)
        return cfg, ('data: ' + main.json.dumps({
            "type": "error", "code": "LIST_BUILD_UNAVAILABLE",
            "message": "Couldn't write this list right now — "
                       "try again in a moment."}) + '\n\n'
                     + 'data: {"type": "done"}\n\n')
    if built:
        cfg.update(built)
    return cfg, ""


def fast_path_append(soup, widget_type, resolved_id, widget_config, req_seq):
    """Place a fast-path widget: media widgets replace the open player, others
    insert at the top of the grid; an explicit id that already exists is an EDIT
    and replaces that node in place."""
    if main._place_media_widget(soup, widget_type, resolved_id, widget_config, req_seq):
        return
    target = soup.select_one('#dashboard-grid')
    if target is None:
        grid = main.BeautifulSoup(
            '<div id="dashboard-grid" class="dashboard-grid"></div>', 'html.parser')
        soup.append(grid)
        target = soup.select_one('#dashboard-grid')
    node = main.BeautifulSoup(
        main.render_widget(widget_type, resolved_id, widget_config), 'html.parser')
    main._stamp_media_seq(node, widget_type, req_seq)
    existing = soup.find(id=resolved_id)
    if existing is not None:
        existing.replace_with(node)
    else:
        target.insert(0, node)


def fast_path_replace(soup, widget_type, resolved_id, refined_cfg, req_seq):
    """Swap a refined config into the widget this turn already placed."""
    if main._place_media_widget(soup, widget_type, resolved_id, refined_cfg, req_seq):
        return
    existing = soup.find(id=resolved_id)
    if existing is not None:
        node = main.BeautifulSoup(
            main.render_widget(widget_type, resolved_id, refined_cfg), 'html.parser')
        main._stamp_media_seq(node, widget_type, req_seq)
        existing.replace_with(node)


def fast_path_record_commit(req, resolved_id, widget_type, widget_config):
    """Bookkeeping after a fast-path commit: recipe/subject memory, the turn log,
    and the chat row that carries the canvas."""
    main.remember_widget_recipe(req.session_id, resolved_id, widget_type, widget_config)
    main.remember_widget_subject(req.session_id, resolved_id, widget_type, widget_config)
    main.record_turn(req.session_id, req.message, f"fast-path:{widget_type}",
                     [(resolved_id, widget_type,
                       widget_config.get("title", "") or req.message,
                       main._widget_detail(widget_config))])
    main.database.save_chat_message(
        message_id=f"msg_{main.uuid.uuid4().hex[:8]}",
        session_id=req.session_id,
        role="assistant",
        content=f"\n\n<!--CANVAS_HTML_START-->\n{main.get_session_canvas(req.session_id)}\n<!--CANVAS_HTML_END-->"
    )


def fast_path_spoken(widget_type, widget_config, message):
    """The fast path never involves the model, so it has to say something itself
    for audio users. Never fails a turn over TTS."""
    try:
        return main._spoken_summary(widget_type, widget_config, message)
    except Exception as e:
        main.logger.warning(f"[TTS] fast-path spoken summary failed: {e}")
        return None
