"""Pure (network-free) helpers for the JARVIS sweet test: SSE parsing, timing
breakdown, component HTML parsing and quality scoring. Stdlib only."""
from __future__ import annotations

import html
import json
import re
from html.parser import HTMLParser
from typing import Any, Dict, Iterable, List, Optional, Tuple

STANDARD_PROMPTS = [
    "give me a pizza recipe",
    "give me a chicken pot pie recipe",
    "news for the day please",
    "show me a chart of bitcoin price",
    "play some jazz",
]
RECIPE_RE = re.compile(r"\b(?:recipe|recipes)\b", re.I)
NEWS_RE = re.compile(r"\b(?:news|headlines?)\b", re.I)
CHART_RE = re.compile(r"\b(?:chart|charts|graph|graphs|plot|plots)\b", re.I)
MUSIC_RE = re.compile(r"\b(?:play|music|song|songs|jazz|radio)\b", re.I)


def classify_prompt(prompt: str) -> str:
    """Map an utterance to one of the standard quality buckets."""
    text = prompt or ""
    if RECIPE_RE.search(text):
        return "recipe"
    if CHART_RE.search(text):
        return "chart"
    if NEWS_RE.search(text):
        return "news"
    if MUSIC_RE.search(text):
        return "music"
    return "other"


def parse_sse_stream(timed_lines: Iterable[Tuple[float, str]]) -> List[Dict[str, Any]]:
    """Parse ``(monotonic_ts, line)`` pairs into SSE JSON events with ``t`` stamps.

    Non-data lines, keep-alives, comments and malformed JSON are ignored.
    """
    events: List[Dict[str, Any]] = []
    for t, line in timed_lines:
        if not isinstance(line, str):
            continue
        stripped = line.strip()
        if not stripped.startswith("data:"):
            continue
        payload = stripped[5:].strip()
        if not payload:
            continue
        try:
            parsed = json.loads(payload)
        except (TypeError, ValueError):
            continue
        if not isinstance(parsed, dict):
            continue
        ev = dict(parsed)
        ev["t"] = t
        events.append(ev)
    return events


def _delta_ms(end: Optional[float], start_ts: Optional[float]) -> Optional[float]:
    if end is None or start_ts is None:
        return None
    return round(max(0.0, end - start_ts) * 1000.0, 1)


def summarize_timings(
    events: List[Dict[str, Any]],
    t0: float,
    t_end: Optional[float] = None,
) -> Dict[str, Optional[float]]:
    """Latency markers + phase breakdown in ms relative to ``t0``.

    planning: t0 -> first tool_call (or first widget/chunk/done if no tools).
    tool_exec: first tool_call/status(tool) -> first post-tool frame.
    hydration_render: first component -> next status/chunk/done stamp.
    compose: composing status (else component/tool start) -> first chunk after.
    stream: first chunk after compose start -> done.
    """
    def idx(pred) -> Optional[int]:
        return next((i for i, e in enumerate(events) if pred(e)), None)

    def ts(i: Optional[int]) -> Optional[float]:
        return events[i]["t"] if i is not None else None

    i_tc = idx(lambda e: e.get("type") == "tool_call")
    i_ts = idx(lambda e: e.get("type") == "status" and e.get("phase") == "tool")
    i_comp = idx(lambda e: e.get("type") in ("component", "canvas_diff"))
    i_comp_ph = idx(lambda e: e.get("type") == "status" and e.get("phase") == "composing")
    i_chunk = idx(lambda e: e.get("type") == "chunk")
    i_done = idx(lambda e: e.get("type") == "done")
    i_err = idx(lambda e: e.get("type") == "error")

    last_t = events[-1]["t"] if events else None
    done_t = ts(i_done)
    total_t = t_end if t_end is not None else (done_t if done_t is not None else last_t)

    first_marker = next(
        (ts(i) for i in (i_tc, i_comp, i_chunk, i_done, i_err) if i is not None),
        None,
    )
    planning_ms = _delta_ms(first_marker, t0)

    i_tool_start = i_tc if i_tc is not None else i_ts
    tool_exec_ms: Optional[float] = None
    if i_tool_start is not None:
        end_ts = None
        for ev in events[i_tool_start + 1:]:
            if ev.get("type") in ("component", "canvas_diff", "chunk", "done", "error"):
                end_ts = ev["t"]
                break
            if ev.get("type") == "status" and ev.get("phase") == "composing":
                end_ts = ev["t"]
                break
        tool_exec_ms = _delta_ms(end_ts, ts(i_tool_start))

    hydration_render_ms: Optional[float] = None
    if i_comp is not None:
        for ev in events[i_comp + 1:]:
            if ev.get("type") == "status" or ev.get("type") in ("chunk", "done", "error"):
                hydration_render_ms = _delta_ms(ev["t"], ts(i_comp))
                break

    if i_comp_ph is not None:
        compose_start_ts, compose_start_idx = ts(i_comp_ph), i_comp_ph
    elif i_comp is not None:
        compose_start_ts, compose_start_idx = ts(i_comp), i_comp
    elif i_tool_start is not None:
        compose_start_ts, compose_start_idx = ts(i_tool_start), i_tool_start
    else:
        compose_start_ts = first_marker if first_marker is not None else t0
        compose_start_idx = -1

    i_chunk_after = next(
        (i for i in range(compose_start_idx + 1, len(events)) if events[i].get("type") == "chunk"),
        None,
    )
    compose_end_ts = (
        ts(i_chunk_after)
        if i_chunk_after is not None
        else (done_t if done_t is not None else total_t)
    )
    compose_ms = _delta_ms(compose_end_ts, compose_start_ts)
    stream_ms = (
        _delta_ms(done_t if done_t is not None else total_t, ts(i_chunk_after))
        if i_chunk_after is not None
        else None
    )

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


_VOID_TAGS = {
    "area", "base", "br", "col", "embed", "hr", "img", "input", "link",
    "meta", "param", "source", "track", "wbr",
}
_BLOCK_TAGS = {
    "p", "div", "li", "ul", "ol", "h1", "h2", "h3", "h4", "h5", "h6", "br",
    "tr", "table", "section", "article", "header", "footer", "blockquote",
    "pre", "hr",
}
_SKIP_TAGS = {"script", "style", "template", "svg", "noscript"}
_WIDGET_CLASSES = {"widget-container", "glass-card", "canvas-widget"}


def _clean_inline(text: str) -> str:
    return re.sub(r"\s+", " ", text or "").strip()


def _squash_text(raw: str) -> str:
    return "\n".join(
        line for line in (_clean_inline(x) for x in (raw or "").splitlines()) if line
    )


def _infer_widget_type(attrs: Dict[str, str], classes: set) -> str:
    for cls, wtype in (
        ("data-card", "data_card"), ("chart-widget", "chart"),
        ("stock-card", "stock_card"), ("crypto-card", "crypto_card"),
        ("youtube-player", "youtube_player"), ("music-player", "mini_music_player"),
        ("music-card", "mini_music_player"),
    ):
        if cls in classes:
            return wtype
    xdata = (attrs.get("x-data") or "").lower()
    if "music" in xdata or "walkman" in xdata:
        return "mini_music_player"
    if "chart" in xdata:
        return "chart"
    return "widget"


class _ComponentParser(HTMLParser):
    """Stdlib-only parser extracting widgets, links, prose, lists and text."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self._stack: List[Tuple[str, bool, bool, bool, bool]] = []
        self._skip_depth = 0
        self._prose_depth = 0
        self._chart_depth = 0
        self._chart_buf: List[str] = []
        self._list_stack: List[str] = []
        self._li_entries: List[Tuple[str, List[str]]] = []
        self.chart_configs: List[str] = []
        self.ordered_items: List[str] = []
        self.unordered_items: List[str] = []
        self.widgets: Dict[str, Dict[str, str]] = {}
        self._widget_order: List[str] = []
        self.links: List[str] = []
        self.text_parts: List[str] = []
        self.prose_parts: List[str] = []

    def _maybe_widget(self, attrs: Dict[str, str], classes: set) -> None:
        wid = (attrs.get("id") or "").strip()
        wt_attr = (attrs.get("data-widget-type") or "").strip()
        is_widget = bool(wt_attr) or bool(classes & _WIDGET_CLASSES) or wid.startswith("widget-")
        if not is_widget:
            return
        wtype = wt_attr or _infer_widget_type(attrs, classes)
        title = (attrs.get("data-widget-title") or attrs.get("data-title") or "").strip()
        key = wid or f"__anon_{len(self._widget_order)}"
        if key in self.widgets:
            if wtype:
                self.widgets[key]["type"] = wtype
            if title:
                self.widgets[key]["title"] = title
        else:
            self.widgets[key] = {"id": wid, "type": wtype, "title": title}
            self._widget_order.append(key)

    def handle_starttag(self, tag: str, attrs: List[Tuple[str, Optional[str]]]) -> None:
        tag = tag.lower()
        attrs_d = {k.lower(): (v or "") for k, v in attrs}
        classes = set((attrs_d.get("class") or "").lower().split())
        style_hidden = "display:none" in (attrs_d.get("style") or "").replace(" ", "").lower()
        self._maybe_widget(attrs_d, classes)
        if tag == "a":
            href = (attrs_d.get("href") or "").strip()
            if href.lower().startswith(("http://", "https://")):
                self.links.append(href)
        if tag == "br":
            if self._skip_depth == 0 and self._chart_depth == 0:
                self.text_parts.append("\n")
            return
        if tag in _VOID_TAGS:
            return
        skip_added = tag in _SKIP_TAGS or style_hidden
        prose_added = "answer-prose" in classes
        if prose_added:
            self._prose_depth += 1
        chart_added = tag == "code" and "language-chart" in classes
        if chart_added:
            if self._chart_depth == 0:
                self._chart_buf = []
            self._chart_depth += 1
        if tag in ("ul", "ol"):
            self._list_stack.append("ol" if tag == "ol" else "ul")
        li_added = tag == "li" and bool(self._list_stack) and self._skip_depth == 0 and not skip_added
        if li_added:
            self._li_entries.append((self._list_stack[-1], []))
        if skip_added:
            self._skip_depth += 1
        if tag in _BLOCK_TAGS and self._skip_depth == 0 and self._chart_depth == 0:
            self.text_parts.append("\n")
        self._stack.append((tag, skip_added, prose_added, chart_added, li_added))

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
            t, skip_added, prose_added, chart_added, li_added = self._stack.pop()
            if skip_added:
                self._skip_depth -= 1
            if prose_added:
                self._prose_depth -= 1
            if li_added and self._li_entries:
                kind, buf = self._li_entries.pop()
                item = _clean_inline("".join(buf))
                if item:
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
    widgets = [parser.widgets[k] for k in parser._widget_order if k in parser.widgets]
    return {
        "widgets": widgets,
        "links": list(dict.fromkeys(parser.links)),
        "text": _squash_text("".join(parser.text_parts)),
        "answer_prose": _squash_text("".join(parser.prose_parts)),
        "chart_configs": parser.chart_configs,
        "ordered_items": parser.ordered_items,
        "unordered_items": parser.unordered_items,
    }


_ING_RE = re.compile(r"^\s*(?:#+\s*)?(?:ingredients?)\s*:?\s*(.*)$", re.I)
_STEP_RE = re.compile(
    r"^\s*(?:#+\s*)?(?:steps?|method|instructions?|directions?|preparation)\s*:?\s*(.*)$", re.I
)
_OTHER_RE = re.compile(
    r"^\s*(?:#+\s*)?(?:notes?|tips?|nutrition|serves?|servings?|yield|source|sources|"
    r"links?|more|equipment|references?)\b.*$", re.I
)
_BULLET_RE = re.compile(r"^\s*(?:[-*•]|\d+[.)])\s+")


def _extract_recipe_sections(text: str) -> Tuple[List[str], List[str]]:
    lines = [line.strip() for line in (text or "").splitlines() if line.strip()]
    ingredients: List[str] = []
    steps: List[str] = []
    state: Optional[str] = None
    for line in lines:
        m_ing, m_stp = _ING_RE.match(line), _STEP_RE.match(line)
        if m_ing or m_stp:
            state = "ingredients" if m_ing else "steps"
            inline = (m_ing or m_stp).group(1).strip()
            if inline:
                parts = [p.strip() for p in re.split(r"[,;]", inline)] if state == "ingredients" else [inline]
                (ingredients if state == "ingredients" else steps).extend(parts)
            continue
        if _OTHER_RE.match(line):
            state = None
            continue
        if state is not None:
            entry = _BULLET_RE.sub("", line).strip("*_ ").strip()
            (ingredients if state == "ingredients" else steps).append(entry)
    return ingredients, steps


def _substantive_ingredients(entries: List[str]) -> List[str]:
    return [e for e in entries if len(e) >= 3 and re.search(r"[A-Za-z]", e) and not e.lower().startswith("see ")]


def _substantive_steps(entries: List[str]) -> List[str]:
    return [e for e in entries if len(e) >= 8 and len(re.findall(r"[A-Za-z]{2,}", e)) >= 2]


def _strip_sources_text(text: str) -> str:
    out: List[str] = []
    for line in (text or "").splitlines():
        if _OTHER_RE.match(line):
            break
        out.append(line)
    return "\n".join(out)


def _chart_config_has_data(raw: str) -> bool:
    try:
        cfg = json.loads(raw)
    except (TypeError, ValueError):
        return False
    data = cfg.get("data") if isinstance(cfg, dict) else None
    if not isinstance(data, dict):
        return False
    labels, datasets = data.get("labels"), data.get("datasets")
    if (
        isinstance(labels, list)
        and labels
        and isinstance(datasets, list)
        and any(
            isinstance(ds, dict) and isinstance(ds.get("data"), list) and len(ds["data"]) > 0
            for ds in datasets
        )
    ):
        return True
    for source in (data, cfg):
        src_labels, values = source.get("labels"), source.get("values")
        if isinstance(src_labels, list) and src_labels and isinstance(values, list) and values:
            return True
    return False


def score_quality(prompt: str, component_html: str = "", chat_text: str = "") -> Dict[str, Any]:
    """Pure quality verdict for one prompt from component HTML + chat text."""
    kind = classify_prompt(prompt)
    parsed = parse_component_html(component_html)
    widgets = parsed["widgets"]
    wtypes = [str(w.get("type") or "").lower() for w in widgets]
    links, text = parsed["links"], parsed["text"]
    checks: List[Dict[str, Any]] = []

    def add(name: str, ok: bool, detail: str) -> None:
        checks.append({"name": name, "passed": bool(ok), "detail": detail})

    recipe_counts = {"ingredients": 0, "steps": 0}
    summary_chars, chart_data = 0, False

    if kind == "recipe":
        ingredients, steps = _extract_recipe_sections(text)
        has_step_heading = bool(re.search(
            r"(?im)^\s*(?:#+\s*)?(?:steps?|method|instructions?|directions?|preparation)\b", text
        ))
        if not has_step_heading and len(parsed["ordered_items"]) >= 3:
            steps = parsed["ordered_items"]
            if re.search(r"\bingredients?\b", text, re.I):
                ingredients = parsed["unordered_items"] or ingredients
        ing, stp = _substantive_ingredients(ingredients), _substantive_steps(steps)
        recipe_counts = {"ingredients": len(ing), "steps": len(stp)}
        add("ingredients", len(ing) >= 2, f"{len(ing)} substantive ingredient entries")
        add("steps", len(stp) >= 3, f"{len(stp)} substantive step entries")
        add("reference_links", len(links) >= 2, f"{len(links)} distinct reference links")
    elif kind == "news":
        summary = parsed["answer_prose"].strip()
        chat = _clean_inline(chat_text)
        if chat and len(chat) > len(summary):
            summary = chat
        if not summary:
            summary = _strip_sources_text(text)
        summary_chars = len(_clean_inline(summary))
        is_news_card = any(t in ("data_card", "news", "news_card", "data_feed") or "news" in t for t in wtypes)
        add("summary_120", summary_chars >= 120, f"summary {summary_chars} chars (need >=120)")
        add("links_3", len(links) >= 3, f"{len(links)} distinct links (need >=3)")
        add("data_card_widget", is_news_card, f"widget types: {wtypes or ['none']}")
    elif kind == "chart":
        chart_widgets = [t for t in wtypes if t in ("chart", "multi_chart", "stock_card", "crypto_card")]
        chart_data = any(_chart_config_has_data(raw) for raw in parsed["chart_configs"])
        unescaped_html = html.unescape(component_html or "")
        embedded = bool(
            re.search(r'"values"\s*:\s*\[[^\]]*\d', unescaped_html)
            and re.search(r'"labels"\s*:\s*\[\s*[^\]\s]', unescaped_html)
        )
        has_data = chart_data or (any(t in ("stock_card", "crypto_card") for t in chart_widgets) and embedded)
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
            "answer_prose_chars": len(parsed["answer_prose"]),
            "summary_chars": summary_chars,
            "recipe": recipe_counts,
            "chart_configs": len(parsed["chart_configs"]),
            "chart_data": chart_data,
        },
    }
