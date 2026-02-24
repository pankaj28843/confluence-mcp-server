"""Runtime configuration for the Confluence search orchestrator."""

from __future__ import annotations

from pathlib import Path
from typing import Any, ClassVar

from pydantic import AliasChoices, AnyHttpUrl, Field, SecretStr, TypeAdapter, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class ConfluenceSettings(BaseSettings):
    """Pydantic Settings wrapper that pulls from env vars, .env, or CLI overrides."""

    confluence_url: str = Field(
        ...,
        validation_alias=AliasChoices("CONFLUENCE_URL", "confluence_url"),
        description="Base URL for the Confluence instance (no trailing slash needed).",
    )
    personal_access_token: SecretStr = Field(
        ...,
        validation_alias=AliasChoices(
            "CONFLUENCE_PERSONAL_ACCESS_TOKEN",
            "CONFLUENCE_PAT",
            "personal_access_token",
        ),
        description="Personal access token used for bearer auth.",
    )
    request_timeout: float = Field(
        20.0,
        ge=1.0,
        description="HTTP timeout in seconds for each Confluence request.",
    )
    max_retries: int = Field(
        3,
        ge=0,
        le=5,
        description="Maximum retry attempts for transient HTTP failures.",
    )
    retry_backoff_seconds: float = Field(
        1.0,
        ge=0.1,
        description="Initial exponential backoff in seconds between retries.",
    )
    user_agent: str = Field(
        "ConfluenceSearchMCP/0.1",
        description="Custom User-Agent header so admins can trace orchestrator traffic.",
    )
    verify_tls: bool = Field(
        True,
        description=(
            "Whether to enforce TLS certificate validation (toggle for sandbox testing only)."
        ),
    )
    default_limit: int = Field(
        5,
        ge=1,
        le=50,
        description="Default number of search results to return.",
    )
    page_size: int = Field(
        25,
        ge=1,
        le=50,
        description="Number of Confluence results to request per page when paginating.",
    )
    cache_enabled: bool = Field(
        True,
        validation_alias=AliasChoices("CONFLUENCE_CACHE_ENABLED", "cache_enabled"),
        description="Toggle disk caching of orchestrator responses.",
    )
    cache_dir: Path = Field(
        Path(".cache/confluence_mcp"),
        validation_alias=AliasChoices("CONFLUENCE_CACHE_DIR", "cache_dir"),
        description="Directory where cached responses are stored.",
    )
    cache_search_ttl_seconds: int = Field(
        300,
        ge=0,
        validation_alias=AliasChoices("CONFLUENCE_CACHE_TTL_SEARCH", "cache_search_ttl_seconds"),
        description="TTL for cached search responses in seconds.",
    )
    cache_content_ttl_seconds: int = Field(
        900,
        ge=0,
        validation_alias=AliasChoices("CONFLUENCE_CACHE_TTL_CONTENT", "cache_content_ttl_seconds"),
        description="TTL for cached content hydration responses in seconds.",
    )
    cache_space_ttl_seconds: int = Field(
        3600,
        ge=0,
        validation_alias=AliasChoices("CONFLUENCE_CACHE_TTL_SPACE", "cache_space_ttl_seconds"),
        description="TTL for cached space metadata responses in seconds.",
    )

    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    _url_adapter: ClassVar[TypeAdapter[AnyHttpUrl]] = TypeAdapter(AnyHttpUrl)

    @field_validator("confluence_url", mode="before")
    @classmethod
    def _strip_trailing_slash(cls, value: Any) -> str:
        # Confluence REST documentation expects no trailing slash duplication.
        trimmed = str(value).strip().rstrip("/")
        cls._url_adapter.validate_python(trimmed)
        return trimmed

    @field_validator("cache_dir", mode="before")
    @classmethod
    def _expand_cache_dir(cls, value: Any) -> Path:
        return Path(str(value)).expanduser()

    @property
    def rest_base(self) -> str:
        """Return the REST base path used for API calls."""

        base = str(self.confluence_url).rstrip("/")
        return f"{base}/rest/api"

    @property
    def cache_path(self) -> Path:
        """Resolved cache directory for disk-backed persistence."""

        return self.cache_dir.resolve()
