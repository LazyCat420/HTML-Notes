"""Quality gate evaluators for the JARVIS benchmark suite."""
from __future__ import annotations

import re
from typing import Any, Callable, Dict, Iterable, List, Optional, Tuple

from app.harness.json_repair import has_repetitive_line_loop, looks_like_tool_markup
from app.recipe_text import _QUANTITY_RE, _recipe_bake_is_complete, _substantive_ingredients, _substantive_steps

_PLANNING_LEAK_RE = re.compile(
    r"\blet\s+me\s+add\s+a\s+comparison\s+card\b|^\s*>\s*both\s+stock\s+cards\b",
    re.I | re.M,
)
_DEGENERATE_REPLY_RE = re.compile(
    r"^(?:continue|</?br\s*/?>|top-level\s+answer|none|null|n/a|\.{1,3})$", re.I
)
_SEARCH_FRAGMENT_RE = re.compile(
    r"^(?:how|why|what|does|do|is|are|can)\b[^.!]{0,90}\?\s+[a-z0-9_-]{2,20}$", re.I
)
_TRUNCATED_ELLIPSIS_RE = re.compile(
    r"(?i)(?:\b(?:a|an|the|and|or|but|of|to|in|on|for|with|by|at|from|as|is|are|"
    r"was|were|be|your|my|its|their|our|his|her|this|that|these|those|which|who)"
    r"|\b[a-z]{1,2})\s*(?:\u2026|\.{3})\s*$"
)
_TRUNCATED_MIDWORD_RE = re.compile(r",\s*[a-z]{1,2}\.\s*$")
_DAIRY_FREE_PREFIX_RE = re.compile(
    r"(?:coconut|oat|almond|soy|cashew|plant(?:-based)?|vegan|non-?dairy|dairy-?free)\s+$",
    re.I,
)
_MOD_WORDS = r"(?:(?:traditional|regular|plain|dairy|heavy|whole|greek|sour|unsalted|salted|full-fat)\s+){0,2}"
_SUBSTITUTION_CONTEXT_RE = re.compile(
    rf"(?:replaces?\s+{_MOD_WORDS}"
    rf"|instead\s+of\s+{_MOD_WORDS}"
    rf"|in\s+place\s+of\s+{_MOD_WORDS}"
    rf"|substitut(?:e|ing)\s+for\s+{_MOD_WORDS}"
    rf"|rather\s+than\s+{_MOD_WORDS}"
    rf"|without\s+{_MOD_WORDS}"
    rf"|no\s+{_MOD_WORDS})$",
    re.I,
)
_REFUSAL_RE = re.compile(
    r"\b(?:couldn'?t\s+(?:gather|retrieve|access|fetch|load)|"
    r"could\s+not\s+(?:gather|retrieve|access|fetch|load|connect)|"
    r"unable\s+to\s+(?:fetch|retrieve|access|load)|"
    r"service\s+(?:is\s+)?unavailable|failed\s+to\s+(?:fetch|load|retrieve)|"
    r"(?:cannot|can'?t)\s+(?:access|retrieve|read|fetch)|"
    r"(?:do\s+not|don'?t)\s+have\s+access\s+to|no\s+access\s+to|have\s+no\s+way\s+to|"
    r"(?:please\s+)?(?:paste|share)\s+the\s+contents)\b",
    re.I,
)
_PRICE_USD_RE = re.compile(
    r"\$(\d+(?:,\d{3})*(?:\.\d{1,2})?)(?:\s*(?:[-–—]|\bto\b)\s*\$?(\d+(?:,\d{3})*(?:\.\d{1,2})?))?",
    re.I,
)
_CHROME_TOKENS = frozenset({"close", "autorefresh", "loading…", "loading...", "drag_indicator", "thumb_upthumb_down"})
_COMPARE_PAIR_RE = re.compile(
    r"(?i)\bcompare\s+([a-z0-9][a-z0-9 .+\-]{0,24}?)\s+(?:vs\.?|versus|and)\s+"
    r"([a-z0-9][a-z0-9 .+\-]{0,24}?)(?:\s+(?:stock|for|over|on|in)\b|[?.!]|$)"
    r"|\b([a-z0-9][a-z0-9 .+\-]{0,24}?)\s+(?:vs\.?|versus)\s+"
    r"([a-z0-9][a-z0-9 .+\-]{0,24}?)(?:\s+(?:for|over|on|in)\b|[?.!]|$)"
)


def _clean_inline(text: str) -> str:
    return re.sub(r"\s+", " ", text or "").strip()


def _load_news_helpers() -> Tuple[Callable[..., bool], Callable[..., bool]]:
    from app.news_builder_helpers import is_diagnostic_summary, is_shopping_deals_story

    return is_diagnostic_summary, is_shopping_deals_story


def _visible_unique_text(raw: str) -> str:
    seen: set[str] = set()
    kept: List[str] = []
    for line in (raw or "").splitlines():
        clean = _clean_inline(line)
        low = clean.lower()
        if not clean or low in _CHROME_TOKENS or low in seen:
            continue
        seen.add(low)
        kept.append(clean)
    joined = " ".join(kept)
    words = re.findall(r"[a-z0-9]+", joined.lower())
    if len(words) >= 8 and len(set(words)) < max(4, len(words) // 6):
        return " ".join(dict.fromkeys(words))
    return joined


def substantive_prose_chars(parsed: Dict[str, Any], chat_text: str, wtypes: List[str],
                            forbid_bare_widgets: Iterable[str]) -> int:
    """Measure deduplicated visible answer/widget prose without static chrome labels."""
    answer_len = len(_visible_unique_text(parsed.get("answer_prose") or ""))
    chat_len = len(_visible_unique_text(chat_text or ""))
    best = max(answer_len, chat_len)
    bare_forbid = {str(w).strip().lower() for w in (forbid_bare_widgets or ()) if str(w).strip()}
    is_bare_only = bool(bare_forbid) and bool(wtypes) and all(t in bare_forbid for t in wtypes)
    if not is_bare_only:
        widget_len = len(_visible_unique_text(parsed.get("text") or ""))
        return max(best, widget_len)
    return best


def _is_degenerate_reply(parsed: Dict[str, Any], chat_text: str, chat_clean: str, prose_clean: str) -> bool:
    if not chat_clean and not parsed["text"].strip() and not parsed["widgets"]:
        return True
    if (chat_clean and _DEGENERATE_REPLY_RE.match(chat_clean)) or (prose_clean and _DEGENERATE_REPLY_RE.match(prose_clean)):
        return True
    if has_repetitive_line_loop(chat_text or "") or has_repetitive_line_loop(parsed.get("answer_prose") or ""):
        return True
    return bool(chat_clean and not parsed["widgets"] and _SEARCH_FRAGMENT_RE.match(chat_clean))


def check_universal_gates(parsed: Dict[str, Any], chat_text: str, add: Callable[[str, bool, str], None]) -> None:
    combined = "\n".join(x for x in (chat_text or "", parsed["text"] or "") if x)
    has_markup_leak = looks_like_tool_markup(chat_text or "") or looks_like_tool_markup(parsed["text"] or "")
    plan_leak = _PLANNING_LEAK_RE.search(combined)
    leak_detail = "tool/DSML markup detected" if has_markup_leak else (
        f"leaked {plan_leak.group(0)!r}" if plan_leak else "clean"
    )
    add("no_tool_leak", (not has_markup_leak) and (plan_leak is None), leak_detail)

    chat_clean = _clean_inline(chat_text)
    prose_clean = _clean_inline(parsed.get("answer_prose") or "")
    bad_reply = _is_degenerate_reply(parsed, chat_text, chat_clean, prose_clean)
    bad_sample = chat_clean[:60] if chat_clean else prose_clean[:60]
    add("no_degenerate_reply", not bad_reply, f"degenerate reply: {bad_sample!r}" if bad_reply else "ok")

    truncated_text = ""
    for channel in (chat_clean, prose_clean):
        if channel and (_TRUNCATED_ELLIPSIS_RE.search(channel) or _TRUNCATED_MIDWORD_RE.search(channel)):
            truncated_text = channel[-40:]
            break
    add("no_truncated_clause", not truncated_text, f"truncated ending: {truncated_text!r}" if truncated_text else "complete")


def check_widget_restrictions(
    wtypes: List[str],
    prose_chars: int,
    forbidden_widgets: Iterable[str],
    forbid_bare_widgets: Iterable[str],
    add: Callable[[str, bool, str], None],
) -> None:
    forbid = {str(w).strip().lower() for w in (forbidden_widgets or ()) if str(w).strip()}
    if forbid:
        found = sorted({t for t in wtypes if t in forbid})
        add("no_forbidden_widget", not found, f"forbidden widgets rendered: {found}" if found else "none")
    bare_forbid = {str(w).strip().lower() for w in (forbid_bare_widgets or ()) if str(w).strip()}
    if bare_forbid:
        only_bare = bool(wtypes) and all(t in bare_forbid for t in wtypes) and prose_chars < 120
        add("no_bare_widget_hijack", not only_bare,
            f"bare widget hijack: {wtypes} with {prose_chars} prose chars" if only_bare else "ok")


_SERVINGS_RE = re.compile(
    r"(?i)\b(?:serves|servings|yields?|makes)\s*[:=-]?\s*(\d+(?:\.\d+)?)\b"
    r"|\b(\d+(?:\.\d+)?)\s+servings?\b"
)
_LEADING_QTY_RE = re.compile(
    r"^\s*(?:[-*•]\s*)?(\d+\s+\d+\s*/\s*\d+|\d+\s*/\s*\d+|\d+\s*[½¼¾⅓⅔]|[½¼¾⅓⅔]|\d+(?:\.\d+)?)"
)
_FRAC_MAP = {"½": 0.5, "¼": 0.25, "¾": 0.75, "⅓": 1 / 3, "⅔": 2 / 3}


def _track_has_resource(track: Any) -> bool:
    """Align with widgets.js asTrack: isYoutube=False uses path/id; YouTube uses id/youtubeId/youtube:// track_id."""
    if not isinstance(track, dict):
        return False
    if track.get("isYoutube") is False:
        return any(isinstance(track.get(k), str) and track[k].strip() for k in ("path", "id"))
    if any(isinstance(track.get(k), str) and track[k].strip() for k in ("id", "youtubeId")):
        return True
    tid = track.get("track_id")
    return isinstance(tid, str) and tid.strip().lower().startswith("youtube://") and len(tid.strip()) > len("youtube://")


def music_widget_has_payload(parsed: Dict[str, Any], json_object_fn: Callable[[str], Optional[Dict[str, Any]]]) -> bool:
    for i, widget in enumerate(parsed["widgets"]):
        if str(widget.get("type") or "").lower() not in ("mini_music_player", "music_player"):
            continue
        for raw in parsed["widget_snapshots"][i]:
            cfg = json_object_fn(raw)
            if not isinstance(cfg, dict):
                continue
            tracks = cfg.get("tracks")
            if isinstance(tracks, list) and any(_track_has_resource(t) for t in tracks):
                return True
    return False


def _chart_widget_matches(
    parsed: Dict[str, Any],
    idx: int,
    entities: List[str],
    want_range: str,
    chart_config_has_data_fn: Callable[[Dict[str, Any]], bool],
    json_object_fn: Callable[[str], Optional[Dict[str, Any]]],
) -> Tuple[bool, bool]:
    widget = parsed["widgets"][idx]
    raws = parsed["widget_snapshots"][idx] + parsed["widget_chart_configs"][idx]
    cfgs = [c for raw in raws if isinstance((c := json_object_fn(raw)), dict)]
    if not any(chart_config_has_data_fn(c) for c in cfgs):
        return False, False
    hay = " ".join(
        [str(widget.get("id") or ""), str(widget.get("title") or "")]
        + [str(c.get(k) or "") for c in cfgs for k in ("symbol", "ticker", "name", "coin_id", "title")]
    ).lower()
    ent_ok = all(e.lower() in hay for e in entities) if entities else True
    ranges = {str(c.get("range") or c.get("timeframe") or "").strip().lower() for c in cfgs}
    rng_ok = (want_range in ranges) if want_range else True
    return ent_ok, ent_ok and rng_ok


def check_chart_gates(
    parsed: Dict[str, Any],
    wtypes: List[str],
    expected_entities: Iterable[str],
    expected_range: str,
    chart_has_data_fn: Callable[[Dict[str, Any]], bool],
    chart_config_has_data_fn: Callable[[Dict[str, Any]], bool],
    json_object_fn: Callable[[str], Optional[Dict[str, Any]]],
    add: Callable[[str, bool, str], None],
) -> bool:
    chart_types = {"chart", "multi_chart", "stock_card", "crypto_card"}
    chart_indices = [i for i, t in enumerate(wtypes) if t in chart_types]
    chart_data = chart_has_data_fn(parsed)
    add("chart_widget", bool(chart_indices), f"widget types: {wtypes or ['none']}")
    add("chart_has_data", chart_data, f"chart data detected: {'yes' if chart_data else 'no'}")

    entities = [str(e).strip() for e in (expected_entities or ()) if str(e).strip()]
    want_range = (expected_range or "").strip().lower()
    if not (entities or want_range):
        return chart_data

    matched_entity = matched_range = False
    for idx in chart_indices:
        ent_ok, both_ok = _chart_widget_matches(
            parsed, idx, entities, want_range, chart_config_has_data_fn, json_object_fn
        )
        matched_entity = matched_entity or ent_ok
        if both_ok:
            matched_range = True
            break

    if entities:
        add("expected_entities", matched_entity,
            f"matched {entities} on chart with data" if matched_entity else f"missing {entities} on chart with data")
    if want_range:
        add("expected_range", matched_range,
            f"matched range {want_range!r} on chart" if matched_range else f"missing range {want_range!r} on matching chart")
    return chart_data


def _comparison_entities(prompt: str, expected_entities: Iterable[str]) -> List[str]:
    entities = [str(e).strip() for e in (expected_entities or ()) if str(e).strip()]
    if entities:
        return entities
    m = _COMPARE_PAIR_RE.search(prompt or "")
    if not m:
        return []
    return [s for s in ((m.group(1) or m.group(3) or "").strip(),
                        (m.group(2) or m.group(4) or "").strip()) if s]


def _comparison_widget_blob(parsed: Dict[str, Any], idx: int) -> str:
    w = parsed["widgets"][idx]
    texts = parsed.get("widget_texts") or []
    prose = parsed.get("widget_prose") or []
    snaps = parsed.get("widget_snapshots") or []
    return " ".join([
        str(w.get("id") or ""),
        str(w.get("title") or ""),
        texts[idx] if idx < len(texts) else "",
        prose[idx] if idx < len(prose) else "",
        " ".join(snaps[idx]) if idx < len(snaps) else "",
    ])


def _financial_card_has_data(
    parsed: Dict[str, Any],
    idx: int,
    chart_config_has_data_fn: Optional[Callable[[Dict[str, Any]], bool]],
    json_object_fn: Optional[Callable[[str], Optional[Dict[str, Any]]]],
) -> bool:
    if json_object_fn is None:
        return False
    raws = (parsed["widget_snapshots"][idx] if idx < len(parsed["widget_snapshots"]) else []) + (
        parsed["widget_chart_configs"][idx] if idx < len(parsed["widget_chart_configs"]) else []
    )
    for raw in raws:
        cfg = json_object_fn(raw)
        if not isinstance(cfg, dict):
            continue
        if chart_config_has_data_fn and chart_config_has_data_fn(cfg):
            return True
        if any(
            isinstance(cfg.get(k), (int, float)) and not isinstance(cfg.get(k), bool) and cfg[k] > 0
            for k in ("price", "last_price", "current_price")
        ):
            return True
    return False


def _comparison_is_substantive(
    parsed: Dict[str, Any],
    comp_indices: List[int],
    comp_wtypes: List[str],
    comp_prose_raw: str,
    body_text: str,
    entities: List[str],
    missing: List[str],
    chart_config_has_data_fn: Optional[Callable[[Dict[str, Any]], bool]] = None,
    json_object_fn: Optional[Callable[[str], Optional[Dict[str, Any]]]] = None,
) -> bool:
    if "not enough comparison data" in body_text.lower():
        return False
    if "versus_card" in comp_wtypes or any(t in ("table", "multi_chart") for t in comp_wtypes):
        return True
    fin_indices = [idx for idx, t in zip(comp_indices, comp_wtypes) if t in ("stock_card", "crypto_card")]
    if len(fin_indices) >= 2 and all(
        _financial_card_has_data(parsed, idx, chart_config_has_data_fn, json_object_fn) for idx in fin_indices
    ):
        return True
    if "data_card" not in comp_wtypes or missing:
        return False
    has_list_items = len(parsed["ordered_items"]) + len(parsed["unordered_items"]) >= 2
    prose_lines = [line.strip() for line in comp_prose_raw.splitlines() if line.strip()]
    prose_low = comp_prose_raw.lower()
    prose_has_entities = bool(entities) and all(e.lower() in prose_low for e in entities)
    return (has_list_items or (len(prose_lines) >= 3 and prose_has_entities)) and len(_clean_inline(comp_prose_raw)) >= 160


def check_comparison_gates(
    prompt: str,
    parsed: Dict[str, Any],
    wtypes: List[str],
    expected_entities: Iterable[str],
    add: Callable[[str, bool, str], None],
    *,
    chart_config_has_data_fn: Optional[Callable[[Dict[str, Any]], bool]] = None,
    json_object_fn: Optional[Callable[[str], Optional[Dict[str, Any]]]] = None,
) -> None:
    comp_types = {"versus_card", "data_card", "table", "multi_chart", "chart", "stock_card", "crypto_card"}
    comp_indices = [i for i, t in enumerate(wtypes) if t in comp_types]
    add("comparison_widget", bool(comp_indices), f"widget types: {wtypes or ['none']}")

    entities = _comparison_entities(prompt, expected_entities)
    widget_haystack = "\n".join(_comparison_widget_blob(parsed, i) for i in comp_indices).lower()
    missing = [e for e in entities if e.lower() not in widget_haystack]
    add("comparison_entities", bool(entities) and not missing,
        f"missing entities in comparison widget: {missing}" if missing else f"matched {entities}")

    widget_texts = parsed.get("widget_texts") or []
    comp_wtypes = [wtypes[i] for i in comp_indices]
    comp_text_raw = "\n".join(widget_texts[i] for i in comp_indices if i < len(widget_texts))
    comp_prose_raw = "\n".join(parsed["widget_prose"][i] for i in comp_indices if i < len(parsed["widget_prose"]))
    body_text = _clean_inline(comp_text_raw or parsed["answer_prose"])
    substantive = _comparison_is_substantive(
        parsed, comp_indices, comp_wtypes, comp_prose_raw, body_text, entities, missing,
        chart_config_has_data_fn, json_object_fn,
    )
    add("comparison_substance", substantive,
        f"{len(body_text)} chars rendered ({comp_wtypes})"
        + ("" if substantive else " (verdict-only or empty cards)"))


def _parse_qty_token(tok: str) -> Optional[float]:
    t = re.sub(r"\s+", " ", (tok or "").strip())
    if not t:
        return None
    if t in _FRAC_MAP:
        return _FRAC_MAP[t]
    for sym, fval in _FRAC_MAP.items():
        if t.endswith(sym):
            head = t[: -len(sym)].strip()
            try:
                return (float(head) if head else 0.0) + fval
            except ValueError:
                return None
    if "/" in t:
        norm = re.sub(r"\s*/\s*", "/", t)
        parts = norm.split()
        try:
            if len(parts) == 2 and "/" in parts[1]:
                num, den = parts[1].split("/", 1)
                return float(parts[0]) + (float(num) / float(den) if float(den) else 0.0)
            num, den = norm.split("/", 1)
            return float(num) / float(den) if float(den) else None
        except ValueError:
            return None
    try:
        return float(t)
    except ValueError:
        return None


def _extract_yield_signals(parsed: Dict[str, Any]) -> Tuple[Optional[float], float]:
    body = parsed.get("answer_prose") or parsed.get("text") or ""
    m = _SERVINGS_RE.search(body) or _SERVINGS_RE.search(parsed.get("text") or "")
    servings = float(m.group(1) or m.group(2)) if m else None
    qty_sum = 0.0
    for item in parsed.get("unordered_items") or []:
        qm = _LEADING_QTY_RE.match(item)
        val = _parse_qty_token(qm.group(1)) if qm else None
        if val is not None:
            qty_sum += val
    return servings, qty_sum


def _widget_content_by_id(parsed: Dict[str, Any], target_id: str) -> str:
    widgets = parsed.get("widgets") or []
    texts = parsed.get("widget_texts") or []
    prose = parsed.get("widget_prose") or []
    for idx, w in enumerate(widgets):
        if str(w.get("id") or "") == target_id:
            t = texts[idx] if idx < len(texts) else ""
            p = prose[idx] if idx < len(prose) else ""
            return _clean_inline(p or t)
    return ""


def _check_in_place_and_tools(
    parsed: Dict[str, Any],
    prev_parsed: Optional[Dict[str, Any]],
    expect_in_place_update: bool,
    tool_call_count: Optional[int],
    max_tool_calls: Optional[int],
    add: Callable[[str, bool, str], None],
) -> None:
    if expect_in_place_update:
        if prev_parsed is None:
            add("in_place_update", False, "no previous canvas widget to update in place")
        else:
            prev_ids = [str(w.get("id") or "") for w in (prev_parsed.get("widgets") or []) if w.get("id")]
            cur_ids = [str(w.get("id") or "") for w in (parsed.get("widgets") or []) if w.get("id")]
            target_id = prev_ids[0] if prev_ids else ""
            same_slot = bool(target_id and target_id in cur_ids and len(cur_ids) <= len(prev_ids))
            prev_body = _widget_content_by_id(prev_parsed, target_id) if same_slot else ""
            cur_body = _widget_content_by_id(parsed, target_id) if same_slot else ""
            body_changed = bool(cur_body) and cur_body.lower() != prev_body.lower()
            ok = same_slot and body_changed
            detail = (
                f"updated #{target_id} in place"
                if ok
                else f"prev={prev_ids} cur={cur_ids} focused_changed={body_changed}"
            )
            add("in_place_update", ok, detail)
    if max_tool_calls is not None:
        if tool_call_count is None:
            add("max_tool_calls", False, f"tool_call_count missing (max {max_tool_calls})")
        else:
            add("max_tool_calls", tool_call_count <= max_tool_calls,
                f"{tool_call_count} tool calls (max {max_tool_calls})")


def _check_price_and_refusal(
    parsed: Dict[str, Any],
    chat_text: str,
    max_price_usd: Optional[float],
    forbid_refusal: bool,
    add: Callable[[str, bool, str], None],
) -> None:
    if max_price_usd is not None:
        body = "\n".join(x for x in (parsed.get("text") or "", parsed.get("answer_prose") or "", chat_text or "") if x)
        prices: List[float] = []
        for m in _PRICE_USD_RE.finditer(body):
            prices.append(float(m.group(1).replace(",", "")))
            if m.group(2):
                prices.append(float(m.group(2).replace(",", "")))
        over = [p for p in prices if p > max_price_usd]
        add("max_price_usd", bool(prices) and not over,
            f"over-budget prices {over} (> ${max_price_usd:.0f})" if over else f"all {len(prices)} prices <= ${max_price_usd:.0f}")
    if forbid_refusal:
        combined = _clean_inline(f"{parsed.get('text') or ''} {chat_text or ''}")
        m = _REFUSAL_RE.search(combined)
        add("no_service_refusal", m is None, f"refusal matched {m.group(0)!r}" if m else "clean")


def _check_forbidden_terms(
    low: str,
    forbidden_terms: Iterable[str],
    add: Callable[[str, bool, str], None],
) -> None:
    forb = [str(t).strip().lower() for t in (forbidden_terms or ()) if str(t).strip()]
    if not forb:
        return
    violated = []
    for term in forb:
        for m in re.finditer(rf"\b{re.escape(term)}\b", low):
            if re.match(r"(?:\s*/\s*\w+(?:[ \t]+\w+){0,2})?\s*(?:\([^)]{1,30}\)\s*)?(?:→|->|replaced by|replaced with)", low[m.end():]):
                continue
            prefix = low[max(0, m.start() - 45) : m.start()]
            if not _DAIRY_FREE_PREFIX_RE.search(prefix) and not _SUBSTITUTION_CONTEXT_RE.search(prefix):
                violated.append(term)
                break
    add("forbidden_terms_removed", not violated,
        f"forbidden terms remain: {violated}" if violated else "clean")


def check_followup_gates(
    parsed: Dict[str, Any],
    chat_text: str,
    prev_parsed: Optional[Dict[str, Any]],
    must_change_from_prev: bool,
    expect_doubled_yield: bool,
    required_any_terms: Iterable[str],
    forbidden_terms: Iterable[str],
    add: Callable[[str, bool, str], None],
    *,
    expect_in_place_update: bool = False,
    tool_call_count: Optional[int] = None,
    max_tool_calls: Optional[int] = None,
    max_price_usd: Optional[float] = None,
    forbid_refusal: bool = False,
) -> None:
    current_body = _clean_inline(parsed["answer_prose"] or parsed["text"] or chat_text)
    if must_change_from_prev and prev_parsed is not None:
        prev_body = _clean_inline(prev_parsed.get("answer_prose") or prev_parsed.get("text") or "")
        changed = bool(current_body) and current_body.lower() != prev_body.lower()
        add("changed_from_prev", changed, "updated from previous turn" if changed else "unchanged from previous turn")

    _check_in_place_and_tools(parsed, prev_parsed, expect_in_place_update, tool_call_count, max_tool_calls, add)
    _check_price_and_refusal(parsed, chat_text, max_price_usd, forbid_refusal, add)

    if expect_doubled_yield and prev_parsed is not None:
        prev_serv, prev_qty = _extract_yield_signals(prev_parsed)
        cur_serv, cur_qty = _extract_yield_signals(parsed)
        if prev_serv and cur_serv:
            ratio = cur_serv / prev_serv
        else:
            ratio = (cur_qty / prev_qty) if prev_qty > 0 else 0.0
        add("doubled_yield", 1.8 <= ratio <= 2.25,
            f"servings {prev_serv}->{cur_serv}, qty_sum {prev_qty:.2f}->{cur_qty:.2f}")

    low = current_body.lower()
    req = [str(t).strip().lower() for t in (required_any_terms or ()) if str(t).strip()]
    if req:
        hit = next((t for t in req if t in low), "")
        add("required_revision_terms", bool(hit),
            f"matched {hit!r}" if hit else f"none of {req[:4]} found")

    _check_forbidden_terms(low, forbidden_terms, add)
