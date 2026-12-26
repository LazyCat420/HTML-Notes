"""Pure (network-free) helpers for the JARVIS sweet test: SSE parsing, timing
breakdown, component HTML parsing and quality scoring. Shared stdlib-only app helpers are imported."""
from __future__ import annotations

import html
import json
import math
import re
import sys
from html.parser import HTMLParser
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Tuple
# Direct script execution (`python bench/jarvis/run.py`) starts with bench/jarvis
# on sys.path, not the repo root, so make the shared app helpers importable.
_REPO_ROOT = str(Path(__file__).resolve().parents[2])
if _REPO_ROOT not in sys.path:
    sys.path.insert(0, _REPO_ROOT)
from app.canvas_classify import classify_canvas_widget, normalize_canvas_classes  # noqa: E402 — repo root added for direct execution
from app.jarvis_intent import classify_prompt_bucket  # noqa: E402 — shared server/bench intent classifier
from app.presentation.sse.parse import parse_sse_data_line  # noqa: E402 — repo root added for direct execution
from app.recipe_text import (  # noqa: E402 — repo root added for direct execution
    _STEP_HEADING_RE, _recipe_sections, _substantive_ingredients, _substantive_steps)

STANDARD_PROMPTS = [
    "give me a pizza recipe",
    "give me a chicken pot pie recipe",
    "news for the day please",
    "show me a chart of bitcoin price",
    "play some jazz",
]
_GOOGLE_NEWS_HOST_RE = re.compile(r"^https?://(?:[^/]+\.)?news\.google\.com(?:[/?#]|$)", re.I)


def classify_prompt(prompt: str) -> str:
    """Map an utterance from the shared server/bench intent bucket classifier."""
    return classify_prompt_bucket(prompt or "")


def _is_google_news_stub(url: str) -> bool:
    """True for unresolved Google News redirect URLs kept after a decode timeout."""
    return bool(_GOOGLE_NEWS_HOST_RE.match(url or ""))

def parse_sse_stream(timed_lines: Iterable[Tuple[float, str]]) -> List[Dict[str, Any]]:
    """Parse ``(monotonic_ts, line)`` pairs into SSE events; ignore noise/non-dicts/[DONE]."""
    events: List[Dict[str, Any]] = []
    for t, line in timed_lines:
        parsed = parse_sse_data_line(line) if isinstance(line, str) else None
        if parsed is None:
            continue
        ev = dict(parsed)
        ev["t"] = t
        events.append(ev)
    return events

def _delta_ms(end: Optional[float], start_ts: Optional[float]) -> Optional[float]:
    if end is None or start_ts is None:
        return None
    return round(max(0.0, end - start_ts) * 1000.0, 1)

def _phase_of(ev: Dict[str, Any]) -> str:
    return str(ev.get("phase") or "").lower()

def _tool_batches(events: List[Dict[str, Any]]) -> List[Tuple[int, Optional[int]]]:
    """Each batch starts at a tool marker and ends at the next post-tool frame."""
    batches: List[Tuple[int, Optional[int]]] = []
    start: Optional[int] = None
    for i, ev in enumerate(events):
        etype = ev.get("type")
        is_tool = etype == "tool_call" or (etype == "status" and _phase_of(ev) == "tool")
        if start is None:
            if is_tool:
                start = i
            continue
        if is_tool:
            continue
        if (etype in ("component", "canvas_diff", "chunk", "done", "error")
                or (etype == "status" and _phase_of(ev) == "composing")):
            batches.append((start, i))
            start = None
    if start is not None:
        batches.append((start, None))
    return batches

def _compose_ms(
    events: List[Dict[str, Any]], batch_starts: set,
    fallback_start: Optional[int], total_t: Optional[float],
) -> Optional[float]:
    """Total composing time, ending a segment at a chunk or another tool batch."""
    durations: List[float] = []
    explicit = any(
        ev.get("type") == "status" and _phase_of(ev) == "composing" for ev in events)
    if explicit:
        open_start: Optional[int] = None
        for i, ev in enumerate(events):
            etype = ev.get("type")
            if etype == "status" and _phase_of(ev) == "composing":
                if open_start is None:
                    open_start = i
                continue
            if open_start is None:
                continue
            if etype in ("chunk", "done", "error") or i in batch_starts:
                value = _delta_ms(ev.get("t"), events[open_start].get("t"))
                if value is not None:
                    durations.append(value)
                open_start = None
        if open_start is not None:
            value = _delta_ms(total_t, events[open_start].get("t"))
            if value is not None:
                durations.append(value)
        return round(sum(durations), 1) if durations else None
    if fallback_start is None:
        return None
    end_t = total_t
    for i in range(fallback_start + 1, len(events)):
        etype = events[i].get("type")
        if etype in ("chunk", "done", "error") or i in batch_starts:
            end_t = events[i].get("t")
            break
    return _delta_ms(end_t, events[fallback_start].get("t"))

def summarize_timings(
    events: List[Dict[str, Any]],
    t0: float,
    t_end: Optional[float] = None,
) -> Dict[str, Optional[float]]:
    """Latency markers + observable phase intervals in ms relative to ``t0``.

    planning: t0 -> earliest tool_call/component/chunk/done/error.
    tool_exec: sum of each tool_call/status(tool) batch -> next post-tool frame.
    hydration_render: only an explicit status 'rendering'/'hydrating' -> component;
    otherwise unavailable (None). A component->next-event gap is not hydration.
    compose: sum of explicit 'composing' segments (else component/tool start),
    each suspended by a chunk or another tool batch.
    stream: first chunk after compose start -> done.
    """
    keys = (
        "first_event_ms", "first_tool_call_ms", "first_component_ms", "first_chunk_ms",
        "done_ms", "total_ms", "planning_ms", "tool_exec_ms", "hydration_render_ms",
        "compose_ms", "stream_ms",
    )
    if not events:
        out = {key: None for key in keys}
        out["total_ms"] = _delta_ms(t_end, t0) if t_end is not None else None
        return out
    def idx(pred) -> Optional[int]:
        return next((i for i, e in enumerate(events) if pred(e)), None)
    def ts(i: Optional[int]) -> Optional[float]:
        return events[i].get("t") if i is not None else None
    i_tc = idx(lambda e: e.get("type") == "tool_call")
    i_ts = idx(lambda e: e.get("type") == "status" and _phase_of(e) == "tool")
    i_comp = idx(lambda e: e.get("type") in ("component", "canvas_diff"))
    i_comp_ph = idx(lambda e: e.get("type") == "status" and _phase_of(e) == "composing")
    i_render = idx(lambda e: e.get("type") == "status"
                   and _phase_of(e) in ("rendering", "hydrating", "hydration"))
    i_chunk = idx(lambda e: e.get("type") == "chunk")
    i_done = idx(lambda e: e.get("type") == "done")
    done_t = ts(i_done)
    total_t = t_end if t_end is not None else (done_t if done_t is not None else events[-1].get("t"))
    markers = [
        e.get("t") for e in events
        if e.get("type") in ("tool_call", "component", "canvas_diff", "chunk", "done", "error")
        and e.get("t") is not None
    ]
    planning_ms = _delta_ms(min(markers) if markers else None, t0)
    batches = _tool_batches(events)
    batch_starts = {start for start, _ in batches}
    durations = [
        _delta_ms(events[end].get("t"), events[start].get("t"))
        for start, end in batches if end is not None
    ]
    durations = [value for value in durations if value is not None]
    tool_exec_ms = round(sum(durations), 1) if durations else None
    hydration_render_ms: Optional[float] = None
    if i_render is not None:
        i_comp_after = next(
            (i for i in range(i_render + 1, len(events))
             if events[i].get("type") in ("component", "canvas_diff")), None)
        hydration_render_ms = _delta_ms(ts(i_comp_after), ts(i_render))
    i_tool_start = i_tc if i_tc is not None else i_ts
    fallback_start = i_comp if i_comp is not None else i_tool_start
    compose_ms = _compose_ms(events, batch_starts, fallback_start, total_t)
    anchor = i_comp_ph if i_comp_ph is not None else fallback_start
    stream_ms: Optional[float] = None
    if anchor is not None:
        i_chunk_after = next(
            (i for i in range(anchor + 1, len(events))
             if events[i].get("type") == "chunk"), None)
        if i_chunk_after is not None:
            stream_end = done_t if done_t is not None else total_t
            stream_ms = _delta_ms(stream_end, ts(i_chunk_after))
    return {
        "first_event_ms": _delta_ms(ts(0), t0),
        "first_tool_call_ms": _delta_ms(ts(i_tc), t0),
        "first_component_ms": _delta_ms(ts(i_comp), t0),
        "first_chunk_ms": _delta_ms(ts(i_chunk), t0),
        "done_ms": _delta_ms(done_t, t0),
        "total_ms": _delta_ms(total_t, t0),
        "planning_ms": planning_ms,
        "tool_exec_ms": tool_exec_ms,
        "hydration_render_ms": hydration_render_ms,
        "compose_ms": compose_ms,
        "stream_ms": stream_ms,
    }

_VOID_TAGS = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "param", "source", "track", "wbr"}
_BLOCK_TAGS = {
    "p", "div", "li", "ul", "ol", "h1", "h2", "h3", "h4", "h5", "h6", "br", "tr", "table",
    "section", "article", "header", "footer", "blockquote", "pre", "hr"}
_SKIP_TAGS = {"script", "style", "template", "svg", "noscript"}
_WIDGET_CLASSES = {"widget-container", "glass-card", "canvas-widget"}

def _clean_inline(text: str) -> str:
    return re.sub(r"\s+", " ", text or "").strip()

def _squash_text(raw: str) -> str:
    return "\n".join(line for line in (_clean_inline(x) for x in (raw or "").splitlines()) if line)

class _ComponentParser(HTMLParser):
    """Stdlib-only parser extracting widgets, links, prose, lists and text."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self._stack: List[Tuple[str, bool, bool, bool, bool, str]] = []
        self._widget_types: List[str] = []
        self._widget_keys: List[str] = []
        self._skip_depth = 0
        self._prose_depth = self._widget_depth = 0
        self._chart_depth = 0
        self._chart_buf: List[str] = []
        self._list_stack: List[Dict[str, Any]] = []
        self._li_entries: List[Tuple[str, List[str], bool]] = []
        self._li_depth = 0
        self.chart_configs: List[str] = []
        self.ordered_items: List[str] = []
        self.unordered_items: List[str] = []
        self.widgets: Dict[str, Dict[str, str]] = {}
        self._widget_order: List[str] = []
        self.links: List[str] = []
        self.story_links: List[str] = []
        self.widget_story_links: Dict[str, List[str]] = {}
        self.text_parts: List[str] = []
        self.prose_parts: List[str] = []

    def _maybe_widget(self, attrs_d: Dict[str, str], classes: set) -> Tuple[str, str]:
        wid = (attrs_d.get("id") or "").strip()
        wt_attr = (attrs_d.get("data-widget-type") or "").strip()
        classified = classify_canvas_widget(
            wt_attr, attrs_d.get("class") or classes, attrs_d.get("x-data") or ""
        )
        is_widget = (bool(wt_attr) or bool(classes & _WIDGET_CLASSES)
                     or wid.startswith("widget-") or classified != "custom")
        if not is_widget:
            return "", ""
        wtype = classified if classified != "custom" else "widget"
        title = (attrs_d.get("data-widget-title") or attrs_d.get("data-title") or "").strip()
        key = wid or f"__anon_{len(self._widget_order)}"
        if key in self.widgets:
            if wtype:
                self.widgets[key]["type"] = wtype
            if title:
                self.widgets[key]["title"] = title
        else:
            self.widgets[key] = {"id": wid, "type": wtype, "title": title}
            self._widget_order.append(key)
        return key, wtype

    def _record_link(self, attrs_d: Dict[str, str], hidden: bool) -> None:
        href = (attrs_d.get("href") or "").strip()
        if not href.lower().startswith(("http://", "https://")):
            return
        self.links.append(href)
        current_widget = self._widget_types[-1] if self._widget_types else ""
        current_key = self._widget_keys[-1] if self._widget_keys else ""
        is_news_widget = (current_widget in ("data_card", "data_feed", "news", "news_card")
                          or "news" in current_widget)
        if (is_news_widget and current_key and self._li_depth and not (
                self._prose_depth or self._skip_depth or hidden
                or self._li_entries[-1][2])):
            self.story_links.append(href)
            self.widget_story_links.setdefault(current_key, []).append(href)

    def _open_list_item(self, tag: str, skip_added: bool) -> Tuple[bool, str]:
        if tag in ("ul", "ol"):
            self._list_stack.append({"kind": "ol" if tag == "ol" else "ul", "count": 0})
        li_added = tag == "li" and bool(self._list_stack) and self._skip_depth == 0 and not skip_added
        if not li_added:
            return False, ""
        ctx = self._list_stack[-1]
        ctx["count"] += 1
        in_prose = self._prose_depth > 0
        self._li_entries.append((ctx["kind"], [], in_prose))
        self._li_depth += 1
        if not in_prose:
            return True, ""
        return True, (f"{ctx['count']}. " if ctx["kind"] == "ol" else "• ")

    def handle_starttag(self, tag: str, attrs: List[Tuple[str, Optional[str]]]) -> None:
        tag = tag.lower()
        attrs_d = {k.lower(): (v or "") for k, v in attrs}
        classes = set(normalize_canvas_classes(attrs_d.get("class") or ""))
        style_hidden = "display:none" in (attrs_d.get("style") or "").replace(" ", "").lower()
        hidden = style_hidden or "hidden" in attrs_d
        widget_key, widget_type = self._maybe_widget(attrs_d, classes)
        if tag == "a":
            self._record_link(attrs_d, hidden)
        if tag == "br":
            if self._skip_depth == 0 and self._chart_depth == 0:
                self.text_parts.append("\n")
                if self._prose_depth > 0:
                    self.prose_parts.append("\n")
            return
        if tag in _VOID_TAGS:
            return
        if widget_type:
            self._widget_depth += 1
            self._widget_types.append(widget_type)
            self._widget_keys.append(widget_key)
        skip_added = tag in _SKIP_TAGS or hidden
        prose_added = "answer-prose" in classes
        if prose_added:
            self._prose_depth += 1
        chart_added = tag == "code" and "language-chart" in classes
        if chart_added:
            if self._chart_depth == 0:
                self._chart_buf = []
            self._chart_depth += 1
        li_added, li_marker = self._open_list_item(tag, skip_added)
        if skip_added:
            self._skip_depth += 1
        if tag in _BLOCK_TAGS and self._skip_depth == 0 and self._chart_depth == 0:
            self.text_parts.append("\n")
            if self._prose_depth > 0:
                self.prose_parts.append("\n")
        if li_marker and self._chart_depth == 0:
            self.text_parts.append(li_marker)
            if self._prose_depth > 0:
                self.prose_parts.append(li_marker)
        self._stack.append((tag, skip_added, prose_added, chart_added, li_added, widget_type))

    def handle_startendtag(self, tag: str, attrs: List[Tuple[str, Optional[str]]]) -> None:
        self.handle_starttag(tag, attrs)
        if tag.lower() not in _VOID_TAGS:
            self.handle_endtag(tag)

    def handle_endtag(self, tag: str) -> None:
        tag = tag.lower()
        if tag == "br" or tag in _VOID_TAGS:
            return
        idx = next((i for i in range(len(self._stack) - 1, -1, -1) if self._stack[i][0] == tag), None)
        if idx is None:
            return
        while len(self._stack) > idx:
            t, skip_added, prose_added, chart_added, li_added, widget_type = self._stack.pop()
            if skip_added:
                self._skip_depth -= 1
            if prose_added:
                self._prose_depth -= 1
            if widget_type:
                self._widget_depth -= 1
                if self._widget_types:
                    self._widget_types.pop()
                    self._widget_keys.pop()
            if li_added:
                self._li_depth = max(0, self._li_depth - 1)
                if self._li_entries:
                    kind, buf, in_prose = self._li_entries.pop()
                    item = _clean_inline("".join(buf))
                    if item and in_prose:
                        (self.ordered_items if kind == "ol" else self.unordered_items).append(item)
            if chart_added:
                self._chart_depth -= 1
                if self._chart_depth == 0:
                    self.chart_configs.append("".join(self._chart_buf))
                    self._chart_buf = []
            if t in ("ul", "ol") and self._list_stack:
                self._list_stack.pop()
            if t in _BLOCK_TAGS and self._skip_depth == 0 and self._chart_depth == 0:
                self.text_parts.append("\n")
                if self._prose_depth > 0:
                    self.prose_parts.append("\n")

    def handle_data(self, data: str) -> None:
        if not data:
            return
        if self._chart_depth > 0:
            self._chart_buf.append(data)
            return
        if self._skip_depth > 0:
            return
        self.text_parts.append(data)
        if self._prose_depth > 0:
            self.prose_parts.append(data)
        if self._li_entries:
            self._li_entries[-1][1].append(data)

def parse_component_html(html: str) -> Dict[str, Any]:
    """Parse one component frame's HTML into widgets, links, prose and text."""
    parser = _ComponentParser()
    try:
        parser.feed(html or "")
        parser.close()
    except Exception:  # noqa: BLE001 — malformed component HTML yields partial parse
        pass
    widget_keys = [k for k in parser._widget_order if k in parser.widgets]
    widgets = [parser.widgets[k] for k in widget_keys]
    widget_story_links = [
        list(dict.fromkeys(parser.widget_story_links.get(k, []))) for k in widget_keys
    ]
    return {
        "widgets": widgets,
        "links": list(dict.fromkeys(parser.links)),
        "story_links": list(dict.fromkeys(parser.story_links)),
        "widget_story_links": widget_story_links,
        "text": _squash_text("".join(parser.text_parts)),
        "answer_prose": _squash_text("".join(parser.prose_parts)),
        "chart_configs": parser.chart_configs,
        "ordered_items": parser.ordered_items,
        "unordered_items": parser.unordered_items,
    }

def _has_numeric_observation(values: Any) -> bool:
    return isinstance(values, list) and any(
        isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v) for v in values)

def _chart_config_has_data(raw: str) -> bool:
    try:
        cfg = json.loads(raw)
    except (TypeError, ValueError):
        return False
    data = cfg.get("data") if isinstance(cfg, dict) else None
    if not isinstance(data, dict):
        return False
    labels, datasets = data.get("labels"), data.get("datasets")
    if (isinstance(labels, list) and labels and isinstance(datasets, list) and datasets
            and all(isinstance(ds, dict) and _has_numeric_observation(ds.get("data"))
                    for ds in datasets)):
        return True
    for source in (data, cfg):
        src_labels, values = source.get("labels"), source.get("values")
        if isinstance(src_labels, list) and src_labels and _has_numeric_observation(values):
            return True
    return False

def _recipe_material(parsed: Dict[str, Any]) -> Tuple[List[str], List[str]]:
    """Recipe sections/substance from answer prose using the shared validator."""
    prose = parsed["answer_prose"]
    ingredients, steps = _recipe_sections(prose)
    has_step_heading = any(_STEP_HEADING_RE.match(line) for line in prose.splitlines())
    ordered = [f"{i}. {item}" for i, item in enumerate(parsed["ordered_items"], 1)]
    unordered = [f"• {item}" for item in parsed["unordered_items"]]
    if ordered and not _substantive_steps(steps):
        steps = ordered
        ingredients = [line for line in ingredients if line not in set(ordered)]
    if unordered and not has_step_heading and not _substantive_ingredients(ingredients):
        ingredients = unordered
    return ingredients, steps

_NEWS_WIDGET_TYPES = ("data_card", "data_feed", "news", "news_card")

def _news_story_links(widgets: List[Dict[str, Any]],
                      widget_story_links: List[List[str]]) -> List[str]:
    """Story links from selected news widget(s), never pooled across unrelated cards."""
    types = [str(w.get("type") or "").lower() for w in widgets]
    eligible = [i for i, t in enumerate(types) if t in _NEWS_WIDGET_TYPES or "news" in t]
    selected = [i for i in eligible if types[i] in ("data_feed", "news", "news_card")
                or "news" in types[i]
                or "news" in f"{widgets[i].get('id') or ''} {widgets[i].get('title') or ''}".lower()]
    if not selected and len(eligible) == 1:
        selected = eligible
    return list(dict.fromkeys(
        u for i in selected if i < len(widget_story_links) for u in widget_story_links[i]))

def score_quality(prompt: str, component_html: str = "", chat_text: str = "") -> Dict[str, Any]:
    """Pure quality verdict for one prompt from component HTML + chat text."""
    kind = classify_prompt(prompt)
    parsed = parse_component_html(component_html)
    widgets = parsed["widgets"]
    wtypes = [str(w.get("type") or "").lower() for w in widgets]
    links = parsed["links"]
    publisher_links: List[str] = []
    stub_links: List[str] = []
    checks: List[Dict[str, Any]] = []

    def add(name: str, ok: bool, detail: str) -> None:
        checks.append({"name": name, "passed": bool(ok), "detail": detail})

    add("known_prompt", kind != "other", f"classified as {kind}")
    recipe_counts = {"ingredients": 0, "steps": 0}
    summary_chars, chart_data = 0, False

    if kind == "recipe":
        ingredients, steps = _recipe_material(parsed)
        ing, stp = _substantive_ingredients(ingredients), _substantive_steps(steps)
        recipe_counts = {"ingredients": len(ing), "steps": len(stp)}
        add("ingredients", len(ing) >= 2, f"{len(ing)} substantive ingredient entries")
        add("steps", len(stp) >= 3, f"{len(stp)} substantive step entries")
        add("reference_links", len(links) >= 2, f"{len(links)} distinct reference links")
    elif kind == "news":
        story_links = _news_story_links(widgets, parsed["widget_story_links"])
        publisher_links = [u for u in story_links if not _is_google_news_stub(u)]
        stub_links = [u for u in story_links if _is_google_news_stub(u)]
        summary = parsed["answer_prose"].strip()
        chat = _clean_inline(chat_text)
        if chat and len(chat) > len(summary):
            summary = chat
        summary_chars = len(_clean_inline(summary))
        is_news_card = any(t in ("data_card", "news", "news_card", "data_feed") or "news" in t for t in wtypes)
        add("summary_120", summary_chars >= 120, f"summary {summary_chars} chars (need >=120)")
        add("links_3", len(publisher_links) >= 3,
            f"{len(publisher_links)} publisher links on story rows (need >=3; {len(stub_links)} stubs)")
        add("data_card_widget", is_news_card, f"widget types: {wtypes or ['none']}")
    elif kind == "chart":
        chart_widgets = [t for t in wtypes if t in ("chart", "multi_chart", "stock_card", "crypto_card")]
        configured = any(_chart_config_has_data(raw) for raw in parsed["chart_configs"])
        unescaped_html = html.unescape(component_html or "")
        embedded = bool(
            re.search(r'"values"\s*:\s*\[[^\]]*\d', unescaped_html)
            and re.search(r'"labels"\s*:\s*\[\s*[^\]\s]', unescaped_html)
        )
        has_data = configured or (any(t in ("stock_card", "crypto_card") for t in chart_widgets) and embedded)
        chart_data = has_data
        add("chart_widget", bool(chart_widgets), f"widget types: {wtypes or ['none']}")
        add("chart_has_data", has_data, f"chart data detected: {'yes' if has_data else 'no'}")
    elif kind == "music":
        has_player = any(t in ("mini_music_player", "music_player") for t in wtypes)
        add("mini_music_player_widget", has_player, f"widget types: {wtypes or ['none']}")

    return {
        "kind": kind,
        "passed": all(c["passed"] for c in checks),
        "checks": checks,
        "metrics": {
            "widgets": widgets,
            "link_count": len(links),
            "links": links[:20],
            "publisher_link_count": len(publisher_links),
            "stub_link_count": len(stub_links),
            "answer_prose_chars": len(parsed["answer_prose"]),
            "summary_chars": summary_chars,
            "recipe": recipe_counts,
            "chart_configs": len(parsed["chart_configs"]),
            "chart_data": chart_data,
        },
    }
