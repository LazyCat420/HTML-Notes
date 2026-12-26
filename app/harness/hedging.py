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

logger = logging.getLogger("html_notes.harness.hedging")

DEFAULT_HEDGE_DELAY_S = 2.5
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
    last_error = NO_ENDPOINT_ERROR

    # Fast path: single candidate or hedging disabled
    if len(attempts) == 1:
        base, model = attempts[0]
        events = await runner(base, model)
        return HedgeOutcome(
            events=events,
            winning_base=base,
            winning_model=model,
            hedged=False,
            elapsed_ms=int((time.monotonic() - t0) * 1000),
        )

    # Hedged pair: primary = attempts[0], backup = attempts[1]; remaining attempts are sequential fallbacks.
    primary_base, primary_model = attempts[0]
    backup_base, backup_model = attempts[1]
    hedged = False
    failover_reason = ""

    primary_task: asyncio.Task[List[Any]] = asyncio.create_task(runner(primary_base, primary_model))
    backup_task: Optional[asyncio.Task[List[Any]]] = None

    try:
        # Wait up to `delay` for primary to finish cleanly before firing the backup.
        done, _ = await asyncio.wait({primary_task}, timeout=delay)
        if primary_task in done:
            try:
                events = primary_task.result()
                return HedgeOutcome(
                    events=events,
                    winning_base=primary_base,
                    winning_model=primary_model,
                    hedged=False,
                    elapsed_ms=int((time.monotonic() - t0) * 1000),
                )
            except retryable_exc as e:
                failover_reason = str(e)
                last_error = failover_reason
                logger.warning("Hedge primary failed fast (%s); escalating to %s", primary_base, backup_base)

        # Launch hedged backup (either primary is still slow or primary already failed retryably).
        hedged = True
        backup_task = asyncio.create_task(runner(backup_base, backup_model))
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
                # Winner! Cancel any remaining in-flight task.
                for loser in pending:
                    loser.cancel()
                if pending:
                    await asyncio.gather(*pending, return_exceptions=True)
                return HedgeOutcome(
                    events=events,
                    winning_base=t_base,
                    winning_model=t_model,
                    hedged=hedged,
                    failover_reason=failover_reason,
                    elapsed_ms=int((time.monotonic() - t0) * 1000),
                )
    finally:
        for task in (primary_task, backup_task):
            if task is not None and not task.done():
                task.cancel()
        still_open = [t for t in (primary_task, backup_task) if t is not None and not t.done()]
        if still_open:
            await asyncio.gather(*still_open, return_exceptions=True)

    # Sequential failover across any remaining candidates beyond the hedged pair.
    for base, model in attempts[2:]:
        try:
            events = await runner(base, model)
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
