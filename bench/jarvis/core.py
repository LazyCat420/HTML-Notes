"""Pure (network-free) helpers for the JARVIS sweet test: SSE parsing, timing
breakdown, component HTML parsing and quality scoring. Shared stdlib-only app helpers are imported."""
from __future__ import annotations

import html
import json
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
from app.presentation.sse.parse import parse_sse_data_line  # noqa: E402 — repo root added for direct execution
from app.recipe_text import (  # noqa: E402 — repo root added for direct execution
    _STEP_HEADING_RE, _recipe_sections, _substantive_ingredients, _substantive_steps, _text_is_explicit_cooking_request)

STANDARD_PROMPTS = [
    "give me a pizza recipe",
    "give me a chicken pot pie recipe",
    "news for the day please",
    "show me a chart of bitcoin price",
    "play some jazz",
]
_NEWS_WORD_RE = re.compile(r"\b(?:news|headlines?)\b", re.I)
_NEWS_EXCLUDE_RE = re.compile(r"\b(?:video|youtube|live|weather|wikipedia|score|scores)\b", re.I)
_FINANCE_NEWS_RE = re.compile(
    r"\b(?:stock|stocks|share|shares|ticker|equity|equities|nasdaq|nyse|dow|s&p|"
    r"market|markets|finance|financial|invest|investing|earnings|price|prices|"
    r"crypto|bitcoin|ethereum)\b", re.I)
_RECIPE_FOLLOWUP_RE = re.compile(
    r"\b(?:this|that|these|those|it|same|previous|earlier|above|again)\b"
    r"|\b(?:make|turn|change|adjust|modify|edit|update|fix|remove|add|reduce|cut|"
    r"swap|replace|substitute|double|halve|use)\b[^.?!]{0,30}\b(?:recipe|dish|meal|it|that|this)\b", re.I)
_MUSIC_VERB_RE = re.compile(r"^\s*(?:please\s+)?(?:play|put\s+on|listen\s+to|start)\b", re.I)
_MUSIC_EXCLUDE_RE = re.compile(r"\b(?:videos?|youtube(?!\s+likes)|watch|movies?|trailers?|clips?)\b", re.I)
_MUSIC_FAVORITES_RE = re.compile(r"\b(?:favorites?|favourites?|liked\s+songs?|my\s+likes)\b", re.I)
_MUSIC_FILLER_RE = re.compile(
    r"\b(?:some|any|my|the|a|an|please|now|all|from|of|on|in|songs?|tracks?|music|radio|"
    r"stations?|playlists?|named|called|smart\s*mix|smartmix|mix|local(?:ly)?|library)\b", re.I)
_CHART_WORD_RE = re.compile(r"\b(?:chart|charts|graph|graphs|plot|plots)\b", re.I)
_PRICE_WORD_RE = re.compile(r"\b(?:price|prices)\b", re.I)
_CRYPTO_RE = re.compile(
    r"\b(?:crypto\w*|bitcoin|btc|ethereum|eth|solana|dogecoin|doge|xrp|cardano|chainlink|ripple|"
    r"litecoin|polkadot|avalanche|avax|uniswap|tether|usdt|usdc|polygon|matic|tron|trx|monero|xmr|"
    r"shiba|pepe|bonk)\b", re.I)
_STOCK_WORD_RE = re.compile(
    r"\b(?:stock|stocks|share|shares|share\s+price|ticker|equity|equities|nasdaq|nyse|dow|s&p|"
    r"wall\s+street)\b", re.I)
_CASHTAG_RE = re.compile(r"\$[A-Za-z]{1,5}\b")
_TICKER_TOKEN_RE = re.compile(r"\b[A-Z]{3,5}\b")
_TICKER_WORDS_RE = re.compile(
    r"\b(?:nvda|tsla|aapl|msft|googl|goog|amzn|meta|amd|intc|nflx|spy|qqq|btc|eth)\b", re.I)
_TICKER_FILLER = frozenset(
    "AND ARE CAN CHART FOR GET GIVE HOW LATEST MARKET ME MUSIC NEWS NOT PLEASE "
    "PLAY PRICE SHOW SPORTS STOCK THE TODAY TOP WHAT WEATHER WHO WHY YOU".split())
_CHART_EDIT_RE = re.compile(
    r"\b(?:edit|restyle|recolor|recolour|resize|redesign|styl(?:e|ing)|colou?rs?|fonts?|themes?|"
    r"legends?|axis|axes|labels?|titles?|tooltips?|gridlines?|smooth(?:ing)?|save|export|download|"
    r"delete|remove|hide|rename|sort|zoom)\b|\b(?:update|change|fix|modify)\b[^.?!]{0,25}\b"
    r"(?:chart|graph|plot|it|this|that|colou?r|style|title|axis|legend|label|range)\b"
    r"|\badd\b[^.?!]{0,25}\b(?:legend|label|title|axis|colou?r|line|series|data|chart|graph|plot)\b", re.I)
_CHART_COMPOUND_RE = re.compile(
    r"\b(?:also|plus|as\s+well\s+as)\b|\b(?:and|then)\b[^.?!]{0,30}\b"
    r"(?:play|news|weather|notes?|lists?|videos?|songs?|music|recipes?|remind\w*|"
    r"email|scores?|calendar|search|maps?)\b", re.I)
_NONFIN_CHART_RE = re.compile(
    r"\b(?:expenses?|budget|spending|sales|revenue|profits?|population|temperatures?|weather|"
    r"climate|emissions?|gdp|cpu|ram|memory|disk|bandwidth|latency|battery|calories|weight|"
    r"fitness|workouts?|sleep|study|students?|grades?|scores?|views?|followers?|subscribers?|"
    r"traffic|website|seo|growth|timeline|plan|schedule|process|workflow|hierarchy|family|tree|"
    r"network|mind\s*map|org(?:anization)?|function|equation|math|sine|cosine|sin|cos|tan|salary|"
    r"rent|debt|savings|income|pollution|rainfall|market\s+share)\b", re.I)

def _is_news_prompt(text: str) -> bool:
    return bool(_NEWS_WORD_RE.search(text) and not _NEWS_EXCLUDE_RE.search(text)
                and not _FINANCE_NEWS_RE.search(text))

def _is_recipe_prompt(text: str) -> bool:
    return bool(_text_is_explicit_cooking_request(text) and not _RECIPE_FOLLOWUP_RE.search(text or ""))

def _is_music_prompt(text: str) -> bool:
    verb = _MUSIC_VERB_RE.match(text)
    if not verb or _MUSIC_EXCLUDE_RE.search(text):
        return False
    rest = text[verb.end():].strip()
    if not rest:
        return False
    if _MUSIC_FAVORITES_RE.search(rest):
        return True
    return bool(re.search(r"[a-z0-9]", _MUSIC_FILLER_RE.sub(" ", rest), re.I))

def _has_ticker_token(text: str) -> bool:
    if _CASHTAG_RE.search(text) or _TICKER_WORDS_RE.search(text):
        return True
    if not text or text.isupper():
        return False
    return any(tok not in _TICKER_FILLER for tok in _TICKER_TOKEN_RE.findall(text))

def _is_chart_prompt(text: str) -> bool:
    if not (_CHART_WORD_RE.search(text) or _PRICE_WORD_RE.search(text)):
        return False
    if _CHART_EDIT_RE.search(text) or _CHART_COMPOUND_RE.search(text) or _NONFIN_CHART_RE.search(text):
        return False
    return bool(_STOCK_WORD_RE.search(text) or _CRYPTO_RE.search(text) or _has_ticker_token(text))

def classify_prompt(prompt: str) -> str:
    """Map an utterance to one of the supported skill buckets, or ``other``."""
    text = prompt or ""
    if _is_news_prompt(text):
        return "news"
    if _is_recipe_prompt(text):
        return "recipe"
    if _is_music_prompt(text):
        return "music"
    if _is_chart_prompt(text):
        return "chart"
    return "other"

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

def summarize_timings(
    events: List[Dict[str, Any]],
    t0: float,
    t_end: Optional[float] = None,
) -> Dict[str, Optional[float]]:
    """Latency markers + observable phase intervals in ms relative to ``t0``.

    planning: t0 -> first tool_call/component/chunk/done/error.
    tool_exec: first tool_call/status(tool) -> first post-tool frame.
    hydration_render: only an explicit status 'rendering'/'hydrating' -> component;
    otherwise unavailable (None). A component->next-event gap is not hydration.
    compose: explicit 'composing' status (else component/tool start) -> next chunk.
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
    def phase(e: Dict[str, Any]) -> str:
        return str(e.get("phase") or "").lower()
    i_tc = idx(lambda e: e.get("type") == "tool_call")
    i_ts = idx(lambda e: e.get("type") == "status" and phase(e) == "tool")
    i_comp = idx(lambda e: e.get("type") in ("component", "canvas_diff"))
    i_comp_ph = idx(lambda e: e.get("type") == "status" and phase(e) == "composing")
    i_render = idx(lambda e: e.get("type") == "status" and phase(e) in ("rendering", "hydrating", "hydration"))
    i_chunk = idx(lambda e: e.get("type") == "chunk")
    i_done = idx(lambda e: e.get("type") == "done")
    i_err = idx(lambda e: e.get("type") == "error")
    last_t = events[-1].get("t")
    done_t = ts(i_done)
    total_t = t_end if t_end is not None else (done_t if done_t is not None else last_t)
    first_marker = next((ts(i) for i in (i_tc, i_comp, i_chunk, i_done, i_err) if i is not None), None)
    planning_ms = _delta_ms(first_marker, t0)
    i_tool_start = i_tc if i_tc is not None else i_ts
    tool_exec_ms: Optional[float] = None
    if i_tool_start is not None:
        end_ts = None
        for ev in events[i_tool_start + 1:]:
            if ev.get("type") in ("component", "canvas_diff", "chunk", "done", "error"):
                end_ts = ev.get("t")
                break
            if ev.get("type") == "status" and phase(ev) == "composing":
                end_ts = ev.get("t")
                break
        tool_exec_ms = _delta_ms(end_ts, ts(i_tool_start))
    hydration_render_ms: Optional[float] = None
    if i_render is not None:
        i_comp_after = next(
            (i for i in range(i_render + 1, len(events))
             if events[i].get("type") in ("component", "canvas_diff")), None)
        hydration_render_ms = _delta_ms(ts(i_comp_after), ts(i_render))
    if i_comp_ph is not None:
        compose_start_ts, compose_start_idx = ts(i_comp_ph), i_comp_ph
    elif i_comp is not None:
        compose_start_ts, compose_start_idx = ts(i_comp), i_comp
    elif i_tool_start is not None:
        compose_start_ts, compose_start_idx = ts(i_tool_start), i_tool_start
    else:
        compose_start_ts, compose_start_idx = None, None
    compose_ms: Optional[float] = None
    stream_ms: Optional[float] = None
    if compose_start_ts is not None:
        i_chunk_after = next(
            (i for i in range(compose_start_idx + 1, len(events))
             if events[i].get("type") == "chunk"), None)
        if i_chunk_after is not None:
            compose_end_ts = ts(i_chunk_after)
            stream_end = done_t if done_t is not None else total_t
            stream_ms = _delta_ms(stream_end, compose_end_ts)
        else:
            compose_end_ts = done_t if done_t is not None else total_t
        compose_ms = _delta_ms(compose_end_ts, compose_start_ts)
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

    def _maybe_widget(self, attrs_d: Dict[str, str], classes: set) -> None:
        wid = (attrs_d.get("id") or "").strip()
        wt_attr = (attrs_d.get("data-widget-type") or "").strip()
        classified = classify_canvas_widget(
            wt_attr, attrs_d.get("class") or classes, attrs_d.get("x-data") or ""
        )
        is_widget = (
            bool(wt_attr) or bool(classes & _WIDGET_CLASSES)
            or wid.startswith("widget-") or classified != "custom"
        )
        if not is_widget:
            return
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

    def handle_starttag(self, tag: str, attrs: List[Tuple[str, Optional[str]]]) -> None:
        tag = tag.lower()
        attrs_d = {k.lower(): (v or "") for k, v in attrs}
        classes = set(normalize_canvas_classes(attrs_d.get("class") or ""))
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

def _recipe_material(parsed: Dict[str, Any], text: str) -> Tuple[List[str], List[str]]:
    """Recipe sections/substance using the shared validator, with HTML-list fallback."""
    ingredients, steps = _recipe_sections(text)
    has_step_heading = any(_STEP_HEADING_RE.match(line) for line in text.splitlines())
    ordered = [f"{i}. {item}" for i, item in enumerate(parsed["ordered_items"], 1)]
    unordered = [f"• {item}" for item in parsed["unordered_items"]]
    if ordered and not _substantive_steps(steps):
        steps = ordered
    if unordered and not (
        has_step_heading and _substantive_ingredients(ingredients)
    ):
        ingredients = unordered
    return ingredients, steps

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

    add("known_prompt", kind != "other", f"classified as {kind}")
    recipe_counts = {"ingredients": 0, "steps": 0}
    summary_chars, chart_data = 0, False

    if kind == "recipe":
        ingredients, steps = _recipe_material(parsed, text)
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
        summary_chars = len(_clean_inline(summary))
        is_news_card = any(t in ("data_card", "news", "news_card", "data_feed") or "news" in t for t in wtypes)
        add("summary_120", summary_chars >= 120, f"summary {summary_chars} chars (need >=120)")
        add("links_3", len(links) >= 3, f"{len(links)} distinct links (need >=3)")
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
            "answer_prose_chars": len(parsed["answer_prose"]),
            "summary_chars": summary_chars,
            "recipe": recipe_counts,
            "chart_configs": len(parsed["chart_configs"]),
            "chart_data": chart_data,
        },
    }
