"""FastMCP server exposing the shared Confluence search orchestrator."""

import os
from typing import Annotated, Any

from fastmcp import Context, FastMCP
from fastmcp import settings as fastmcp_settings
from pydantic import Field

from .orchestrator import ConfluenceSearchOrchestrator

mcp = FastMCP(name="ConfluenceSearchServer", mask_error_details=True)
_ORCHESTRATOR: ConfluenceSearchOrchestrator | None = None
_TRANSPORT_ENV = "CONFLUENCE_MCP_TRANSPORT"
_HOST_ENV = "CONFLUENCE_MCP_HOST"
_PORT_ENV = "CONFLUENCE_MCP_PORT"


def _get_orchestrator() -> ConfluenceSearchOrchestrator:
    global _ORCHESTRATOR
    if _ORCHESTRATOR is None:
        _ORCHESTRATOR = ConfluenceSearchOrchestrator()
    return _ORCHESTRATOR


def _register_tool(func, *, description: str, annotations: dict[str, Any]) -> None:
    """Register the coroutine with FastMCP while preserving the callable."""

    mcp.tool(description=description, annotations=annotations)(func)


async def search_confluence(
    query: Annotated[str, Field(description="Natural language query to translate into CQL.")],
    limit: Annotated[int, Field(ge=1, le=25, description="Maximum number of hits to return.")] = 5,
    spaces: Annotated[
        list[str] | None,
        Field(default=None, description="Optional list of space keys to filter."),
    ] = None,
    labels: Annotated[
        list[str] | None,
        Field(default=None, description="Optional list of labels to filter."),
    ] = None,
    titles_only: Annotated[
        bool,
        Field(default=False, description="Restrict search to titles only."),
    ] = False,
    fuzzy: Annotated[
        bool,
        Field(
            default=True,
            description="Enable fuzzy search with parallel term splitting for better recall.",
        ),
    ] = True,
    modified_after: Annotated[
        str | None,
        Field(
            default="1y",
            description=(
                "Only return pages modified after this point. "
                "Shorthand: '1d', '7d', '30d', '90d', '6M', '1y', '2y', '5y'. "
                "Or ISO date: '2025-01-01'. "
                "Default '2y' (last 2 years). Set to null for all time."
            ),
        ),
    ] = "2y",
    created_after: Annotated[
        str | None,
        Field(
            default=None,
            description=(
                "Only return pages created after this point. "
                "Same format as modified_after. Default: no filter."
            ),
        ),
    ] = None,
    ctx: Context | None = None,
) -> dict:
    """Execute a highlighted CQL search via the shared Confluence orchestrator.

    By default, only returns pages modified within the last 2 years. Archived
    and trashed pages are always excluded (not configurable).
    Set modified_after to null to search all time periods.

    When fuzzy=True (default), uses a divide-and-conquer strategy:
    1. Splits multi-word queries into individual terms
    2. Runs parallel CQL searches for each term
    3. Merges and ranks results based on term overlap
    """
    orchestrator = _get_orchestrator()
    if ctx:
        await ctx.info("Executing Confluence search (read-only).")

    if fuzzy:
        response = await orchestrator.search_parallel(
            query,
            limit=limit,
            spaces=spaces,
            labels=labels,
            only_titles=titles_only,
            modified_after=modified_after,
            created_after=created_after,
        )
    else:
        response = await orchestrator.search(
            query,
            limit=limit,
            spaces=spaces,
            labels=labels,
            only_titles=titles_only,
            modified_after=modified_after,
            created_after=created_after,
        )

    if ctx:
        await ctx.report_progress(progress=100, total=100)
        await ctx.info("Completed search.")
    return response.model_dump()


async def fetch_confluence_page(
    content_id: Annotated[
        str,
        Field(description="Numeric content identifier returned by Confluence search."),
    ],
    ctx: Context | None = None,
) -> str:
    orchestrator = _get_orchestrator()
    if ctx:
        await ctx.info(f"Fetching Confluence page {content_id}.")
    response = await orchestrator.fetch_content(content_id)
    if ctx:
        await ctx.report_progress(progress=100, total=100)
        await ctx.info("Completed content fetch.")
    return _format_page_markdown(response.content)


def _format_page_markdown(content) -> str:
    """Render a ContentBody as a self-contained markdown document.

    Metadata appears in the first ~10 lines so consumers can read just the
    header without loading the entire body into context.
    """
    lines: list[str] = [f"# {content.title}", ""]
    lines.append(f"**URL:** {content.url}")
    if content.space_key:
        lines.append(f"**Space:** {content.space_key}")
    if content.version is not None:
        lines.append(f"**Version:** {content.version}")
    if content.last_modified:
        lines.append(f"**Last modified:** {content.last_modified.strftime('%Y-%m-%d %H:%M UTC')}")
    if content.labels:
        lines.append(f"**Labels:** {', '.join(content.labels)}")
    if content.ancestors:
        lines.append(f"**Ancestors:** {' > '.join(content.ancestors)}")
    lines += ["", "---", ""]
    if content.markdown:
        lines.append(content.markdown)
    return "\n".join(lines)


_register_tool(
    search_confluence,
    description="Execute a highlighted CQL search via the shared Confluence orchestrator.",
    annotations={
        "title": "Search Confluence",
        "readOnlyHint": True,
        "openWorldHint": True,
    },
)


_register_tool(
    fetch_confluence_page,
    description="Hydrate a Confluence page’s storage body, version data, and ancestry.",
    annotations={
        "title": "Fetch Confluence page",
        "readOnlyHint": True,
    },
)


def _runtime_config() -> tuple[str, dict[str, Any]]:
    transport = (os.getenv(_TRANSPORT_ENV) or "stdio").strip().lower()
    if transport not in {"stdio", "http", "sse", "streamable-http"}:
        raise ValueError(
            "Unsupported transport override. Use stdio, http, sse, or streamable-http."
        )

    run_kwargs: dict[str, Any] = {}
    if transport in {"http", "sse", "streamable-http"}:
        host = os.getenv(_HOST_ENV) or fastmcp_settings.host
        port_value = os.getenv(_PORT_ENV)
        if port_value:
            try:
                port = int(port_value)
            except ValueError as exc:  # pragma: no cover - defensive parsing
                raise ValueError("CONFLUENCE_MCP_PORT must be an integer.") from exc
        else:
            port = fastmcp_settings.port
        run_kwargs["host"] = host
        run_kwargs["port"] = port
    return transport, run_kwargs


if __name__ == "__main__":  # pragma: no cover
    transport, kwargs = _runtime_config()
    mcp.run(transport=transport, **kwargs)
