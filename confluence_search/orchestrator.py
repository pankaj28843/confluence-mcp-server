"""Search orchestration that ties together configuration, translator, and HTTP client."""

from __future__ import annotations

import asyncio
import re
from collections.abc import Iterable
from datetime import datetime
from typing import Any, TypeVar

from justhtml import JustHTML
from pydantic import BaseModel

from .cache import DiskCache
from .client import ConfluenceClient
from .cql import CQLTranslator
from .models import (
    ContentBody,
    ContentFetchResponse,
    SearchHit,
    SearchResponse,
)
from .search_strategy import QueryTerms, merge_and_rank_results
from .settings import ConfluenceSettings

_HTML_TAG_RE = re.compile(r"<[^>]+>")

ResponseModelT = TypeVar("ResponseModelT", bound=BaseModel)


class ConfluenceSearchOrchestrator:
    def __init__(
        self,
        settings: ConfluenceSettings | None = None,
        client: ConfluenceClient | None = None,
        translator: CQLTranslator | None = None,
        cache: DiskCache | None = None,
    ):
        self.settings = settings or ConfluenceSettings()
        self.translator = translator or CQLTranslator()
        self.client = client or ConfluenceClient(self.settings)
        if cache is not None:
            self.cache = cache
        elif self.settings.cache_enabled:
            self.cache = DiskCache(self.settings.cache_path)
        else:
            self.cache = None

    def build_cql(
        self,
        query: str,
        *,
        spaces: Iterable[str] | None = None,
        labels: Iterable[str] | None = None,
        only_titles: bool = False,
        modified_after: str | None = None,
        created_after: str | None = None,
    ) -> str:
        return self.translator.translate(
            query,
            spaces=spaces,
            labels=labels,
            only_titles=only_titles,
            modified_after=modified_after,
            created_after=created_after,
        )

    async def search(
        self,
        query: str,
        *,
        limit: int | None = None,
        spaces: Iterable[str] | None = None,
        labels: Iterable[str] | None = None,
        only_titles: bool = False,
        modified_after: str | None = None,
        created_after: str | None = None,
        dry_run: bool = False,
        bypass_cache: bool = False,
    ) -> SearchResponse:
        limit = limit or self.settings.default_limit
        cql = self.build_cql(
            query,
            spaces=spaces,
            labels=labels,
            only_titles=only_titles,
            modified_after=modified_after,
            created_after=created_after,
        )

        if dry_run:
            return SearchResponse(hits=[], next_start=None)

        cache_key = {
            "query": query,
            "limit": limit,
            "spaces": sorted(spaces) if spaces else None,
            "labels": sorted(labels) if labels else None,
            "titles_only": only_titles,
            "modified_after": modified_after,
            "created_after": created_after,
        }
        cache_enabled = self._use_cache(bypass_cache)
        cached_response = await self._cached_response(
            enabled=cache_enabled,
            bucket="search",
            key=cache_key,
            ttl_seconds=self.settings.cache_search_ttl_seconds,
            model_type=SearchResponse,
        )
        if cached_response is not None:
            return cached_response

        hits: list[SearchHit] = []
        next_start: int | None = None

        async for payload, next_pointer, _retries_used in self.client.stream_search(
            cql=cql,
            limit=limit,
        ):
            for raw in payload.get("results", []):
                try:
                    hit = self._to_hit(raw, len(hits))
                except ValueError:
                    continue
                hits.append(hit)
                if len(hits) >= limit:
                    next_start = next_pointer
                    break
            if len(hits) >= limit:
                break
            next_start = next_pointer

        response = SearchResponse(hits=hits, next_start=next_start)
        await self._persist_cache(
            enabled=cache_enabled,
            bucket="search",
            key=cache_key,
            response_model=response,
        )
        return response

    async def search_parallel(
        self,
        query: str,
        *,
        limit: int | None = None,
        spaces: Iterable[str] | None = None,
        labels: Iterable[str] | None = None,
        only_titles: bool = False,
        modified_after: str | None = None,
        created_after: str | None = None,
        bypass_cache: bool = False,
        max_parallel: int = 3,
    ) -> SearchResponse:
        """Execute parallel searches using divide-and-conquer strategy.

        For multi-term queries, this method:
        1. Splits the query into individual terms
        2. Runs parallel CQL searches (up to max_parallel)
        3. Merges and ranks results based on term overlap

        This approach improves recall for complex queries by finding
        documents that match subsets of terms, while still prioritizing
        results that match the full query.
        """
        limit = limit or self.settings.default_limit
        spaces_list = list(spaces) if spaces else None
        labels_list = list(labels) if labels else None

        # Check cache first (use original query as key)
        cache_key = {
            "query": query,
            "limit": limit,
            "spaces": sorted(spaces_list) if spaces_list else None,
            "labels": sorted(labels_list) if labels_list else None,
            "titles_only": only_titles,
            "modified_after": modified_after,
            "created_after": created_after,
            "parallel": True,
        }
        cache_enabled = self._use_cache(bypass_cache)
        cached_response = await self._cached_response(
            enabled=cache_enabled,
            bucket="search_parallel",
            key=cache_key,
            ttl_seconds=self.settings.cache_search_ttl_seconds,
            model_type=SearchResponse,
        )
        if cached_response is not None:
            return cached_response

        # Parse query into terms
        query_terms = QueryTerms.from_query(query)

        if query_terms.is_empty():
            return SearchResponse(hits=[], next_start=None)

        # Get search variants (full query + individual terms)
        variants = query_terms.get_search_variants()[:max_parallel]

        # Execute searches in parallel
        semaphore = asyncio.Semaphore(max_parallel)

        async def search_variant(variant: str) -> tuple[str, list[SearchHit]]:
            async with semaphore:
                cql = self.build_cql(
                    variant,
                    spaces=spaces_list,
                    labels=labels_list,
                    only_titles=only_titles,
                    modified_after=modified_after,
                    created_after=created_after,
                )
                hits: list[SearchHit] = []

                async for payload, _next, _retries in self.client.stream_search(
                    cql=cql,
                    limit=limit,
                ):
                    for raw in payload.get("results", []):
                        try:
                            hit = self._to_hit(raw, len(hits))
                        except ValueError:
                            continue
                        hits.append(hit)
                        if len(hits) >= limit:
                            break
                    if len(hits) >= limit:
                        break

                return variant, hits

        # Run all searches in parallel
        tasks = [search_variant(v) for v in variants]
        search_results = await asyncio.gather(*tasks, return_exceptions=True)

        # Collect results (excluding exceptions)
        results_by_variant: dict[str, list[SearchHit]] = {}
        for result in search_results:
            if isinstance(result, Exception):
                continue
            variant, hits = result
            results_by_variant[variant] = hits

        # Merge and rank results
        merged_hits = merge_and_rank_results(results_by_variant, query_terms, limit)

        response = SearchResponse(hits=merged_hits, next_start=None)

        await self._persist_cache(
            enabled=cache_enabled,
            bucket="search_parallel",
            key=cache_key,
            response_model=response,
        )
        return response

    async def fetch_content(
        self,
        content_id: str,
        *,
        bypass_cache: bool = False,
    ) -> ContentFetchResponse:
        cache_key = {"content_id": content_id}
        cache_enabled = self._use_cache(bypass_cache)
        cached_response = await self._cached_response(
            enabled=cache_enabled,
            bucket="content",
            key=cache_key,
            ttl_seconds=self.settings.cache_content_ttl_seconds,
            model_type=ContentFetchResponse,
        )
        if cached_response is not None:
            return cached_response
        payload, _retries = await self.client.fetch_content(content_id)
        content = self._to_content_body(payload)
        response = ContentFetchResponse(content=content)
        await self._persist_cache(
            enabled=cache_enabled,
            bucket="content",
            key=cache_key,
            response_model=response,
        )
        return response

    def _use_cache(self, bypass_cache: bool) -> bool:
        return bool(self.cache) and not bypass_cache

    async def _read_cache(
        self,
        bucket: str,
        key: dict[str, Any],
        ttl_seconds: int,
    ) -> tuple[dict[str, Any], float] | None:
        if not self.cache:
            return None
        return await self.cache.read(bucket, key, ttl_seconds)

    async def _write_cache(self, bucket: str, key: dict[str, Any], response_model) -> None:
        if not self.cache:
            return
        payload = response_model.model_dump(mode="json")
        await self.cache.write(bucket, key, payload)

    async def _cached_response(
        self,
        *,
        enabled: bool,
        bucket: str,
        key: dict[str, Any],
        ttl_seconds: int,
        model_type: type[ResponseModelT],
    ) -> ResponseModelT | None:
        if not enabled:
            return None
        cached = await self._read_cache(bucket, key, ttl_seconds)
        if not cached:
            return None
        payload, _age_seconds = cached
        return model_type.model_validate(payload)

    async def _persist_cache(
        self,
        *,
        enabled: bool,
        bucket: str,
        key: dict[str, Any],
        response_model: BaseModel,
    ) -> None:
        if not enabled:
            return
        await self._write_cache(bucket, key, response_model)

    def _to_hit(self, payload: dict, rank: int) -> SearchHit:
        url = self._resolve_url(payload)
        if not url:
            raise ValueError("Confluence result missing URL")
        excerpt = payload.get("excerpt") or ""
        clean_excerpt = self._strip_html(excerpt)

        last_modified = self._parse_datetime(payload.get("lastModified"))
        container_title = self._extract_container(payload)
        space_key = self._extract_space(payload)
        content_id = self._extract_content_id(payload)
        confidence = max(0.35, 1.0 - rank * 0.07)

        return SearchHit(
            content_id=content_id,
            title=payload.get("title", "Untitled"),
            excerpt=clean_excerpt,
            url=url,
            container_title=container_title,
            space_key=space_key,
            last_modified=last_modified,
            confidence=round(confidence, 2),
        )

    @staticmethod
    def _strip_html(value: str) -> str:
        # Replace highlight spans with markdown-like emphasis, then strip other tags.
        highlight = value.replace('<span class="search-hit">', "**").replace("</span>", "**")
        return _HTML_TAG_RE.sub("", highlight).strip()

    @staticmethod
    def _parse_datetime(value: str | None) -> datetime | None:
        if not value:
            return None
        iso = value.replace("Z", "+00:00")
        try:
            return datetime.fromisoformat(iso)
        except ValueError:  # pragma: no cover - guardrail for unexpected formats
            return None

    @staticmethod
    def _extract_container(payload: dict) -> str | None:
        parent = payload.get("resultParentContainer") or payload.get("resultGlobalContainer")
        if isinstance(parent, dict):
            return parent.get("title")
        return None

    @staticmethod
    def _extract_space(payload: dict) -> str | None:
        space = payload.get("space")
        if isinstance(space, dict):
            return space.get("key")
        return None

    @staticmethod
    def _extract_content_id(payload: dict) -> str | None:
        content = payload.get("content") or payload
        if isinstance(content, dict):
            value = content.get("id")
            if value is not None:
                return str(value)
        return None

    def _resolve_url(self, payload: dict) -> str:
        links = payload.get("_links") or {}
        webui = links.get("webui")
        base = links.get("base")
        if base and webui:
            return f"{base}{webui}"
        if webui:
            root = str(self.settings.confluence_url).rstrip("/")
            return f"{root}{webui}"
        return payload.get("url", "") or ""

    @staticmethod
    def _extract_labels(payload: dict) -> list[str]:
        results = ConfluenceSearchOrchestrator._label_results(payload)
        if not results:
            return []
        names: list[str] = []
        for entry in results:
            if isinstance(entry, dict):
                name = entry.get("name")
                if isinstance(name, str):
                    names.append(name)
        return names

    @staticmethod
    def _label_results(payload: dict) -> list[dict]:
        metadata = payload.get("metadata")
        if not isinstance(metadata, dict):
            return []
        labels = metadata.get("labels")
        if not isinstance(labels, dict):
            return []
        results = labels.get("results")
        return results if isinstance(results, list) else []

    def _to_content_body(self, payload: dict) -> ContentBody:
        content_id = self._require_value(
            self._extract_content_id(payload),
            "Content payload missing id",
        )
        url_value = self._require_value(
            self._resolve_url(payload),
            "Content payload missing URL",
        )
        html_body = self._extract_storage_html(payload)
        markdown_body = self._html_to_markdown(html_body)
        version_number, version_timestamp = self._extract_version_metadata(payload)
        history_timestamp = self._extract_history_timestamp(payload)
        return ContentBody(
            id=content_id,
            title=payload.get("title", "Untitled"),
            url=url_value,
            markdown=markdown_body,
            html=html_body,
            space_key=self._extract_space(payload),
            version=version_number,
            last_modified=self._parse_datetime(version_timestamp or history_timestamp),
            labels=self._extract_labels(payload),
            ancestors=self._extract_ancestors(payload),
        )

    @staticmethod
    def _require_value(value: str | None, message: str) -> str:
        if not value:
            raise ValueError(message)
        return value

    @staticmethod
    def _extract_storage_html(payload: dict) -> str | None:
        body = payload.get("body")
        if not isinstance(body, dict):
            return None
        storage = body.get("storage")
        if not isinstance(storage, dict):
            return None
        value = storage.get("value")
        return value if isinstance(value, str) else None

    @staticmethod
    def _extract_version_metadata(payload: dict) -> tuple[object | None, str | None]:
        version = payload.get("version")
        if not isinstance(version, dict):
            return None, None
        return version.get("number"), version.get("when")

    @staticmethod
    def _extract_history_timestamp(payload: dict) -> str | None:
        history = payload.get("history")
        if not isinstance(history, dict):
            return None
        last_updated = history.get("lastUpdated")
        if not isinstance(last_updated, dict):
            return None
        when = last_updated.get("when")
        return when if isinstance(when, str) else None

    @staticmethod
    def _extract_ancestors(payload: dict) -> list[str]:
        ancestors = payload.get("ancestors")
        if not isinstance(ancestors, list):
            return []
        titles: list[str] = []
        for entry in ancestors:
            if isinstance(entry, dict):
                title = entry.get("title")
                if isinstance(title, str):
                    titles.append(title)
        return titles

    @staticmethod
    def _html_to_markdown(html: str | None) -> str:
        if not html:
            return ""
        try:
            doc = JustHTML(html)
            markdown = doc.to_markdown().strip()
            if markdown:
                return markdown
        except Exception:  # pragma: no cover - fallback for parser quirks
            pass
        return ConfluenceSearchOrchestrator._basic_markdown(html)

    @staticmethod
    def _basic_markdown(html: str) -> str:
        transformed = (
            html.replace("<h1>", "# ")
            .replace("</h1>", "\n\n")
            .replace("<h2>", "## ")
            .replace("</h2>", "\n\n")
            .replace("<b>", "**")
            .replace("</b>", "**")
            .replace("<strong>", "**")
            .replace("</strong>", "**")
        )
        return _HTML_TAG_RE.sub("", transformed).strip()
