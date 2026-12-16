"""Shared base HTTP client and URL resolution for Central Hub service connectors."""
from __future__ import annotations

import logging
import os
from typing import Any, Dict, Optional

import httpx

logger = logging.getLogger("html_notes.hub.base")


def resolve_service_url(
    explicit_url: Optional[str],
    *,
    config_attr: str,
    env_var: str,
    default_url: str,
) -> str:
    """Resolve a hub service base URL from explicit arg, app.config, env var, or default."""
    from app import config as app_config

    return (
        explicit_url
        or getattr(app_config, config_attr, None)
        or os.getenv(env_var, default_url)
    ).rstrip("/")


class BaseHubClient:
    """Common URL resolution, JSON GET logging, and cache invalidation hook for hub connectors."""

    def __init__(
        self,
        service_name: str,
        base_url: Optional[str] = None,
        *,
        config_attr: str,
        env_var: str,
        default_url: str,
    ) -> None:
        self.service_name = service_name
        self.base_url = resolve_service_url(
            base_url,
            config_attr=config_attr,
            env_var=env_var,
            default_url=default_url,
        )

    def invalidate_cache(self) -> None:
        """Clear any in-memory caches held by this hub client (overridden by subclasses)."""

    async def _get_json(
        self,
        path: str,
        *,
        params: Optional[Dict[str, Any]] = None,
        headers: Optional[Dict[str, str]] = None,
        timeout: float = 8.0,
        connect_timeout: float = 3.0,
        default: Any = None,
    ) -> Any:
        """Perform a fail-open GET request returning parsed JSON or `default` with uniform debug logs."""
        try:
            async with httpx.AsyncClient(timeout=httpx.Timeout(timeout, connect=connect_timeout)) as client:
                response = await client.get(f"{self.base_url}{path}", params=params, headers=headers)
                if response.status_code == 200:
                    return response.json()
                logger.debug("[%s] GET %s -> HTTP %s", self.service_name, path, response.status_code)
        except Exception as exc:
            logger.debug("[%s] GET %s failed (%s): %s", self.service_name, path, type(exc).__name__, exc)
        return default
