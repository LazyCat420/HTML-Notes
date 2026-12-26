"""Resilient JSON repair and inline tool-call recovery for local LLM outputs.

Local models occasionally emit tool arguments with markdown code fences, raw
unescaped newlines inside multi-line string values, trailing commas, double-
encoded JSON strings, or slightly truncated closing braces. Repairing those
deterministically avoids wasted retry loops and blank canvas cards.
"""
from __future__ import annotations

import json
import re
from typing import Any, Dict, List, Optional, Tuple

_FENCE_RE = re.compile(r"^```(?:json)?\s*|\s*```$", re.IGNORECASE)
_TOOL_CALL_TAG_RE = re.compile(r"<tool_call>\s*(.*?)\s*</tool_call>", re.IGNORECASE | re.DOTALL)
_TOOL_MARKUP_PREFIX_RE = re.compile(
    r"^\s*(?:<tool_call\b|```(?:json)?\s*\{\s*\"(?:name|widget_type)\"|\{\s*\"(?:name|widget_type)\")",
    re.IGNORECASE,
)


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


def _close_truncated_json(text: str) -> str:
    """Attempt to close an unterminated string or missing closing braces/brackets."""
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
    if in_string:
        if escaped and base.endswith("\\"):
            base = base[:-1]
        suffix += '"'
    if stack:
        suffix += "".join(reversed(stack))
    return base + suffix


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


def _slice_outer_object(text: str) -> str:
    start = text.find("{")
    if start < 0:
        return text
    end = text.rfind("}")
    if end > start:
        return text[start : end + 1]
    return text[start:]


def parse_llm_json_object(raw: Any) -> Tuple[Optional[Dict[str, Any]], Optional[str]]:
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
    sliced = _slice_outer_object(cleaned)
    escaped = _escape_control_chars_in_strings(sliced)
    no_trailing = _strip_trailing_commas(escaped)
    closed = _strip_trailing_commas(_close_truncated_json(no_trailing))

    for candidate in (cleaned, sliced, escaped, no_trailing, closed):
        parsed = _try_loads_dict(candidate)
        if parsed is not None:
            return parsed, None

    try:
        json.loads(stripped)
    except json.JSONDecodeError as e:
        return None, f"Invalid JSON arguments: {e}"
    return None, "Arguments must be a JSON object."


def looks_like_tool_markup(text: str) -> bool:
    """True if `text` starts with or contains raw tool-call markup that must not stream to chat."""
    if not text:
        return False
    low = text.lower()
    if "<tool_call" in low:
        return True
    return bool(_TOOL_MARKUP_PREFIX_RE.match(text))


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


def extract_inline_tool_calls(text: str) -> Tuple[str, List[Dict[str, Any]]]:
    """Recover `<tool_call>{...}</tool_call>` blocks from prose and strip them from visible text."""
    if not text or "<tool_call" not in text.lower():
        return text, []
    calls: List[Dict[str, Any]] = []

    def _replace(match: re.Match[str]) -> str:
        parsed, _err = parse_llm_json_object(match.group(1))
        if parsed is not None:
            normalized = _normalize_inline_tool_payload(parsed, len(calls))
            if normalized is not None:
                calls.append(normalized)
                return ""
        return match.group(0)

    cleaned = _TOOL_CALL_TAG_RE.sub(_replace, text).strip()
    return cleaned, calls
