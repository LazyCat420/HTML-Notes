"""Concurrent bounded page-text fetching for search result enrichment."""
from __future__ import annotations

import asyncio
import logging

logger = logging.getLogger("html_notes.services.page_fetch")


async def fetch_top_result_page_texts(
    results: list,
    *,
    limit: int,
    max_chars: int = 2500,
    timeout_s: float = 14.0,
    context_label: str = "",
) -> list:
    """Concurrently read up to `limit` search result pages with a hard timeout."""
    from app.services import search as search_service

    top_results = list(results[:max(0, limit)])
    if not top_results:
        return []

    async def _read_one(result_item: dict) -> str:
        fetch_fn = search_service._fetch_news_page_text
        try:
            return await fetch_fn(result_item, max_chars=max_chars)
        except TypeError:
            # Support 1-argument monkeypatches in unit tests (e.g. `lambda n: ""`)
            res = fetch_fn(result_item)
            return await res if asyncio.iscoroutine(res) else (res or "")

    try:
        return list(await asyncio.wait_for(
            asyncio.gather(*(_read_one(item) for item in top_results)),
            timeout=timeout_s,
        ))
    except asyncio.TimeoutError:
        if context_label:
            logger.info("%s: page reads timed out, using snippets", context_label)
        return []
