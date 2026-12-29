"""Adaptive local LLM endpoint health, latency EWMA, and LAS canary load ranking.

Shared by `LLMGateway` (agentic harness) and `fast_llm_json` (fast paths) so an
idle healthy box automatically promotes ahead of a heavily loaded or offline box
while keeping all configured cluster IPs available across cluster mode switches.
"""
from __future__ import annotations

import asyncio
import logging
import time
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import urlparse

import httpx

logger = logging.getLogger("html_notes.harness.endpoint_health")

_DEFAULT_EWMA_MS = 4000.0
_EWMA_ALPHA = 0.35
_SOFT_COOLDOWN_S = 60.0
_HARD_COOLDOWN_S = 180.0
_CANARY_TTL_S = 15.0
_CANARY_MAX_AGE_S = 45.0
_CANARY_TIMEOUT_S = 0.8
_BUSY_RUNNING_THRESHOLD = 4
_DIRECT_BUSY_PENALTY_MS = 8000.0
_SHIM_BUSY_PENALTY_MS = 6000.0

_EWMA_MS: Dict[str, float] = {}
# base -> cooldown_until_epoch
_COOLDOWN_UNTIL: Dict[str, float] = {}
_CANARY_STATE: Dict[str, Any] = {"attempt_ts": 0.0, "ok_ts": 0.0, "upstreams": []}
_CANARY_TASK: Optional[asyncio.Task[Any]] = None


def _norm(base: str) -> str:
    return (base or "").strip().rstrip("/")


def _host_of(base: str) -> str:
    try:
        return (urlparse(base).hostname or "").strip().lower()
    except ValueError:
        return ""


def record_success(base: str, elapsed_ms: float) -> None:
    """Update rolling EWMA latency and clear any failure cooldown for `base`."""
    key = _norm(base)
    if not key:
        return
    sample = max(50.0, min(float(elapsed_ms), 60000.0))
    prev = _EWMA_MS.get(key)
    _EWMA_MS[key] = sample if prev is None else ((1.0 - _EWMA_ALPHA) * prev + _EWMA_ALPHA * sample)
    _COOLDOWN_UNTIL.pop(key, None)


def record_failure(base: str, *, hard: bool = False) -> None:
    """Place `base` in cooldown (`180s` hard, `60s` soft) without shortening an active hard cooldown."""
    key = _norm(base)
    if not key:
        return
    now = time.time()
    new_until = now + (_HARD_COOLDOWN_S if hard else _SOFT_COOLDOWN_S)
    prev_until = _COOLDOWN_UNTIL.get(key, 0.0)
    _COOLDOWN_UNTIL[key] = max(prev_until, new_until)


def is_cooling(
    base: str,
    *,
    now: Optional[float] = None,
    extra_failures: Optional[Dict[str, float]] = None,
    extra_window_s: float = _SOFT_COOLDOWN_S,
) -> bool:
    """True when `base` failed within its active cooldown window."""
    key = _norm(base)
    if not key:
        return False
    ts_now = time.time() if now is None else now
    if _COOLDOWN_UNTIL.get(key, 0.0) > ts_now:
        return True
    if extra_failures:
        ext = extra_failures.get(key) or extra_failures.get(base) or 0.0
        if ext > (ts_now - extra_window_s):
            return True
    return False


def _upstream_is_busy(u: Dict[str, Any]) -> bool:
    running = u.get("running")
    if isinstance(running, (int, float)) and running >= _BUSY_RUNNING_THRESHOLD:
        return True
    in_flight = u.get("in_flight")
    max_conc = u.get("max_concurrent")
    return (
        isinstance(in_flight, (int, float))
        and isinstance(max_conc, (int, float))
        and max_conc > 0
        and in_flight >= max_conc
    )


def _upstream_is_idle(u: Dict[str, Any]) -> bool:
    if u.get("up") is not True:
        return False
    running = u.get("running")
    in_flight = u.get("in_flight")
    return (not running or running == 0) and (not in_flight or in_flight == 0)


def _fresh_canary_upstreams() -> List[Dict[str, Any]]:
    ok_ts = float(_CANARY_STATE.get("ok_ts") or 0.0)
    if ok_ts <= 0.0 or (time.monotonic() - ok_ts) > _CANARY_MAX_AGE_S:
        return []
    return list(_CANARY_STATE.get("upstreams") or [])


def _canary_status_for_base(base: str, upstreams: List[Dict[str, Any]]) -> Tuple[bool, float]:
    """Return `(is_down, load_penalty_ms)` for `base` from fresh LAS canary data."""
    if not upstreams:
        return False, 0.0
    if "/vllm-shim/" in base:
        has_busy = any(u.get("up") is True and _upstream_is_busy(u) for u in upstreams)
        has_idle = any(_upstream_is_idle(u) for u in upstreams)
        return False, (_SHIM_BUSY_PENALTY_MS if (has_busy and has_idle) else 0.0)
    host = _host_of(base)
    if not host:
        return False, 0.0
    for u in upstreams:
        if str(u.get("ip") or "").strip().lower() != host:
            continue
        if u.get("up") is False:
            return True, _DIRECT_BUSY_PENALTY_MS
        if _upstream_is_busy(u):
            return False, _DIRECT_BUSY_PENALTY_MS
        running = u.get("running")
        if isinstance(running, (int, float)) and running > 0:
            return False, float(running) * 800.0
        return False, 0.0
    return False, 0.0


def rank_bases(
    bases: List[str],
    *,
    explicit_model: Optional[str] = None,
    model_cache: Optional[Dict[str, Tuple[float, List[str]]]] = None,
    failure_cache: Optional[Dict[str, float]] = None,
) -> List[str]:
    """Order endpoints: explicit-model matches -> fastest/idle healthy -> cooling/down."""
    now = time.time()
    upstreams = _fresh_canary_upstreams()
    indexed = list(enumerate(bases))

    def _sort_key(item: Tuple[int, str]) -> Tuple[int, float, int]:
        idx, base = item
        key = _norm(base)
        down_canary, penalty = _canary_status_for_base(key, upstreams)
        cooling = down_canary or is_cooling(key, now=now, extra_failures=failure_cache)
        if cooling:
            tier = 2
        elif explicit_model and model_cache and key in model_cache and explicit_model in model_cache[key][1]:
            tier = 0
        else:
            tier = 1
        score = _EWMA_MS.get(key, _DEFAULT_EWMA_MS) + penalty
        return (tier, score, idx)

    return [base for _, base in sorted(indexed, key=_sort_key)]


def set_canary_upstreams(upstreams: List[Dict[str, Any]], *, ts: Optional[float] = None) -> None:
    """Inject a canary upstream snapshot (used by refresh and unit tests)."""
    stamp = time.monotonic() if ts is None else ts
    _CANARY_STATE["upstreams"] = [u for u in (upstreams or []) if isinstance(u, dict)]
    _CANARY_STATE["attempt_ts"] = stamp
    _CANARY_STATE["ok_ts"] = stamp


async def refresh_canary_if_stale(
    las_url: str,
    headers: Optional[Dict[str, str]] = None,
    client: Optional[httpx.AsyncClient] = None,
) -> None:
    """Best-effort refresh of LAS `/vllm-shim/canary` load metadata (15s TTL, fail-open)."""
    if not las_url:
        return
    now_mono = time.monotonic()
    if (now_mono - float(_CANARY_STATE.get("attempt_ts") or 0.0)) < _CANARY_TTL_S:
        return
    _CANARY_STATE["attempt_ts"] = now_mono
    url = f"{_norm(las_url)}/vllm-shim/canary"
    own_client = client is None
    try:
        if own_client:
            client = httpx.AsyncClient(timeout=httpx.Timeout(_CANARY_TIMEOUT_S, connect=_CANARY_TIMEOUT_S))
        resp = await client.get(url, headers=headers or {}, timeout=_CANARY_TIMEOUT_S)
        if resp.status_code == 200:
            body = resp.json()
            if isinstance(body, dict) and isinstance(body.get("upstreams"), list):
                _CANARY_STATE["upstreams"] = [u for u in body["upstreams"] if isinstance(u, dict)]
                _CANARY_STATE["ok_ts"] = time.monotonic()
    except (httpx.HTTPError, asyncio.TimeoutError, OSError, ValueError) as exc:
        logger.debug("Canary load refresh skipped (%s): %s", url, exc)
    finally:
        if own_client and client is not None:
            await client.aclose()


def refresh_canary_background(las_url: str, headers: Optional[Dict[str, str]] = None) -> None:
    """Trigger a non-blocking canary refresh when stale so chat turns never stall on LAS."""
    global _CANARY_TASK
    if not las_url:
        return
    if (time.monotonic() - float(_CANARY_STATE.get("attempt_ts") or 0.0)) < _CANARY_TTL_S:
        return
    if _CANARY_TASK is not None and not _CANARY_TASK.done():
        return
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        return
    _CANARY_TASK = loop.create_task(refresh_canary_if_stale(las_url, headers=headers))


def reset() -> None:
    """Clear all adaptive latency, failure cooldown, and canary caches."""
    global _CANARY_TASK
    _EWMA_MS.clear()
    _COOLDOWN_UNTIL.clear()
    _CANARY_STATE["attempt_ts"] = 0.0
    _CANARY_STATE["ok_ts"] = 0.0
    _CANARY_STATE["upstreams"] = []
    if _CANARY_TASK is not None and not _CANARY_TASK.done():
        _CANARY_TASK.cancel()
    _CANARY_TASK = None
