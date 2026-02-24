"""Shared pydantic models for orchestrator results."""

from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, Field, HttpUrl


class Telemetry(BaseModel):
    """Metadata describing request latency and retry counts."""

    latency_ms: float | None = Field(
        default=None,
        description="End-to-end latency in milliseconds.",
    )
    retries: int = Field(default=0, ge=0, description="Retry attempts made for the request.")
    request_id: str | None = Field(
        default=None,
        description="Optional identifier for future tracing.",
    )
    cache_hit: bool = Field(
        default=False,
        description="Indicates whether the response was served from cache.",
    )
    cache_age_ms: float | None = Field(
        default=None,
        description="Age of the cached payload in milliseconds when cache_hit is true.",
    )


class SearchHit(BaseModel):
    content_id: str | None = Field(
        default=None,
        description="Confluence content identifier for hydration requests.",
    )
    title: str
    excerpt: str = Field(description="Plain-text excerpt with highlight markers removed.")
    url: HttpUrl
    container_title: str | None = Field(
        default=None,
        description="Title of the space or parent container for extra context.",
    )
    space_key: str | None = Field(default=None, description="Space key if provided by the API.")
    last_modified: datetime | None = Field(default=None)
    confidence: float = Field(ge=0.0, le=1.0, default=0.5)


class SearchResponse(BaseModel):
    hits: list[SearchHit]
    next_start: int | None = Field(
        default=None,
        description="When set, indicates the next 'start' value available from `_links.next`.",
    )


class ContentBody(BaseModel):
    id: str
    title: str
    url: HttpUrl
    markdown: str = Field(description="Markdown rendering of the storage HTML body.")
    html: str | None = Field(default=None, description="Raw storage HTML returned by Confluence.")
    space_key: str | None = Field(default=None)
    version: int | None = Field(default=None)
    last_modified: datetime | None = Field(default=None)
    labels: list[str] = Field(default_factory=list)
    ancestors: list[str] = Field(
        default_factory=list,
        description="Ancestor titles in order from root to parent.",
    )


class ContentFetchResponse(BaseModel):
    content: ContentBody
