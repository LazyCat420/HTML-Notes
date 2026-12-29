"""Hedged dual-box local LLM execution for fast, resilient tool-planning passes.

Starts the primary local endpoint immediately and, if a distinct backup endpoint
is available, dispatches a hedged backup after `hedge_delay_s` (or immediately if
the primary fails with a retryable error such as DSML leakage or prompt-echo
corruption). The first endpoint to produce a valid completed stream wins and the
losing task is cancelled cleanly.
"""
from __future__ import annotations

import asyncio
import logging
import os
import time
from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable, List, Optional, Tuple

from app.harness import endpoint_health

logger = logging.getLogger("html_notes.harness.hedging")

DEFAULT_HEDGE_DELAY_S = 1.2
NO_ENDPOINT_ERROR = "No local vLLM endpoint reachable"


def resolve_hedge_delay_s(explicit: Optional[float] = None) -> float:
    if explicit is not None:
        return max(0.0, float(explicit))
    raw = os.getenv("LLM_HEDGE_DELAY_S", str(DEFAULT_HEDGE_DELAY_S))
    try:
        return max(0.0, float(raw))
    except ValueError:
        return DEFAULT_HEDGE_DELAY_S


@dataclass
class HedgeOutcome:
    """Winning stream events plus routing observability metadata."""

    events: List[Any] = field(default_factory=list)
    winning_base: str = ""
    winning_model: str = ""
    hedged: bool = False
    failover_reason: str = ""
    elapsed_ms: int = 0


async def _cancel_tasks(tasks: List[Optional[asyncio.Task[Any]]]) -> None:
    still_open = [t for t in tasks if t is not None and not t.done()]
    for task in still_open:
        task.cancel()
    if still_open:
        await asyncio.gather(*still_open, return_exceptions=True)


async def _timed_attempt(
    base: str,
    model: str,
    runner: Callable[[str, str], Awaitable[List[Any]]],
    retryable_exc: type[Exception],
) -> List[Any]:
    """Measure an individual endpoint call independently of any outer hedge delay."""
    t_call = time.monotonic()
    try:
        events = await runner(base, model)
    except retryable_exc as exc:
        endpoint_health.record_failure(base, hard=bool(getattr(exc, "hard_failure", False)))
        raise
    endpoint_health.record_success(base, (time.monotonic() - t_call) * 1000.0)
    return events


async def _race_hedged_pair(
    primary: Tuple[str, str],
    backup: Tuple[str, str],
    runner: Callable[[str, str], Awaitable[List[Any]]],
    retryable_exc: type[Exception],
    delay: float,
    t0: float,
) -> Tuple[Optional[HedgeOutcome], str, str]:
    """Race primary + delayed backup; return `(outcome_or_none, last_error, failover_reason)`."""
    primary_base, primary_model = primary
    backup_base, backup_model = backup
    last_error = NO_ENDPOINT_ERROR
    failover_reason = ""
    primary_task: asyncio.Task[List[Any]] = asyncio.create_task(
        _timed_attempt(primary_base, primary_model, runner, retryable_exc)
    )
    backup_task: Optional[asyncio.Task[List[Any]]] = None

    try:
        done, _ = await asyncio.wait({primary_task}, timeout=delay)
        if primary_task in done:
            try:
                events = primary_task.result()
                return (
                    HedgeOutcome(
                        events=events,
                        winning_base=primary_base,
                        winning_model=primary_model,
                        hedged=False,
                        elapsed_ms=int((time.monotonic() - t0) * 1000),
                    ),
                    last_error,
                    failover_reason,
                )
            except retryable_exc as e:
                failover_reason = str(e)
                last_error = failover_reason
                logger.warning("Hedge primary failed fast (%s); escalating to %s", primary_base, backup_base)

        backup_task = asyncio.create_task(
            _timed_attempt(backup_base, backup_model, runner, retryable_exc)
        )
        pending: set[asyncio.Task[List[Any]]] = {backup_task}
        if not primary_task.done():
            pending.add(primary_task)

        while pending:
            done_now, pending = await asyncio.wait(pending, return_when=asyncio.FIRST_COMPLETED)
            for task in done_now:
                is_primary = task is primary_task
                t_base = primary_base if is_primary else backup_base
                t_model = primary_model if is_primary else backup_model
                try:
                    events = task.result()
                except retryable_exc as e:
                    err_msg = str(e)
                    last_error = err_msg
                    if is_primary and not failover_reason:
                        failover_reason = err_msg
                    logger.warning("Hedged attempt failed (%s): %s", t_base, err_msg)
                    continue
                await _cancel_tasks(list(pending))
                return (
                    HedgeOutcome(
                        events=events,
                        winning_base=t_base,
                        winning_model=t_model,
                        hedged=True,
                        failover_reason=failover_reason,
                        elapsed_ms=int((time.monotonic() - t0) * 1000),
                    ),
                    last_error,
                    failover_reason,
                )
    finally:
        await _cancel_tasks([primary_task, backup_task])

    return None, last_error, failover_reason


async def run_hedged_attempts(
    attempts: List[Tuple[str, str]],
    runner: Callable[[str, str], Awaitable[List[Any]]],
    retryable_exc: type[Exception],
    *,
    hedge_delay_s: Optional[float] = None,
) -> HedgeOutcome:
    """Race primary + hedged backup across `attempts`; cancel the loser on first valid result."""
    if not attempts:
        raise retryable_exc("No local vLLM attempts available")

    delay = resolve_hedge_delay_s(hedge_delay_s)
    t0 = time.monotonic()

    if len(attempts) == 1:
        base, model = attempts[0]
        events = await _timed_attempt(base, model, runner, retryable_exc)
        return HedgeOutcome(
            events=events,
            winning_base=base,
            winning_model=model,
            hedged=False,
            elapsed_ms=int((time.monotonic() - t0) * 1000),
        )

    outcome, last_error, failover_reason = await _race_hedged_pair(
        attempts[0], attempts[1], runner, retryable_exc, delay, t0
    )
    if outcome is not None:
        return outcome

    for base, model in attempts[2:]:
        try:
            events = await _timed_attempt(base, model, runner, retryable_exc)
            return HedgeOutcome(
                events=events,
                winning_base=base,
                winning_model=model,
                hedged=True,
                failover_reason=failover_reason or last_error,
                elapsed_ms=int((time.monotonic() - t0) * 1000),
            )
        except retryable_exc as e:
            last_error = str(e)
            logger.warning("Fallback attempt failed (%s): %s", base, last_error)

    raise retryable_exc(last_error)
