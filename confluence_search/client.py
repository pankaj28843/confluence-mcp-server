"""Async HTTP client for Confluence REST calls."""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import AsyncGenerator
from typing import Any
from urllib.parse import parse_qs, quote, urlparse
from uuid import uuid4

import httpx

from .settings import ConfluenceSettings


class ConfluenceClient:
    """Lightweight wrapper around httpx for Confluence REST search APIs."""

    def __init__(self, settings: ConfluenceSettings):
        self.settings = settings
        self.logger = logging.getLogger("confluence_search.client")

    async def stream_search(
        self,
        cql: str,
        limit: int,
        excerpt: str = "highlight",
        start: int = 0,
    ) -> AsyncGenerator[tuple[dict[str, Any], int | None, int], None]:
        """Yield result pages, `_links.next`, and retry counts."""

        collected = 0
        next_start = start
        while collected < limit:
            page_limit = min(self.settings.page_size, limit - collected)
            payload, retries_used = await self._request(
                "GET",
                "/content/search",
                params={
                    "cql": cql,
                    "limit": page_limit,
                    "start": next_start,
                    "excerpt": excerpt,
                },
            )
            results = payload.get("results", [])
            if not results:
                break
            collected += len(results)
            next_pointer = self._extract_next_start(payload)
            yield payload, next_pointer, retries_used

            if next_pointer is None:
                break
            next_start = next_pointer

    async def health_check(self) -> dict[str, Any]:
        payload, _ = await self._request(
            "GET",
            "/content/search",
            params={"cql": "type=page", "limit": 1},
        )
        return payload

    async def fetch_content(self, content_id: str) -> tuple[dict[str, Any], int]:
        payload, retries = await self._request(
            "GET",
            f"/content/{quote(content_id, safe='')}",
            params={
                "expand": "body.storage,metadata.labels,version,space,ancestors",
            },
        )
        return payload, retries

    async def _request(
        self,
        method: str,
        path: str,
        params: dict[str, Any] | None = None,
    ) -> tuple[dict[str, Any], int]:
        url = f"{self.settings.rest_base}{path}"
        headers = {
            "Authorization": f"Bearer {self.settings.personal_access_token.get_secret_value()}",
            "Accept": "application/json",
            "User-Agent": self.settings.user_agent,
        }

        tries = 0
        backoff = self.settings.retry_backoff_seconds
        request_id = uuid4().hex[:8]
        sanitized_params = self._sanitize_params(params)
        while True:
            try:
                tries += 1
                start = time.perf_counter()
                self.logger.info(
                    "confluence.request.start",
                    extra={
                        "request_id": request_id,
                        "method": method,
                        "url": url,
                        "params": sanitized_params,
                    },
                )
                async with httpx.AsyncClient(
                    timeout=self.settings.request_timeout,
                    verify=self.settings.verify_tls,
                ) as client:
                    response = await client.request(method, url, params=params, headers=headers)
                response.raise_for_status()
                retry_count = max(0, tries - 1)
                elapsed = round((time.perf_counter() - start) * 1000, 2)
                self.logger.info(
                    "confluence.request.success",
                    extra={
                        "request_id": request_id,
                        "status": response.status_code,
                        "elapsed_ms": elapsed,
                        "retries": retry_count,
                    },
                )
                return response.json(), retry_count
            except httpx.HTTPError as exc:
                elapsed = round((time.perf_counter() - start) * 1000, 2)
                self.logger.warning(
                    "confluence.request.error",
                    extra={
                        "request_id": request_id,
                        "status": getattr(getattr(exc, "response", None), "status_code", None),
                        "elapsed_ms": elapsed,
                        "retries": tries - 1,
                        "detail": str(exc),
                    },
                )
                if tries > self.settings.max_retries:
                    raise
                await asyncio.sleep(backoff)
                backoff *= 2

    @staticmethod
    def _extract_next_start(payload: dict[str, Any]) -> int | None:
        links = payload.get("_links") or {}
        next_link = links.get("next")
        if not next_link:
            return None
        parsed = urlparse(next_link)
        try:
            start_values = parse_qs(parsed.query).get("start")
            if not start_values:
                return None
            return int(start_values[0])
        except (ValueError, TypeError):  # pragma: no cover - guardrail
            return None

    @staticmethod
    def _sanitize_params(params: dict[str, Any] | None) -> dict[str, Any] | None:
        if not params:
            return None
        allowed = {}
        for key in ("limit", "start", "excerpt"):
            if key in params:
                allowed[key] = params[key]
        if "cql" in params:
            allowed["cql"] = str(params["cql"])[:200]
        return allowed
