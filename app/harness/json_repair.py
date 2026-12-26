"""Resilient JSON repair and inline tool-call recovery for local LLM outputs.

Local models occasionally emit tool arguments with markdown code fences, raw
unescaped newlines inside multi-line string values, trailing commas, double-
encoded JSON strings, or slightly truncated closing braces. Repairing those
deterministically avoids wasted retry loops and blank canvas cards.
"""
from __future__ import annotations

import json
import re
from typing import Any, Dict, List, Optional, Set, Tuple

_FENCE_RE = re.compile(r"^```(?:json)?\s*|\s*```$", re.IGNORECASE)
_CODE_SPAN_RE = re.compile(r"```[\s\S]*?(?:```|$)|~~~[\s\S]*?(?:~~~|$)|`[^`\n]+`")
_TOOL_CALL_TAG_RE = re.compile(r"<tool_call>\s*(.*?)\s*</tool_call>", re.IGNORECASE | re.DOTALL)
_UNCLOSED_TOOL_TAG_RE = re.compile(r"<tool_call\b[\s\S]*$", re.IGNORECASE)
_TRAILING_TOOL_PREFIX_RE = re.compile(r"<tool_(?:c(?:a(?:l(?:l)?)?)?)?\s*$", re.IGNORECASE)
_TOOL_MARKUP_PREFIX_RE = re.compile(
    r"^\s*(?:<tool_call\b|```(?:json)?\s*\{\s*\"(?:name|widget_type)\"|\{\s*\"(?:name|widget_type)\")",
    re.IGNORECASE,
)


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


def looks_like_tool_markup(text: str) -> bool:
    """True if `text` starts with or contains unprotected tool-call markup outside code blocks."""
    if not text:
        return False
    spans = _protected_code_spans(text)
    for m in re.finditer(r"<tool_call\b", text, re.IGNORECASE):
        if not _inside_any_span(m.start(), spans):
            return True
    if _TOOL_MARKUP_PREFIX_RE.match(text):
        return not _inside_any_span(0, spans) or text.lstrip().startswith("```")
    return False


def strip_dangling_tool_markup(text: str) -> str:
    """Remove unprotected unclosed `<tool_call...` or `<tool_c...` tails while preserving code blocks."""
    if not text:
        return text
    spans = _protected_code_spans(text)
    for m in re.finditer(r"<tool_call\b", text, re.IGNORECASE):
        if not _inside_any_span(m.start(), spans):
            return text[: m.start()].rstrip()
    tail_m = _TRAILING_TOOL_PREFIX_RE.search(text)
    if tail_m and not _inside_any_span(tail_m.start(), spans):
        return text[: tail_m.start()].rstrip()
    return text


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


def _inside_any_span(pos: int, spans: List[Tuple[int, int]]) -> bool:
    return any(start <= pos < end for start, end in spans)


def offered_tool_names(tools: Optional[List[Dict[str, Any]]]) -> Set[str]:
    """Return normalized function names offered in OpenAI tool schemas (empty set when none)."""
    if not tools:
        return set()
    names = {str((t.get("function") or {}).get("name") or "").strip() for t in tools if isinstance(t, dict)}
    return {n for n in names if n}


def extract_inline_tool_calls(
    text: str,
    *,
    allowed_names: Optional[Set[str]] = None,
) -> Tuple[str, List[Dict[str, Any]]]:
    """Recover `<tool_call>{...}</tool_call>` blocks outside code blocks and strip them."""
    if not text or "<tool_call" not in text.lower():
        return text, []
    code_spans = _protected_code_spans(text)
    calls: List[Dict[str, Any]] = []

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

    cleaned = _TOOL_CALL_TAG_RE.sub(_replace, text).strip()
    return cleaned, calls
