"""Music widget: the server's config survives the client, and play history is
accepted by the music-player service.

Two live bugs from 2026-11-03 ("buckethead instrumentals" played jazz; every
track change POSTed /api/music/history → 422). The suites that should have
caught them only grepped source text (test_ghost_audio_and_history.mjs checks
that the string "/api/music/history" exists), so they stayed green. These tests
run the REAL code on both sides:

- the server template from app/widgets/factory.py,
- the self-heal helpers sliced out of app/static/js/music-self-heal.js (run in node),
- the musicPlayerWidget factory from app/static/js/widgets.js (run in node via
  tests/_music_widget_harness.mjs),
- the PlayEvent pydantic model from the music-player repo (read-only), compiled
  and used to validate the payload the widget builds.
"""
import ast
import glob
import json
import os
import shutil
import subprocess
from html.parser import HTMLParser
from pathlib import Path

import pytest

from app.widgets.factory import render_mini_music_player

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
INDEX_JS = ROOT / "app" / "static" / "index.js"
SELF_HEAL_JS = ROOT / "app" / "static" / "js" / "music-self-heal.js"


def _node() -> str:
    found = shutil.which("node") or next(iter(sorted(
        glob.glob(os.path.expanduser("~/.nvm/versions/node/*/bin/node")), reverse=True)), None)
    if not found:
        pytest.skip("node is not installed")
    return found


def _run_node(script: str) -> dict:
    res = subprocess.run([_node(), "--input-type=module", "-e", script],
                         cwd=str(HERE), capture_output=True, text=True, timeout=60)
    assert res.returncode == 0, res.stderr
    return json.loads(res.stdout.strip().splitlines()[-1])


# ── self-heal ───────────────────────────────────────────────────────────────

class _RootAttrs(HTMLParser):
    """Attributes of the first element, plus its direct child-element count
    and whether an <iframe> exists anywhere inside it."""

    def __init__(self):
        super().__init__()
        self.attrs, self.depth, self.children, self.iframe = None, 0, 0, False
        self.header, self.nested_header = False, False

    def handle_starttag(self, tag, attrs):
        attrs_dict = dict(attrs)
        if self.attrs is None:
            self.attrs = attrs_dict
            self.depth = 1
            return
        classes = set((attrs_dict.get("class") or "").split())
        is_music_header = tag == "div" and {"widget-header", "music-drag-bar"} <= classes
        if self.depth == 1:
            self.children += 1
            if is_music_header:
                self.header = True
        elif is_music_header:
            self.nested_header = True
        if tag == "iframe":
            self.iframe = True
        self.depth += 1

    def handle_endtag(self, tag):
        if self.attrs is not None:
            self.depth -= 1


def _selfheal(attrs: dict, children: int, has_iframe: bool, has_header: bool = False,
              has_nested_header: bool = False) -> dict:
    """Run musicWidgetNeedsRebuild + recoverMusicWidgetConfig from music-self-heal.js."""
    script = f"""
import {{ readFileSync }} from "node:fs";
const src = readFileSync({json.dumps(str(SELF_HEAL_JS))}, "utf8");
const a = src.indexOf("function musicWidgetNeedsRebuild");
const b = src.indexOf("// ─── END MUSIC SELF-HEAL HELPERS");
if (a < 0 || b < 0) throw new Error("self-heal helpers not found in music-self-heal.js");
const helpers = new Function(src.slice(a, b) + "; return {{ musicWidgetNeedsRebuild, recoverMusicWidgetConfig }};")();
const attrs = {json.dumps(attrs)};
const queried = [];
const el = {{
  getAttribute: (k) => (k in attrs ? attrs[k] : null),
  querySelector: (sel) => {{
    queried.push(sel);
    if (sel === "iframe") return {json.dumps(has_iframe)} ? {{}} : null;
    if (sel.includes("widget-header")) {{
      // A direct-child query sees only a direct header; a broad query also
      // matches the nested one, so dropping ":scope >" is caught.
      const direct = sel.includes(":scope >");
      if (direct) return {json.dumps(has_header)} ? {{}} : null;
      return {json.dumps(has_nested_header)} ? {{}} : null;
    }}
    return null;
  }},
  children: {{ length: {children} }},
}};
console.log(JSON.stringify({{
  needs: helpers.musicWidgetNeedsRebuild(el),
  cfg: helpers.recoverMusicWidgetConfig(el),
  queried,
}}));
"""
    return _run_node(script)


def test_server_rendered_music_widget_is_not_rebuilt_and_keeps_the_ask():
    html = render_mini_music_player("music-buckethead", {
        "genre": "buckethead instrumentals", "kind": "artist", "autoplay": True})
    p = _RootAttrs()
    p.feed(html)
    assert p.attrs and "data-hn-config" in p.attrs, "server must stamp data-hn-config"
    out = _selfheal(p.attrs, p.children, p.iframe, has_header=p.header)
    assert out["needs"] is False, "a fresh server node must never be rebuilt"
    assert out["cfg"]["genre"] == "buckethead instrumentals"
    assert out["cfg"]["kind"] == "artist"
    assert out["cfg"]["autoplay"] is True


def test_nested_or_incomplete_music_drag_header_does_not_satisfy_self_heal():
    xdata = "musicPlayerWidget(" + json.dumps({"genre": "ambient"}) + ")"
    html = (
        '<div id="music-nested" class="widget-container" data-hn-config=\'{"genre":"ambient"}\' '
        f"x-data='{xdata}'>"
        '<div class="relative z-10 flex-1 min-h-0">'
        '<div class="widget-header music-drag-bar" title="Drag to move"></div>'
        '</div>'
        '<iframe x-ref="walkman" :src="walkmanSrc" title="Walkman music player"></iframe>'
        '</div>'
    )
    p = _RootAttrs()
    p.feed(html)
    assert p.header is False, "only a direct widget-header.music-drag-bar child is valid"
    assert p.nested_header is True, "fixture must place the drag header below a wrapper"
    assert p.iframe is True, "fixture must include the card iframe"
    out = _selfheal(p.attrs, p.children, p.iframe, has_header=p.header,
                    has_nested_header=p.nested_header)
    assert out["needs"] is True, "a nested drag header must not satisfy self-heal"
    assert ":scope > .widget-header.music-drag-bar" in out["queried"]
    assert out["cfg"]["genre"] == "ambient"


def test_base_height_rounds_like_js_for_odd_content_width():
    import sys
    scripts = str(ROOT / "scripts")
    if scripts not in sys.path:
        sys.path.insert(0, scripts)
    from music_widget_geometry import base_height
    # 713 px content width: Math.round(713 / 2) = 357; Python round(356.5) = 356.
    m = {"clientWidth": 713, "offsetHeight": 429, "clientHeight": 409}
    assert base_height(m) == 429


def test_legacy_positional_node_is_rebuilt_with_its_own_genre():
    out = _selfheal({"id": "music-old", "x-data": "musicPlayerWidget('smooth jazz', true)"},
                    children=1, has_iframe=False)
    assert out["needs"] is True
    assert out["cfg"]["genre"] == "smooth jazz"


def test_options_node_without_data_config_recovers_genre_from_x_data():
    out = _selfheal({"x-data": 'musicPlayerWidget({ genre: "primus", kind: "artist", autoplay: true })'},
                    children=0, has_iframe=False)
    assert out["needs"] is True
    assert out["cfg"]["genre"] == "primus" and out["cfg"]["kind"] == "artist"


def test_saved_pre_paper_negative_music_widget_is_upgraded():
    # Verbatim structure of the previous render_mini_music_player template.
    old_html = (
        '<div id="music-saved" class="widget-container music-widget-root col-span-2 relative '
        'text-white flex flex-col" :style="{ height: walkmanHeight + \'px\' }" '
        'data-hn-config=\'{"genre":"jungle","kind":"genre","autoplay":true}\' '
        'x-data=\'musicPlayerWidget({"genre":"jungle","kind":"genre","autoplay":true})\'>'
        '<div class="relative z-10 flex-1 min-h-0">'
        '<iframe x-ref="walkman" :src="walkmanSrc" @load="onWalkmanLoad()" '
        'class="w-full h-full block border-0" title="Walkman music player" allow="autoplay"></iframe>'
        '</div></div>'
    )
    p = _RootAttrs()
    p.feed(old_html)
    assert p.iframe and not p.header, "fixture must model the old wrapper without a drag header"
    out = _selfheal(p.attrs, p.children, p.iframe, has_header=p.header)
    assert out["needs"] is True, "old iframe wrapper must upgrade to the Paper Negative header"
    assert out["cfg"]["genre"] == "jungle" and out["cfg"]["kind"] == "genre"


def test_headerless_saved_music_widget_preserves_full_json_config():
    cfg = {"genre": "jungle", "kind": "genre", "autoplay": False,
           "tracks": ["Alpha", "Beta"]}
    xdata = "musicPlayerWidget(" + json.dumps(cfg) + ")"
    out = _selfheal({"id": "music-saved-no-config", "x-data": xdata},
                    children=2, has_iframe=True, has_header=False)
    assert out["needs"] is True, "headerless saved card must still upgrade"
    assert out["cfg"] == cfg, "strict x-data JSON options must survive rebuild intact"


def test_nothing_recoverable_never_invents_a_genre():
    out = _selfheal({"id": "music-bare"}, children=0, has_iframe=False)
    assert out["needs"] is True
    assert out["cfg"]["genre"] == "", "no hardcoded fallback genre"


def test_self_heal_twin_mounts_the_same_walkman_iframe_as_the_server():
    """index.js keeps a structural twin of the server template for nodes that
    lost their markup. Config no longer lives in it (data-hn-config does), but
    the iframe that hosts the card must stay identical or a healed node is a
    different widget."""
    import re
    html = render_mini_music_player("music-x", {"genre": "jazz"})
    server_iframe = re.search(r"<iframe[^>]*></iframe>", html).group(0)
    server_header = re.search(r'<div class="widget-header[^"]*"[^>]*title="Drag to move"', html).group(0)
    src = INDEX_JS.read_text()
    block = src[src.index("if (MusicSelfHeal.needsRebuild(widget))"):]
    twin_iframe = re.search(r"<iframe[^>]*></iframe>", block).group(0)
    twin_header = re.search(r'<div class="widget-header[^"]*"[^>]*title="Drag to move"', block).group(0)
    assert twin_iframe == server_iframe
    assert twin_header == server_header
    assert html.index(server_header) < html.index(server_iframe)
    assert block.index(twin_header) < block.index(twin_iframe)


# ── play history contract ───────────────────────────────────────────────────

def _music_player_history_py() -> Path:
    for parent in HERE.parents:
        cand = parent / "media" / "music-player" / "apps" / "api" / "app" / "routers" / "history.py"
        if cand.exists():
            return cand
    pytest.skip("music-player repo not checked out next to html-notes")


def _play_event_model():
    """Compile the music-player's real PlayEvent class (read-only source)."""
    src = _music_player_history_py().read_text()
    tree = ast.parse(src)
    cls = next(n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == "PlayEvent")
    ns: dict = {}
    imports = ast.parse("from typing import Literal, Optional\nfrom pydantic import BaseModel").body
    exec(compile(ast.Module(body=[*imports, cls], type_ignores=[]), "music-player/history.py", "exec"), ns)
    return ns["PlayEvent"]


def _widget(js_expr: str) -> dict:
    script = f"""
import {{ loadFactory }} from "./_music_widget_harness.mjs";
const {{ factory }} = loadFactory();
const w = factory({{ genre: "jazz", autoplay: false, base: "http://svc" }});
w.duration = 213.4;
console.log(JSON.stringify({js_expr}));
"""
    return _run_node(script)


def test_play_event_from_widget_validates_against_music_player_model():
    PlayEvent = _play_event_model()
    body = _widget(
        'w.buildPlayEvent({ id: "cb2w2m1JmCY", isYoutube: true, '
        'title: "Take the A Train", artist: "Duke Ellington" }, '
        '{ listenedSeconds: 213.4, duration: 213.4, endReason: "complete" })'
    )
    ev = PlayEvent(**body)               # raises ValidationError on the old body → 422
    assert ev.track_id == "youtube://cb2w2m1JmCY"
    assert ev.duration == 213
    assert ev.completion_rate == 1.0
    assert ev.context == "html-notes"
    assert body["end_reason"] == "complete"
    assert body["listened_seconds"] == 213.4
    assert body["genre_key"] == "jazz"


def test_widget_posts_history_only_on_end_or_replace_not_start():
    """G3 / L1: starting a track must NOT POST completion_rate=0; ending a 3-min play records a full listen."""
    script = """
import { streams, loadFactory, mount } from "./_music_widget_harness.mjs";
const env = loadFactory();
const w = await mount(env.factory, "jazz");
streams.at(-1).fire("tracks", { tracks: [
  { id: "song1", title: "So What", artist: "Miles Davis", duration: 180 },
  { id: "song2", title: "Blue in Green", artist: "Miles Davis", duration: 200 },
] });
const afterStart = env.fetchCalls.filter(c => c.url.endsWith("/api/music/history")).length;
// Simulate full 3-minute playback ending cleanly
w.audio.duration = 180;
w.audio.currentTime = 180;
w.audio.emit("durationchange");
w.audio.emit("ended");
w.closeStream();
const afterEnd = env.fetchCalls.filter(c => c.url.endsWith("/api/music/history"));
console.log(JSON.stringify({ afterStart, count: afterEnd.length, body: afterEnd[0]?.body || null }));
process.exit(0);
"""
    out = _run_node(script)
    assert out["afterStart"] == 0, "must not POST completion_rate=0 when a track starts"
    assert out["count"] == 1
    assert out["body"]["end_reason"] == "complete"
    assert out["body"]["completion_rate"] == 1.0
    assert out["body"]["listened_seconds"] >= 180
    assert out["body"]["duration"] == 180
    assert out["body"]["genre_key"] == "jazz"


def test_app_actions_record_play_declares_all_body_params():
    """G10: every $param referenced in music-player.record_play body is declared in params."""
    actions = json.loads((ROOT / "app" / "app_actions.json").read_text())
    spec = actions["actions"]["music-player"]["record_play"]
    params = set(spec["params"].keys())
    for val in spec["body"].values():
        if isinstance(val, str) and val.startswith("$"):
            name = val.lstrip("$").rstrip("!")
            assert name in params, f"undeclared param ${name} in music-player.record_play"
    assert "listened_seconds" in params and "end_reason" in params and "completion_rate" in params


def test_old_history_body_is_what_the_service_rejected():
    """Red witness: the pre-fix body really fails the real model."""
    from pydantic import ValidationError
    PlayEvent = _play_event_model()
    with pytest.raises(ValidationError):
        PlayEvent(track_path="cb2w2m1JmCY", title="t", artist="a", is_youtube=True,
                  youtube_id="cb2w2m1JmCY", duration=0, source="html-notes")


def test_recent_history_rows_map_into_the_widget():
    # Columns of music-player database.get_recently_played's SELECT.
    rows = [{"track_id": "youtube://Cv9NSR-2DwM", "artist": "Art Blakey", "title": "Moanin'",
             "album": "", "source": "youtube", "last_played": "2026-11-03T19:00:00Z"},
            {"track_id": "/music/local.flac", "artist": "X", "title": "Y",
             "album": "", "source": "local", "last_played": "2026-11-03T18:00:00Z"}]
    out = _widget(f"w.mapServerHistory({json.dumps(rows)})")
    assert out[0]["id"] == "Cv9NSR-2DwM" and out[0]["isYoutube"] is True
    assert out[1]["id"] == "/music/local.flac" and out[1]["isYoutube"] is False
