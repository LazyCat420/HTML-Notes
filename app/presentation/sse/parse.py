"""Stdlib-only parser for one SSE ``data:`` line.

Shared by the LLM gateway and the offline benchmark so both ignore comments,
keep-alives, malformed JSON, non-object payloads and the ``[DONE]`` sentinel the
same way.
"""
from __future__ import annotations

import json
from typing import Any, Dict, Optional


def parse_sse_data_line(raw_line: str) -> Optional[Dict[str, Any]]:
    """Return the JSON object on ``data: ...``, or None for noise/sentinels."""
    if not isinstance(raw_line, str):
        return None
    line = raw_line.strip()
    if not line or not line.startswith("data:"):
        return None
    data_str = line[5:].strip()
    if not data_str or data_str == "[DONE]":
        return None
    try:
        parsed = json.loads(data_str)
    except (TypeError, ValueError):
        return None
    return parsed if isinstance(parsed, dict) else None
