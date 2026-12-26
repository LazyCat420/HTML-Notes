"""Resilient JSON repair and inline tool-call recovery for local LLM outputs.

Local models occasionally emit tool arguments with markdown code fences, raw
unescaped newlines inside multi-line string values, trailing commas, double-
encoded JSON strings, or slightly truncated closing braces. Repairing those
deterministically avoids wasted retry loops and blank canvas cards.
"""
from __future__ import annotations

from collections import Counter
import json
import re
from typing import Any, Dict, List, Optional, Set, Tuple

_FENCE_RE = re.compile(r"^```(?:json)?\s*|\s*```$", re.IGNORECASE)
_CODE_SPAN_RE = re.compile(r"```[\s\S]*?(?:```|$)|~~~[\s\S]*?(?:~~~|$)|`[^`\n]+`")
_TOOL_CALL_TAG_RE = re.compile(r"<tool_call>\s*(.*?)\s*</tool_call>", re.IGNORECASE | re.DOTALL)
_UNCLOSED_TOOL_TAG_RE = re.compile(r"<tool_call\b[\s\S]*$", re.IGNORECASE)
_TRAILING_TOOL_PREFIX_RE = re.compile(
    r"(?:<tool_(?:c(?:a(?:l(?:l)?)?)?)?"
    r"|</?[|｜](?:d(?:s(?:m(?:l(?:[|｜])?)?)?)?)?"
    r"|\bto=(?:f(?:u(?:n(?:c(?:t(?:i(?:o(?:n(?:s(?:\.)?)?)?)?)?)?)?)?)?|t(?:o(?:o(?:l(?:\.)?)?)?)?)?)\s*$",
    re.IGNORECASE,
)
_DSML_TAG_RE = re.compile(r"</?[\s]*[|｜]DSML[|｜][\s\S]*?(?:>|$)", re.IGNORECASE)
_DSML_BLOCK_RE = re.compile(r"</?[\s]*[|｜]DSML[|｜][\s\S]*$", re.IGNORECASE)
_HARMONY_HEADER_RE = re.compile(r"\bto=(?:functions|tool)\.([a-zA-Z0-9_.-]+)\b", re.IGNORECASE)
_HARMONY_COMMENTARY_RE = re.compile(r"\(commentary\)\s+code:", re.IGNORECASE)
_HARMONY_CALL_PREFIX_RE = re.compile(
    r"\bto=(?:functions|tool)\.([a-zA-Z0-9_.-]+)\b"
    r"(?:[\s]*(?:\([a-zA-Z0-9_ -]{1,32}\)|[a-zA-Z0-9_]+:|\b(?:commentary|analysis|final|json|code)\b))*[\s]*(?=\{)",
    re.IGNORECASE,
)
_TOOL_JSON_START_RE = re.compile(r"^\s*(?:```(?:json)?\s*)?(?=\{)", re.IGNORECASE)
_TOOL_MARKUP_PREFIX_RE = re.compile(
    r"^\s*(?:<tool_call\b|</?[\s]*[|｜]DSML[|｜]|\bto=(?:functions|tool)\.[a-zA-Z0-9_.-]+\b|\(commentary\)\s+code:"
    r"|(?:```(?:json)?\s*)?\{\s*(?:\"name\"\s*:[\s\S]*?\"(?:arguments|parameters)\"\s*:|\"widget_type\"\s*:[\s\S]*?\"config\"\s*:))",
    re.IGNORECASE,
)
_TOOL_MARKUP_PATTERNS = (
    r"<tool_call\b",
    r"</?[\s]*[|｜]DSML[|｜]",
    r"\bto=(?:functions|tool)\.[a-zA-Z0-9_.-]+\b",
    r"\(commentary\)\s+code:",
    r"#\s*Valid\s+channels\s*:\s*analysis\b",
    r"^\s*#\s*Juice\s*:\s*\d+\s*$",
    r"#\s*Tools\b[\s\S]{0,600}\bnamespace\s+functions\b",
    r"\"parameters\"\s*:\s*\{\s*\"properties\"\s*:\s*\{",
    r"\{\s*\"name\"\s*:\s*\"[a-z][a-z0-9_.-]{1,64}\"\s*,\s*\"description\"\s*:\s*\"[^\"\n]{8,}\"\s*,\s*\"parameters\"\s*:\s*\{",
)
_DIVIDER_LINE_RE = re.compile(r"^[-=_*|:\s]+$")
_DANGLING_FRAGMENT_START_RE = re.compile(r"^(?:'s\b|-[a-z]|[,;:\)\]\}])", re.IGNORECASE)
_BARE_HTML_TAG_RE = re.compile(r"^(?:</?[a-z][a-z0-9]*(?:\s*/?)>\s*)+$", re.IGNORECASE)
_META_CONTINUATION_TOKENS = frozenset({
    "continue", "top-level answer", "top level answer", "answer", "response", "summary",
})
_WORD_RE = re.compile(r"[a-z0-9]+", re.IGNORECASE)


def _protected_code_spans(text: str) -> List[Tuple[int, int]]:
    """Spans for closed/unclosed fenced code blocks and inline backticks."""
    return [m.span() for m in _CODE_SPAN_RE.finditer(text)]


def _strip_fences(text: str) -> str:
    s = text.strip()
    if s.startswith("```"):
        s = _FENCE_RE.sub("", s).strip()
    return s


def _escape_control_chars_in_strings(text: str) -> str:
    """Escape raw control characters (newlines/tabs) inside JSON string literals."""
    out: List[str] = []
    in_string = False
    escaped = False
    for ch in text:
        if in_string:
            if escaped:
                out.append(ch)
                escaped = False
            elif ch == "\\":
                out.append(ch)
                escaped = True
            elif ch == '"':
                out.append(ch)
                in_string = False
            elif ch == "\n":
                out.append("\\n")
            elif ch == "\r":
                out.append("\\r")
            elif ch == "\t":
                out.append("\\t")
            elif ord(ch) < 0x20:
                out.append(f"\\u{ord(ch):04x}")
            else:
                out.append(ch)
        else:
            if ch == '"':
                in_string = True
            out.append(ch)
    return "".join(out)


def _strip_trailing_commas(text: str) -> str:
    """Remove trailing commas immediately before `}` or `]` outside string literals."""
    out: List[str] = []
    in_string = False
    escaped = False
    n = len(text)
    i = 0
    while i < n:
        ch = text[i]
        if in_string:
            out.append(ch)
            if escaped:
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == '"':
                in_string = False
            i += 1
            continue
        if ch == '"':
            in_string = True
            out.append(ch)
            i += 1
            continue
        if ch == ",":
            j = i + 1
            while j < n and text[j] in " \t\r\n":
                j += 1
            if j < n and text[j] in "}]":
                i += 1
                continue
        out.append(ch)
        i += 1
    return "".join(out)


def _extract_object_span(text: str) -> str:
    """Return from the first `{` through its matching `}` (or EOF if truncated)."""
    start = text.find("{")
    if start < 0:
        return text
    depth = 0
    in_string = False
    escaped = False
    for idx in range(start, len(text)):
        ch = text[idx]
        if in_string:
            if escaped:
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == '"':
                in_string = False
            continue
        if ch == '"':
            in_string = True
        elif ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                return text[start : idx + 1]
    return text[start:]


def _close_truncated_json(text: str) -> Tuple[str, bool]:
    """Close missing delimiters; return `(closed_text, closed_unterminated_string)`."""
    stack: List[str] = []
    in_string = False
    escaped = False
    for ch in text:
        if in_string:
            if escaped:
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == '"':
                in_string = False
            continue
        if ch == '"':
            in_string = True
        elif ch == "{":
            stack.append("}")
        elif ch == "[":
            stack.append("]")
        elif ch in "}]" and stack and stack[-1] == ch:
            stack.pop()
    suffix = ""
    base = text
    closed_string = False
    if in_string:
        closed_string = True
        if escaped and base.endswith("\\"):
            base = base[:-1]
        suffix += '"'
    if stack:
        suffix += "".join(reversed(stack))
    return base + suffix, closed_string


def _try_loads_dict(candidate: str) -> Optional[Dict[str, Any]]:
    try:
        parsed = json.loads(candidate)
    except (json.JSONDecodeError, TypeError, ValueError):
        return None
    if isinstance(parsed, str):
        inner = _strip_fences(parsed)
        try:
            parsed = json.loads(inner)
        except (json.JSONDecodeError, TypeError, ValueError):
            return None
    return parsed if isinstance(parsed, dict) else None


def parse_llm_json_object(
    raw: Any,
    *,
    allow_truncated_strings: bool = True,
) -> Tuple[Optional[Dict[str, Any]], Optional[str]]:
    """Parse a local-LLM JSON object with deterministic repair for common formatting flaws."""
    if raw is None:
        return {}, None
    if isinstance(raw, dict):
        return raw, None
    if not isinstance(raw, str):
        return None, "Arguments must be a JSON object."

    stripped = raw.strip()
    if not stripped:
        return {}, None

    direct = _try_loads_dict(stripped)
    if direct is not None:
        return direct, None

    cleaned = _strip_fences(stripped)
    # Reject array-shaped input (bare, prose-prefixed, trailing-comma, or truncated)
    # and other valid non-object JSON containers before span extraction so an array
    # of objects never silently collapses to its first item.
    first_bracket = cleaned.find("[")
    first_brace = cleaned.find("{")
    if first_bracket >= 0 and (first_brace < 0 or first_bracket < first_brace):
        return None, "Arguments must be a JSON object."
    try:
        already_valid = json.loads(cleaned)
    except (json.JSONDecodeError, TypeError, ValueError):
        already_valid = None
    else:
        if not isinstance(already_valid, (dict, str)):
            return None, "Arguments must be a JSON object."

    # Run structural repair on the balanced span (keeping EOF when outer `{` is unclosed)
    # so trailing fields after a nested object are never discarded.
    span = _extract_object_span(cleaned)
    escaped = _escape_control_chars_in_strings(span)
    no_trailing = _strip_trailing_commas(escaped)

    for candidate in (cleaned, span, escaped, no_trailing):
        parsed = _try_loads_dict(candidate)
        if parsed is not None:
            return parsed, None

    closed_raw, closed_string = _close_truncated_json(no_trailing)
    if closed_string and not allow_truncated_strings:
        return None, "Truncated JSON string value — regenerate complete arguments."
    closed = _strip_trailing_commas(closed_raw)
    parsed = _try_loads_dict(closed)
    if parsed is not None:
        return parsed, None

    try:
        json.loads(stripped)
    except json.JSONDecodeError as e:
        return None, f"Invalid JSON arguments: {e}"
    return None, "Arguments must be a JSON object."


def could_be_incomplete_tool_json(text: str) -> bool:
    """True while `text` starts with a raw/fenced JSON object that hasn't closed yet."""
    m = _TOOL_JSON_START_RE.match(text or "")
    if not m:
        return False
    body = text[m.end() :]
    if _looks_like_tool_json_payload(text):
        return True
    # Hold while the leading JSON object is still open so late-arriving keys
    # ("widget_type", "name", "config", "arguments") cannot stream live into chat.
    depth = 0
    in_string = False
    escaped = False
    for ch in body:
        if in_string:
            if escaped:
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == '"':
                in_string = False
            continue
        if ch == '"':
            in_string = True
        elif ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                return False
    return True


def _looks_like_tool_json_payload(text: str) -> bool:
    """True if `text` starts with a raw or fenced JSON object shaped like a tool call or widget payload."""
    m = _TOOL_JSON_START_RE.match(text)
    if not m:
        return False
    span = _extract_object_span(text[m.end() :])
    has_name = bool(re.search(r'"name"\s*:', span))
    has_args = bool(re.search(r'"(?:arguments|parameters)"\s*:', span))
    if has_name and has_args:
        return True
    has_wtype = bool(re.search(r'"widget_type"\s*:', span))
    has_cfg = bool(re.search(r'"config"\s*:', span))
    return has_wtype and has_cfg


def looks_like_tool_markup(text: str) -> bool:
    """True if `text` starts with or contains unprotected tool-call, Harmony, or DeepSeek DSML markup."""
    if not text:
        return False
    spans = _protected_code_spans(text)
    for pattern in _TOOL_MARKUP_PATTERNS:
        for m in re.finditer(pattern, text, re.IGNORECASE | re.MULTILINE):
            if not _inside_any_span(m.start(), spans):
                return True
    if _looks_like_tool_json_payload(text):
        return not _inside_any_span(0, spans) or text.lstrip().startswith("```")
    return False


def strip_dangling_tool_markup(text: str) -> str:
    """Remove unprotected `<tool_call...`, Harmony, DeepSeek DSML tags, or partial tails while preserving code blocks."""
    if not text:
        return text
    spans = _protected_code_spans(text)
    cut_at: Optional[int] = None
    for pattern in _TOOL_MARKUP_PATTERNS:
        for m in re.finditer(pattern, text, re.IGNORECASE | re.MULTILINE):
            if not _inside_any_span(m.start(), spans):
                cut_at = m.start() if cut_at is None else min(cut_at, m.start())
                break
    if cut_at is not None:
        return text[:cut_at].rstrip()
    tail_m = _TRAILING_TOOL_PREFIX_RE.search(text)
    if tail_m and not _inside_any_span(tail_m.start(), spans):
        return text[: tail_m.start()].rstrip()
    return text


_UNRELATED_FACTUAL_Q_RE = re.compile(
    r"^\s*(?:what(?:'s| is)|who(?:'s| is)|where(?:'s| is)|when (?:did|was))\s+(?:the\s+)?[a-z]",
    re.IGNORECASE,
)
_Q_STOPWORDS = frozenset({
    "what", "whats", "who", "whos", "where", "wheres", "when", "did", "was", "is",
    "the", "a", "an", "of", "in", "on", "at", "for", "to", "my", "your", "you", "are",
})


_PARAM_CLARIFY_WORDS = frozenset({
    "ticker", "symbol", "date", "time", "city", "location", "address", "recipient",
    "name", "title", "url", "link", "query", "topic", "amount", "budget", "currency",
    "coin", "token", "file", "note", "range", "period", "league", "team", "channel",
    "playlist", "artist", "song", "genre", "company", "stock", "app", "service",
})


def _is_unrelated_factual_question(clean_reply: str, r_words: List[str], u_words: List[str]) -> bool:
    """Catch canned unrelated factual questions (e.g. 'What is the capital of France?') while keeping clarifications."""
    if not (clean_reply.endswith("?") and 4 <= len(r_words) <= 12 and _UNRELATED_FACTUAL_Q_RE.match(clean_reply)):
        return False
    low = clean_reply.lower()
    if any(w in low for w in ("your ", " you ", "city are you", "prefer", "want", "need", "which ")):
        return False
    r_content = {w for w in r_words if w not in _Q_STOPWORDS}
    if r_content & _PARAM_CLARIFY_WORDS:
        return False
    u_content = {w for w in u_words if w not in _Q_STOPWORDS}
    return bool(r_content and u_content) and not (r_content & u_content)


_ECHO_STOPWORDS = frozenset({
    "the", "a", "an", "is", "are", "was", "were", "be", "been", "being", "to", "of",
    "in", "on", "at", "for", "with", "by", "from", "about", "as", "into", "and", "or",
    "but", "if", "then", "when", "where", "why", "how", "what", "who", "which", "does",
    "do", "did", "can", "could", "would", "should", "will", "have", "has", "had", "my",
    "your", "you", "i", "me", "we", "they", "it", "its", "this", "that", "need", "make",
    "get", "give", "show", "tell",
})
_AFFIRM_START_RE = re.compile(r"^(?:yes|no|sure|actually|certainly|indeed)\b", re.IGNORECASE)


_NUMERIC_ANSWER_START_RE = re.compile(r"^(?:about|around|approx\.?|roughly|~)?\s*[+-]?[$€£¥]?\d", re.IGNORECASE)
_NUMBER_TOKEN_RE = re.compile(r"\b\d+(?:[.,]\d+)?%?\b")


def _is_search_query_fragment(clean_reply: str, r_words: List[str], u_words: List[str]) -> bool:
    """Catch leaked search-query fragments echoing the user prompt without prose answer structure."""
    if not (3 <= len(r_words) <= 12):
        return False
    if _AFFIRM_START_RE.match(clean_reply) or _NUMERIC_ANSWER_START_RE.match(clean_reply):
        return False
    r_nums = set(_NUMBER_TOKEN_RE.findall(clean_reply))
    u_nums = set(_NUMBER_TOKEN_RE.findall(" ".join(u_words)))
    if r_nums - u_nums:
        return False
    r_content = {w for w in r_words if w not in _ECHO_STOPWORDS}
    u_content = {w for w in u_words if w not in _ECHO_STOPWORDS}
    if len(r_content) < 2 or not u_content:
        return False
    if (len(r_content & u_content) / len(r_content)) < 0.5:
        return False
    # Preserve genuine parameter clarifications asking the user for missing inputs.
    if clean_reply.endswith("?"):
        low = clean_reply.lower()
        if any(w in low for w in ("your ", " you ", "city are you", "prefer", "want", "which ")) or (r_content & _PARAM_CLARIFY_WORDS):
            return False
        return True
    # Proper capitalized declarative sentence with no mid-string question mark is prose, not a query fragment.
    if clean_reply[0].isupper() and clean_reply[-1] in ".!" and "?" not in clean_reply:
        return False
    return True


def _strip_protected_code_spans(text: str) -> str:
    spans = _protected_code_spans(text)
    if not spans:
        return text
    out: List[str] = []
    pos = 0
    for start, end in spans:
        out.append(text[pos:start])
        pos = end
    out.append(text[pos:])
    return "".join(out)


def has_repetitive_line_loop(text: str) -> bool:
    """Detect degenerate prose loops where one non-divider line repeats >= 6 times and >= 40% of lines."""
    prose = _strip_protected_code_spans(text or "")
    lines = [ln.strip() for ln in prose.splitlines() if ln.strip()]
    if len(lines) < 6:
        return False
    counts = Counter(ln for ln in lines if len(ln) >= 3 and not _DIVIDER_LINE_RE.match(ln))
    if not counts:
        return False
    _, top_count = counts.most_common(1)[0]
    return top_count >= 6 and (top_count / len(lines)) >= 0.4


def is_degenerate_prompt_echo(reply: str, user_message: str) -> bool:
    """Detect corrupted tool-less replies that echo prompts, leak markup/schemas, or loop degenerately."""
    raw_reply = reply or ""
    clean_reply = " ".join(raw_reply.split()).strip()
    clean_user = " ".join((user_message or "").split()).strip()
    if not clean_reply or looks_like_tool_markup(raw_reply) or has_repetitive_line_loop(raw_reply):
        return True
    if _BARE_HTML_TAG_RE.match(clean_reply):
        return True
    low_r = clean_reply.lower().strip(" .?!\"':")
    if not low_r or low_r in _META_CONTINUATION_TOKENS:
        return True
    if len(clean_reply) > 160 or not clean_user:
        return False
    if _DANGLING_FRAGMENT_START_RE.match(clean_reply):
        return True
    low_u = clean_user.lower().strip(" .?!\"'")
    r_words = _WORD_RE.findall(low_r)
    u_words = _WORD_RE.findall(low_u)
    if not (r_words and u_words):
        return False
    if _is_unrelated_factual_question(clean_reply, r_words, u_words):
        return True
    if len(r_words) >= 2 and low_r == low_u:
        return True
    if len(r_words) >= 3 and low_r in low_u:
        return True
    u_set = set(u_words)
    if len(r_words) == 1 and len(u_words) >= 5 and r_words[0] in u_set and " or " not in f" {low_u} ":
        return True
    overlap = sum(1 for w in r_words if w in u_set)
    if 4 <= len(r_words) <= 14 and (overlap / len(r_words)) >= 0.8:
        return True
    return _is_search_query_fragment(clean_reply, r_words, u_words)


def clean_spoken_reply(text: str) -> str:
    """Trim leaked unbalanced leading/trailing quotes from final spoken chat replies."""
    s = (text or "").strip()
    if not s:
        return ""
    if s.startswith('"') and s.endswith('"') and s.count('"') == 2:
        s = s[1:-1].strip()
    elif s.startswith('"') and s.count('"') % 2 == 1:
        s = s[1:].lstrip()
    elif s.endswith('"') and s.count('"') % 2 == 1:
        s = s[:-1].rstrip()
    return s


def _normalize_inline_tool_payload(payload: Dict[str, Any], idx: int) -> Optional[Dict[str, Any]]:
    fn = payload.get("function") if isinstance(payload.get("function"), dict) else payload
    name = str(fn.get("name") or "").strip()
    if not name:
        return None
    raw_args = fn.get("arguments")
    if raw_args is None:
        raw_args = fn.get("parameters") or {}
    args_str = raw_args if isinstance(raw_args, str) else json.dumps(raw_args, default=str)
    call_id = str(payload.get("id") or f"inline_call_{idx}")
    return {
        "id": call_id,
        "type": "function",
        "function": {"name": name, "arguments": args_str},
    }


def is_position_in_code_span(text: str, pos: int) -> bool:
    """True when `pos` inside `text` falls within a protected fenced or inline code span."""
    return _inside_any_span(pos, _protected_code_spans(text))


def is_position_in_open_code_span(text: str, pos: int) -> bool:
    """True if `pos` is inside a fenced code block or preceded on the same line by an odd number of unescaped backticks."""
    if is_position_in_code_span(text, pos):
        return True
    line_start = text.rfind("\n", 0, pos) + 1
    before = text[line_start:pos]
    backticks = 0
    idx = 0
    while idx < len(before):
        if before[idx] == "\\":
            idx += 2
            continue
        if before[idx] == "`":
            backticks += 1
        idx += 1
    return (backticks % 2) == 1


def _inside_any_span(pos: int, spans: List[Tuple[int, int]]) -> bool:
    return any(start <= pos < end for start, end in spans)


def offered_tool_names(tools: Optional[List[Dict[str, Any]]]) -> Set[str]:
    """Return normalized function names offered in OpenAI tool schemas (empty set when none)."""
    if not tools:
        return set()
    names = {str((t.get("function") or {}).get("name") or "").strip() for t in tools if isinstance(t, dict)}
    return {n for n in names if n}


def _extract_harmony_tool_calls(
    text: str,
    calls: List[Dict[str, Any]],
    allowed_names: Optional[Set[str]],
) -> str:
    """Recover Harmony `to=functions.<name> ... {...}` calls outside code spans and strip them."""
    low = text.lower()
    if "to=functions." not in low and "to=tool." not in low:
        return text
    code_spans = _protected_code_spans(text)
    out: List[str] = []
    cursor = 0
    for m in _HARMONY_CALL_PREFIX_RE.finditer(text):
        if m.start() < cursor or _inside_any_span(m.start(), code_spans):
            continue
        tname = m.group(1).strip()
        if allowed_names is not None and tname not in allowed_names:
            continue
        obj_span = _extract_object_span(text[m.end() :])
        parsed, err = parse_llm_json_object(obj_span, allow_truncated_strings=False)
        if err is not None or parsed is None:
            continue
        calls.append({
            "id": f"inline_call_{len(calls)}",
            "type": "function",
            "function": {"name": tname, "arguments": json.dumps(parsed, default=str)},
        })
        out.append(text[cursor : m.start()])
        cursor = m.end() + len(obj_span)
    if cursor == 0:
        return text
    out.append(text[cursor:])
    return "".join(out)


def extract_inline_tool_calls(
    text: str,
    *,
    allowed_names: Optional[Set[str]] = None,
) -> Tuple[str, List[Dict[str, Any]]]:
    """Recover `<tool_call>{...}</tool_call>` and Harmony `to=functions.<name>` blocks outside code spans."""
    if not text:
        return text, []
    low = text.lower()
    has_xml = "<tool_call" in low
    has_harmony = "to=functions." in low or "to=tool." in low
    if not (has_xml or has_harmony):
        return text, []
    calls: List[Dict[str, Any]] = []
    cleaned = text
    if has_xml:
        code_spans = _protected_code_spans(cleaned)

        def _replace(match: re.Match[str]) -> str:
            if _inside_any_span(match.start(), code_spans):
                return match.group(0)
            parsed, _err = parse_llm_json_object(match.group(1), allow_truncated_strings=False)
            if parsed is not None:
                normalized = _normalize_inline_tool_payload(parsed, len(calls))
                if normalized is not None:
                    tname = normalized["function"]["name"]
                    if allowed_names is None or tname in allowed_names:
                        calls.append(normalized)
                        return ""
            return match.group(0)

        cleaned = _TOOL_CALL_TAG_RE.sub(_replace, cleaned)
    if has_harmony:
        cleaned = _extract_harmony_tool_calls(cleaned, calls, allowed_names)
    return cleaned.strip(), calls
