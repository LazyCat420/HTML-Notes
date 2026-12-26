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
    _BULLET_LINE_RE, _INGREDIENT_HEADING_RE, _NUMBERED_STEP_LINE_RE, _OTHER_SECTION_RE,
    _QUANTITY_RE, _STEP_HEADING_RE, _STEP_VERB_RE, _recipe_bake_is_complete,
    _recipe_sections, _substantive_ingredients, _substantive_steps)
try:
    from .news_links import news_story_links, news_widget_indices
except ImportError:  # direct script execution: python bench/jarvis/run.py
    from news_links import news_story_links, news_widget_indices  # type: ignore[import-not-found] — direct script execution

STANDARD_PROMPTS = ["give me a pizza recipe", "give me a chicken pot pie recipe",
                    "news for the day please", "show me a chart of bitcoin price", "play some jazz"]
_GOOGLE_NEWS_HOST_RE = re.compile(r"^https?://(?:[^/]+\.)?news\.google\.com(?:[/?#]|$)", re.I)
_STEP_LABEL_PREFIX_RE = re.compile(r"^\s*(?:step|phase)\s+\d+\s*[:.)\-–—]\s*", re.I)
_TOOL_LEAK_RE = re.compile(
    r"\bto=(?:functions|tool)\.[a-z0-9_.-]+"
    r"|\(commentary\)\s*code\s*:"
    r"|<[\|｜]DSML[\|｜]"
    r"|</?tool_call\b"
    r"|\blet\s+me\s+add\s+a\s+comparison\s+card\b"
    r"|^\s*>\s*both\s+stock\s+cards\b",
    re.I | re.M,
)
_DEGENERATE_REPLY_RE = re.compile(
    r"^(?:continue|</?br\s*/?>|top-level\s+answer|none|null|n/a|\.{1,3})$", re.I)
_SEARCH_FRAGMENT_RE = re.compile(
    r"^(?:how|why|what|does|do|is|are|can)\b[^.!]{0,90}\?\s+[a-z0-9_-]{2,20}$", re.I)
_TRUNCATED_ELLIPSIS_RE = re.compile(
    r"(?i)(?:\b(?:a|an|the|and|or|but|of|to|in|on|for|with|by|at|from|as|is|are|"
    r"was|were|be|your|my|its|their|our|his|her|this|that|these|those|which|who)"
    r"|\b[a-z]{1,2})\s*(?:\u2026|\.{3})\s*$")
_TRUNCATED_MIDWORD_RE = re.compile(r",\s*[a-z]{1,2}\.\s*$")
_COMPARE_PAIR_RE = re.compile(
    r"(?i)\bcompare\s+([a-z0-9][a-z0-9 .+\-]{0,24}?)\s+(?:vs\.?|versus|and)\s+"
    r"([a-z0-9][a-z0-9 .+\-]{0,24}?)(?:\s+(?:stock|for|over|on|in)\b|[?.!]|$)"
    r"|\b([a-z0-9][a-z0-9 .+\-]{0,24}?)\s+(?:vs\.?|versus)\s+"
    r"([a-z0-9][a-z0-9 .+\-]{0,24}?)(?:\s+(?:for|over|on|in)\b|[?.!]|$)")
_GENERIC_MUSIC_TITLES = frozenset({"", "music", "music player", "mini music player", "player"})

def classify_prompt(prompt: str) -> str:
    """Map an utterance from the shared server/bench intent bucket classifier."""
    return classify_prompt_bucket(prompt or "")

def _is_google_news_stub(url: str) -> bool:
    return bool(_GOOGLE_NEWS_HOST_RE.match(url or ""))

def parse_sse_stream(timed_lines: Iterable[Tuple[float, str]]) -> List[Dict[str, Any]]:
    """Parse ``(monotonic_ts, line)`` pairs into SSE events; ignore noise/non-dicts/[DONE]."""
    events: List[Dict[str, Any]] = []
    for t, line in timed_lines:
        parsed = parse_sse_data_line(line) if isinstance(line, str) else None
        if parsed is not None:
            events.append({**parsed, "t": t})
    return events

def _delta_ms(end: Optional[float], start_ts: Optional[float]) -> Optional[float]:
    return None if end is None or start_ts is None else round(max(0.0, end - start_ts) * 1000.0, 1)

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
            start = i if is_tool else None
        elif not is_tool and (
                etype in ("component", "canvas_diff", "chunk", "done", "error")
                or (etype == "status" and _phase_of(ev) == "composing")):
            batches.append((start, i))
            start = None
    if start is not None:
        batches.append((start, None))
    return batches

def _compose_ms(events: List[Dict[str, Any]], batch_starts: set,
                fallback_start: Optional[int], total_t: Optional[float]) -> Optional[float]:
    """Total composing time, ending a segment at a chunk or another tool batch."""
    durations: List[float] = []
    explicit = any(ev.get("type") == "status" and _phase_of(ev) == "composing" for ev in events)
    if explicit:
        open_start: Optional[int] = None
        for i, ev in enumerate(events):
            etype = ev.get("type")
            if etype == "status" and _phase_of(ev) == "composing":
                open_start = i if open_start is None else open_start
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
        if events[i].get("type") in ("chunk", "done", "error") or i in batch_starts:
            end_t = events[i].get("t")
            break
    return _delta_ms(end_t, events[fallback_start].get("t"))

def summarize_timings(events: List[Dict[str, Any]], t0: float,
                      t_end: Optional[float] = None) -> Dict[str, Optional[float]]:
    """Latency markers + observable phase intervals in ms relative to ``t0``.

    planning: t0 -> earliest tool_call/component/chunk/done/error.
    tool_exec: sum of each tool_call/status(tool) batch -> next post-tool frame.
    hydration_render: only an explicit status 'rendering'/'hydrating' -> component;
    otherwise unavailable (None). A component->next-event gap is not hydration.
    compose: sum of explicit 'composing' segments (else component start),
    each suspended by a chunk or another tool batch.
    stream: first chunk after compose start -> done.
    """
    keys = ("first_event_ms", "first_tool_call_ms", "first_component_ms", "first_chunk_ms",
            "done_ms", "total_ms", "planning_ms", "tool_exec_ms", "hydration_render_ms",
            "compose_ms", "stream_ms")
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
    markers = [e.get("t") for e in events if e.get("t") is not None and e.get("type") in (
        "tool_call", "component", "canvas_diff", "chunk", "done", "error")]
    planning_ms = _delta_ms(min(markers) if markers else None, t0)
    batches = _tool_batches(events)
    batch_starts = {start for start, _ in batches}
    durations = [value for start, end in batches if end is not None
                 if (value := _delta_ms(events[end].get("t"), events[start].get("t"))) is not None]
    tool_exec_ms = round(sum(durations), 1) if durations else None
    hydration_render_ms: Optional[float] = None
    if i_render is not None:
        i_comp_after = next((i for i in range(i_render + 1, len(events))
                             if events[i].get("type") in ("component", "canvas_diff")), None)
        hydration_render_ms = _delta_ms(ts(i_comp_after), ts(i_render))
    i_tool_start = i_tc if i_tc is not None else i_ts
    compose_ms = _compose_ms(events, batch_starts, i_comp, total_t)
    anchor = i_comp_ph if i_comp_ph is not None else i_comp if i_comp is not None else i_tool_start
    stream_ms: Optional[float] = None
    if anchor is not None:
        i_chunk_after = next((i for i in range(anchor + 1, len(events))
                              if events[i].get("type") == "chunk"), None)
        if i_chunk_after is not None:
            stream_ms = _delta_ms(done_t if done_t is not None else total_t,
                                  ts(i_chunk_after))
    return {
        "first_event_ms": _delta_ms(ts(0), t0), "first_tool_call_ms": _delta_ms(ts(i_tc), t0),
        "first_component_ms": _delta_ms(ts(i_comp), t0),
        "first_chunk_ms": _delta_ms(ts(i_chunk), t0), "done_ms": _delta_ms(done_t, t0),
        "total_ms": _delta_ms(total_t, t0), "planning_ms": planning_ms,
        "tool_exec_ms": tool_exec_ms, "hydration_render_ms": hydration_render_ms,
        "compose_ms": compose_ms, "stream_ms": stream_ms,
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
        self._skip_depth = self._prose_depth = self._widget_depth = 0
        self._chart_depth = self._li_depth = 0
        self._chart_buf: List[str] = []
        self._list_stack: List[Dict[str, Any]] = []
        self._li_entries: List[Tuple[str, List[str], bool]] = []
        self.chart_configs, self.ordered_items, self.unordered_items = [], [], []
        self.widgets: Dict[str, Dict[str, str]] = {}
        self._widget_order: List[str] = []
        self.links, self.visible_links, self.story_links = [], [], []
        self.widget_links: Dict[str, List[str]] = {}
        self.widget_prose_parts: Dict[str, List[str]] = {}
        self.widget_snapshots: Dict[str, List[str]] = {}
        self.widget_chart_configs: Dict[str, List[str]] = {}
        self.widget_story_links: Dict[str, List[str]] = {}
        self.text_parts, self.prose_parts = [], []

    def _maybe_widget(self, attrs_d: Dict[str, str], classes: set) -> Tuple[str, str]:
        wid = (attrs_d.get("id") or "").strip()
        wt_attr = (attrs_d.get("data-widget-type") or "").strip()
        classified = classify_canvas_widget(
            wt_attr, attrs_d.get("class") or classes, attrs_d.get("x-data") or "")
        if not (wt_attr or classes & _WIDGET_CLASSES or wid.startswith("widget-")
                or classified != "custom"):
            return "", ""
        wtype = classified if classified != "custom" else (
            "versus_card" if "versus-widget" in classes else "widget")
        title = (attrs_d.get("data-widget-title") or attrs_d.get("data-title") or "").strip()
        key = wid or f"__anon_{len(self._widget_order)}"
        if key in self.widgets:
            self.widgets[key]["type"] = wtype or self.widgets[key]["type"]
            self.widgets[key]["title"] = title or self.widgets[key]["title"]
        else:
            self.widgets[key] = {"id": wid, "type": wtype, "title": title}
            self._widget_order.append(key)
        snapshots = [value for name, value in attrs_d.items() if value and "{" in value and (
            name == "x-data" or name in ("data-hn-config", "data-snapshot", "data-payload")
            or name.endswith(("-config", "-snapshot", "-payload")))]
        if snapshots:
            self.widget_snapshots.setdefault(key, []).extend(snapshots)
        return key, wtype

    def _append_prose(self, text: str) -> None:
        if self._prose_depth <= 0:
            return
        self.prose_parts.append(text)
        if self._widget_keys:
            self.widget_prose_parts.setdefault(self._widget_keys[-1], []).append(text)

    def _record_link(self, attrs_d: Dict[str, str], hidden: bool) -> None:
        href = (attrs_d.get("href") or "").strip()
        if not href.lower().startswith(("http://", "https://")):
            return
        self.links.append(href)
        current_widget = self._widget_types[-1] if self._widget_types else ""
        current_key = self._widget_keys[-1] if self._widget_keys else ""
        visible = not (self._prose_depth or self._skip_depth or hidden)
        if visible:
            self.visible_links.append(href)
            if current_key:
                self.widget_links.setdefault(current_key, []).append(href)
        is_news = (current_widget in ("data_card", "data_feed", "news", "news_card")
                   or "news" in current_widget)
        if (is_news and current_key and self._li_depth and visible
                and not self._li_entries[-1][2]):
            self.story_links.append(href)
            self.widget_story_links.setdefault(current_key, []).append(href)

    def _open_list_item(self, tag: str, skip_added: bool) -> Tuple[bool, str]:
        if tag in ("ul", "ol"):
            self._list_stack.append({"kind": "ol" if tag == "ol" else "ul", "count": 0})
        li_added = tag == "li" and bool(self._list_stack) and self._skip_depth == 0 and not skip_added
        if not li_added:
            return False, ""
        ctx, in_prose = self._list_stack[-1], self._prose_depth > 0
        ctx["count"] += 1
        self._li_entries.append((ctx["kind"], [], in_prose))
        self._li_depth += 1
        if not in_prose:
            return True, ""
        return True, (f"{ctx['count']}. " if ctx["kind"] == "ol" else "• ")

    def handle_starttag(self, tag: str, attrs: List[Tuple[str, Optional[str]]]) -> None:
        tag = tag.lower()
        attrs_d = {k.lower(): (v or "") for k, v in attrs}
        classes = set(normalize_canvas_classes(attrs_d.get("class") or ""))
        hidden = "hidden" in attrs_d or "display:none" in (attrs_d.get("style") or "").replace(" ", "").lower()
        widget_key, widget_type = self._maybe_widget(attrs_d, classes)
        if tag == "a":
            self._record_link(attrs_d, hidden)
        if tag == "br":
            if self._skip_depth == 0 and self._chart_depth == 0:
                self.text_parts.append("\n"); self._append_prose("\n")
            return
        if tag in _VOID_TAGS: return
        if widget_type:
            self._widget_depth += 1; self._widget_types.append(widget_type); self._widget_keys.append(widget_key)
        skip_added, prose_added = tag in _SKIP_TAGS or hidden, "answer-prose" in classes
        if prose_added: self._prose_depth += 1
        chart_added = tag == "code" and "language-chart" in classes
        if chart_added:
            if self._chart_depth == 0: self._chart_buf = []
            self._chart_depth += 1
        li_added, li_marker = self._open_list_item(tag, skip_added)
        if skip_added: self._skip_depth += 1
        if tag in _BLOCK_TAGS and self._skip_depth == 0 and self._chart_depth == 0:
            self.text_parts.append("\n"); self._append_prose("\n")
        if li_marker and self._chart_depth == 0:
            self.text_parts.append(li_marker); self._append_prose(li_marker)
        self._stack.append((tag, skip_added, prose_added, chart_added, li_added, widget_type))

    def handle_startendtag(self, tag: str, attrs: List[Tuple[str, Optional[str]]]) -> None:
        self.handle_starttag(tag, attrs)
        if tag.lower() not in _VOID_TAGS: self.handle_endtag(tag)

    def handle_endtag(self, tag: str) -> None:
        tag = tag.lower()
        if tag == "br" or tag in _VOID_TAGS: return
        idx = next((i for i in range(len(self._stack) - 1, -1, -1)
                    if self._stack[i][0] == tag), None)
        if idx is None: return
        while len(self._stack) > idx:
            t, skip_added, prose_added, chart_added, li_added, widget_type = self._stack.pop()
            if skip_added: self._skip_depth -= 1
            if prose_added: self._prose_depth -= 1
            if widget_type:
                self._widget_depth -= 1
                if self._widget_types:
                    self._widget_types.pop(); self._widget_keys.pop()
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
                    raw = "".join(self._chart_buf)
                    self.chart_configs.append(raw)
                    if self._widget_keys:
                        self.widget_chart_configs.setdefault(self._widget_keys[-1], []).append(raw)
                    self._chart_buf = []
            if t in ("ul", "ol") and self._list_stack: self._list_stack.pop()
            if t in _BLOCK_TAGS and self._skip_depth == 0 and self._chart_depth == 0:
                self.text_parts.append("\n"); self._append_prose("\n")

    def handle_data(self, data: str) -> None:
        if not data: return
        if self._chart_depth > 0:
            self._chart_buf.append(data); return
        if self._skip_depth > 0: return
        self.text_parts.append(data); self._append_prose(data)
        if self._li_entries: self._li_entries[-1][1].append(data)

def parse_component_html(html: str) -> Dict[str, Any]:
    """Parse one component frame's HTML into widgets, links, prose and text."""
    parser = _ComponentParser()
    try:
        parser.feed(html or ""); parser.close()
    except Exception:  # noqa: BLE001 — malformed component HTML yields partial parse
        pass
    widget_keys = [k for k in parser._widget_order if k in parser.widgets]
    unique = lambda items: list(dict.fromkeys(items))
    return {
        "widgets": [parser.widgets[k] for k in widget_keys],
        "links": unique(parser.links),
        "visible_links": unique(parser.visible_links),
        "widget_links": [unique(parser.widget_links.get(k, [])) for k in widget_keys],
        "widget_prose": [_squash_text("".join(parser.widget_prose_parts.get(k, [])))
                         for k in widget_keys],
        "widget_snapshots": [list(parser.widget_snapshots.get(k, [])) for k in widget_keys],
        "widget_chart_configs": [list(parser.widget_chart_configs.get(k, []))
                                 for k in widget_keys],
        "story_links": unique(parser.story_links),
        "widget_story_links": [unique(parser.widget_story_links.get(k, []))
                               for k in widget_keys],
        "text": _squash_text("".join(parser.text_parts)),
        "answer_prose": _squash_text("".join(parser.prose_parts)),
        "chart_configs": parser.chart_configs,
        "ordered_items": parser.ordered_items,
        "unordered_items": parser.unordered_items,
    }

def _has_numeric_observation(values: Any) -> bool:
    return isinstance(values, list) and any(
        isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v) for v in values)

def _json_object(raw: Any) -> Optional[Dict[str, Any]]:
    if isinstance(raw, dict): return raw
    if not isinstance(raw, str): return None
    text = html.unescape(raw).strip()
    try: parsed = json.loads(text)
    except (TypeError, ValueError):
        start = text.find("{")
        if start < 0: return None
        try: parsed, _ = json.JSONDecoder().raw_decode(text, start)
        except ValueError: return None
    return parsed if isinstance(parsed, dict) else None

def _series_has_data(source: Any) -> bool:
    return (isinstance(source, dict) and isinstance(source.get("labels"), list)
            and bool(source["labels"]) and _has_numeric_observation(source.get("values")))

def _chart_config_has_data(raw: str) -> bool:
    cfg = _json_object(raw)
    if not isinstance(cfg, dict): return False
    data, chart = cfg.get("data"), cfg.get("chart")
    for source in (data, chart, cfg, data.get("chart") if isinstance(data, dict) else None):
        if not isinstance(source, dict): continue
        labels, datasets = source.get("labels"), source.get("datasets")
        if (isinstance(labels, list) and labels and isinstance(datasets, list) and datasets
                and all(isinstance(ds, dict) and _has_numeric_observation(ds.get("data"))
                        for ds in datasets)): return True
        if _series_has_data(source): return True
    return False

def _finance_snapshot_has_data(raw: str) -> bool:
    cfg = _json_object(raw)
    return isinstance(cfg, dict) and (_series_has_data(cfg) or (
        isinstance(cfg.get("snapshot"), dict) and _series_has_data(cfg["snapshot"])))

def _chart_widget_has_data(parsed: Dict[str, Any]) -> bool:
    for i, widget in enumerate(parsed["widgets"]):
        wtype = str(widget.get("type") or "").lower()
        if wtype in ("stock_card", "crypto_card"):
            if any(_finance_snapshot_has_data(raw) for raw in parsed["widget_snapshots"][i]):
                return True
        elif wtype in ("chart", "multi_chart"):
            if any(_chart_config_has_data(raw) for raw in parsed["widget_chart_configs"][i]):
                return True
    return False

def _recipe_widget_index(parsed: Dict[str, Any]) -> Optional[int]:
    widgets = parsed["widgets"]
    if not widgets: return None
    def label(w: Dict[str, Any]) -> str:
        return f"{w.get('id') or ''} {w.get('title') or ''}".lower()
    candidates = [i for i, w in enumerate(widgets)
                  if str(w.get("type") or "").lower() in ("data_card", "recipe") or "recipe" in label(w)]
    if not candidates: return None
    named = [i for i in candidates if "recipe" in label(widgets[i])]
    if len(named) == 1: return named[0]
    prose_list, scored = parsed["widget_prose"], []
    for i in candidates:
        if not prose_list[i].strip(): continue
        ing, steps = _recipe_sections(prose_list[i])
        scored.append((len(_substantive_ingredients(ing)) + len(_substantive_steps(steps)), i))
    if scored and max(scored)[0] > 0: return max(scored)[1]
    return named[0] if named else candidates[0] if len(candidates) == 1 else None

def _ordered_instruction_items(prose: str) -> List[str]:
    items, in_other = [], False
    for raw in prose.splitlines():
        line = raw.strip()
        if not line: continue
        if _STEP_HEADING_RE.match(line): in_other = False; continue
        if _OTHER_SECTION_RE.match(line): in_other = True; continue
        if _INGREDIENT_HEADING_RE.match(line): in_other = False
        match = _NUMBERED_STEP_LINE_RE.match(line)
        if match and not in_other:
            items.append(match.group(1).strip())
    if not items:
        return []
    quantified = sum(1 for item in items if re.match(r"^\s*(?:\d|[½¼¾⅓⅔])", item))
    if quantified * 2 >= len(items):
        return []
    if not any(_STEP_VERB_RE.match(_STEP_LABEL_PREFIX_RE.sub("", item))
               and len(item.split()) >= 3 for item in items):
        return []
    return items

def _recipe_material(parsed: Dict[str, Any],
                     index: Optional[int] = None) -> Tuple[List[str], List[str]]:
    """Recipe sections/substance from the selected recipe widget's prose."""
    if index is None: index = _recipe_widget_index(parsed)
    prose = parsed["widget_prose"][index] if index is not None else parsed["answer_prose"]
    ingredients, steps = _recipe_sections(prose)
    has_step_heading = any(_STEP_HEADING_RE.match(line) for line in prose.splitlines())
    if not has_step_heading and not _substantive_steps(steps):
        ordered = _ordered_instruction_items(prose)
        if ordered:
            steps = [f"{i}. {item}" for i, item in enumerate(ordered, 1)]
            ingredients = [line for line in ingredients if line not in set(steps)]
    bullets = [f"• {m.group(1).strip()}" for raw in prose.splitlines()
               if (m := _BULLET_LINE_RE.match(raw.strip()))]
    if bullets and not has_step_heading and not _substantive_ingredients(ingredients):
        ingredients = bullets
    return ingredients, steps

def _load_news_helpers():
    from app.news_builder_helpers import is_diagnostic_summary, is_shopping_deals_story
    return is_diagnostic_summary, is_shopping_deals_story


def _music_widget_has_payload(parsed: Dict[str, Any]) -> bool:
    for i, widget in enumerate(parsed["widgets"]):
        if str(widget.get("type") or "").lower() not in ("mini_music_player", "music_player"):
            continue
        snapshots = parsed["widget_snapshots"][i]
        if snapshots:
            for raw in snapshots:
                cfg = _json_object(raw)
                if not isinstance(cfg, dict):
                    continue
                if isinstance(cfg.get("tracks"), list) and any(cfg["tracks"]):
                    return True
                if any(isinstance(cfg.get(k), str) and cfg[k].strip()
                       for k in ("genre", "title", "query", "queueLabel", "queue_label")):
                    return True
            continue
        if str(widget.get("title") or "").strip().lower() not in _GENERIC_MUSIC_TITLES:
            return True
    return False

def _prompt_compare_entities(prompt: str) -> List[str]:
    match = _COMPARE_PAIR_RE.search(prompt or "")
    if not match:
        return []
    return [s for s in ((match.group(1) or match.group(3) or "").strip(),
                        (match.group(2) or match.group(4) or "").strip()) if s]

def _check_universal_gates(parsed: Dict[str, Any], chat_text: str, add) -> None:
    combined = "\n".join(x for x in (chat_text or "", parsed["text"] or "") if x)
    leak = _TOOL_LEAK_RE.search(combined)
    add("no_tool_leak", leak is None, f"leaked {leak.group(0)!r}" if leak else "clean")
    chat_clean = _clean_inline(chat_text)
    bad_reply = (
        (not chat_clean and not parsed["text"].strip() and not parsed["widgets"])
        or bool(chat_clean and _DEGENERATE_REPLY_RE.match(chat_clean))
        or bool(chat_clean and not parsed["widgets"] and _SEARCH_FRAGMENT_RE.match(chat_clean)))
    add("no_degenerate_reply", not bad_reply,
        f"degenerate reply: {chat_clean[:60]!r}" if bad_reply else "ok")
    truncated = bool(chat_clean and (_TRUNCATED_ELLIPSIS_RE.search(chat_clean)
                                     or _TRUNCATED_MIDWORD_RE.search(chat_clean)))
    add("no_truncated_clause", not truncated,
        f"truncated ending: {chat_clean[-40:]!r}" if truncated else "complete")

def _check_widget_restrictions(wtypes: List[str], prose_chars: int,
                               forbidden_widgets: Iterable[str],
                               forbid_bare_widgets: Iterable[str], add) -> None:
    forbid = {str(w).strip().lower() for w in (forbidden_widgets or ()) if str(w).strip()}
    if forbid:
        found = sorted({t for t in wtypes if t in forbid})
        add("no_forbidden_widget", not found,
            f"forbidden widgets rendered: {found}" if found else "none")
    bare_forbid = {str(w).strip().lower() for w in (forbid_bare_widgets or ()) if str(w).strip()}
    if bare_forbid:
        only_bare = bool(wtypes) and all(t in bare_forbid for t in wtypes) and prose_chars < 120
        add("no_bare_widget_hijack", not only_bare,
            f"bare widget hijack: {wtypes} with {prose_chars} prose chars" if only_bare else "ok")


def _check_recipe_gates(parsed: Dict[str, Any], add) -> Dict[str, int]:
    recipe_index = _recipe_widget_index(parsed)
    ingredients, steps = _recipe_material(parsed, recipe_index)
    ing, stp = _substantive_ingredients(ingredients), _substantive_steps(steps)
    add("ingredients", len(ing) >= 2, f"{len(ing)} substantive ingredient entries")
    add("steps", len(stp) >= 3, f"{len(stp)} substantive step entries")
    quantified = [entry for entry in ing if _QUANTITY_RE.search(entry)]
    has_measurements = len(ing) >= 2 and len(quantified) >= 2 and len(quantified) * 2 >= len(ing)
    add("ingredient_measurements", has_measurements,
        f"{len(quantified)}/{len(ing)} ingredients with measurements")
    bake_ok = _recipe_bake_is_complete(ing, stp)
    add("bake_complete", bake_ok, "complete" if bake_ok else "missing oven temp/time or measurements")
    ref_links = (parsed["widget_links"][recipe_index]
                 if recipe_index is not None else parsed["visible_links"])
    add("reference_links", len(ref_links) >= 2, f"{len(ref_links)} distinct reference links")
    return {"ingredients": len(ing), "steps": len(stp)}


def _check_news_gates(
    parsed: Dict[str, Any],
    widgets: List[Dict[str, str]],
    wtypes: List[str],
    chat_text: str,
    add,
) -> Tuple[List[str], List[str], int]:
    story_links = news_story_links(widgets, parsed["widget_story_links"])
    publisher_links = [u for u in story_links if not _is_google_news_stub(u)]
    stub_links = [u for u in story_links if _is_google_news_stub(u)]
    news_indices = news_widget_indices(widgets)
    summary = "\n".join(parsed["widget_prose"][i] for i in news_indices
                        if i < len(parsed["widget_prose"])).strip()
    chat = _clean_inline(chat_text)
    if chat and len(chat) > len(summary):
        summary = chat
    summary_chars = len(_clean_inline(summary))
    is_news_card = any(t in ("data_card", "news", "news_card", "data_feed") or "news" in t for t in wtypes)
    add("summary_120", summary_chars >= 120, f"summary {summary_chars} chars (need >=120)")
    add("links_3", len(publisher_links) >= 3,
        f"{len(publisher_links)} publisher links on story rows (need >=3; {len(stub_links)} stubs)")
    add("no_stub_links", len(stub_links) == 0, f"{len(stub_links)} Google News stub links")
    is_diagnostic_summary, is_shopping_deals_story = _load_news_helpers()
    news_text = "\n".join(x for x in (summary, parsed["text"], chat_text) if x)
    has_diag = is_diagnostic_summary(news_text)
    add("no_diagnostic_refusal", not has_diag,
        "diagnostic refusal text detected" if has_diag else "clean")
    lines = [line.strip() for line in parsed["text"].splitlines() if line.strip()]
    deals = [line for line in lines if is_shopping_deals_story({"title": line})]
    add("no_shopping_listicle", not deals,
        f"shopping listicle detected: {deals[0][:60]!r}" if deals else "clean")
    add("data_card_widget", is_news_card, f"widget types: {wtypes or ['none']}")
    return publisher_links, stub_links, summary_chars


def _check_comparison_gates(
    prompt: str,
    parsed: Dict[str, Any],
    wtypes: List[str],
    chat_text: str,
    expected_entities: Iterable[str],
    add,
) -> None:
    comp_types = {"versus_card", "data_card", "table", "multi_chart", "chart", "stock_card"}
    has_widget = any(t in comp_types for t in wtypes)
    add("comparison_widget", has_widget, f"widget types: {wtypes or ['none']}")
    entities = [e.strip() for e in (expected_entities or ()) if str(e).strip()]
    if not entities:
        entities = _prompt_compare_entities(prompt)
    haystack = f"{parsed['text']}\n{parsed['answer_prose']}\n{chat_text}".lower()
    missing = [e for e in entities if e.lower() not in haystack]
    add("comparison_entities", bool(entities) and not missing,
        f"missing entities: {missing}" if missing else f"matched {entities}")
    body_text = _clean_inline(parsed["text"] or parsed["answer_prose"])
    verdict_only = "not enough comparison data" in body_text.lower()
    substantive = (not verdict_only) and (
        len(body_text) >= 160
        or len(parsed["ordered_items"]) + len(parsed["unordered_items"]) >= 2
        or len([line for line in parsed["text"].splitlines() if line.strip()]) >= 6
    )
    add("comparison_substance", substantive,
        f"{len(body_text)} chars rendered" + (" (verdict-only fallback)" if verdict_only else ""))


def _check_expected_entities(parsed: Dict[str, Any], widgets: List[Dict[str, str]],
                             chat_text: str, expected_entities: Iterable[str], add) -> None:
    entities = [str(e).strip() for e in (expected_entities or ()) if str(e).strip()]
    if not entities:
        return
    meta = " ".join(
        [f"{w.get('id') or ''} {w.get('title') or ''}" for w in widgets]
        + [raw for group in parsed["widget_snapshots"] for raw in group]
        + [raw for group in parsed["widget_chart_configs"] for raw in group]
    )
    haystack = f"{parsed['text']}\n{parsed['answer_prose']}\n{chat_text}\n{meta}".lower()
    missing = [e for e in entities if e.lower() not in haystack]
    add("expected_entities", not missing,
        f"missing entities: {missing}" if missing else f"matched {entities}")


def _check_general_gates(
    kind: str,
    prompt: str,
    parsed: Dict[str, Any],
    wtypes: List[str],
    chat_text: str,
    add,
) -> int:
    body = _clean_inline(parsed["answer_prose"] or parsed["text"] or chat_text)
    body_chars = len(body)
    if kind == "multi_intent":
        has_multi_widgets = len(set(wtypes)) >= 2
        ok = has_multi_widgets or body_chars >= 120
        add("substantive_answer", ok, f"{len(set(wtypes))} widget types, {body_chars} chars")
    else:
        add("substantive_answer", body_chars >= 120, f"{body_chars} chars (need >=120)")
    if kind == "negation" and re.search(r"\b(?:music|jazz|song|play)\b", prompt or "", re.I):
        has_player = any(t in ("mini_music_player", "music_player") for t in wtypes)
        add("negation_respected", not has_player,
            "music player hijacked negated prompt" if has_player else "ok")
    return body_chars


def score_quality(
    prompt: str,
    component_html: str = "",
    chat_text: str = "",
    *,
    expected_kind: Optional[str] = None,
    expected_entities: Optional[Iterable[str]] = None,
    forbidden_widgets: Optional[Iterable[str]] = None,
    forbid_bare_widgets: Optional[Iterable[str]] = None,
) -> Dict[str, Any]:
    """Pure quality verdict for one prompt from component HTML + chat text."""
    kind = (expected_kind or "").strip().lower() or classify_prompt(prompt)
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
    _check_universal_gates(parsed, chat_text, add)
    prose_chars = len(_clean_inline(parsed["answer_prose"] or parsed["text"] or chat_text))
    _check_widget_restrictions(
        wtypes, prose_chars, forbidden_widgets or (), forbid_bare_widgets or (), add)
    recipe_counts, summary_chars, chart_data = {"ingredients": 0, "steps": 0}, 0, False
    if kind == "recipe":
        recipe_counts = _check_recipe_gates(parsed, add)
    elif kind == "news":
        publisher_links, stub_links, summary_chars = _check_news_gates(
            parsed, widgets, wtypes, chat_text, add)
    elif kind == "chart":
        chart_widgets = [t for t in wtypes if t in ("chart", "multi_chart", "stock_card", "crypto_card")]
        chart_data = _chart_widget_has_data(parsed)
        add("chart_widget", bool(chart_widgets), f"widget types: {wtypes or ['none']}")
        add("chart_has_data", chart_data, f"chart data detected: {'yes' if chart_data else 'no'}")
    elif kind == "music":
        has_player = any(t in ("mini_music_player", "music_player") for t in wtypes)
        add("mini_music_player_widget", has_player, f"widget types: {wtypes or ['none']}")
        has_payload = _music_widget_has_payload(parsed)
        add("music_payload", has_payload, "payload present" if has_payload else "empty music payload")
    elif kind == "comparison":
        _check_comparison_gates(prompt, parsed, wtypes, chat_text, expected_entities or (), add)
    elif kind in ("general", "negation", "research", "multi_intent"):
        summary_chars = _check_general_gates(kind, prompt, parsed, wtypes, chat_text, add)
    if kind != "comparison" and expected_entities:
        _check_expected_entities(parsed, widgets, chat_text, expected_entities, add)
    return {
        "kind": kind, "passed": all(c["passed"] for c in checks), "checks": checks,
        "metrics": {
            "widgets": widgets, "link_count": len(links), "links": links[:20],
            "publisher_link_count": len(publisher_links), "stub_link_count": len(stub_links),
            "answer_prose_chars": len(parsed["answer_prose"]), "summary_chars": summary_chars,
            "recipe": recipe_counts, "chart_configs": len(parsed["chart_configs"]),
            "chart_data": chart_data,
        },
    }
