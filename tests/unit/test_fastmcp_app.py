from datetime import datetime

import pytest

from confluence_search import fastmcp_app
from confluence_search.models import (
    ContentBody,
    ContentFetchResponse,
    SearchHit,
    SearchResponse,
)

pytestmark = pytest.mark.unit


class _StubContext:
    def __init__(self):
        self.messages: list[str] = []
        self.progress_calls: list[tuple[int, int]] = []

    async def info(self, message: str):
        self.messages.append(message)

    async def report_progress(self, *, progress: int, total: int):
        self.progress_calls.append((progress, total))


class _StubOrchestrator:
    def __init__(self):
        self.calls: list[tuple[str, dict]] = []

    async def search(self, *_, **kwargs):
        self.calls.append(("search", kwargs))
        hit = SearchHit(
            content_id="1",
            title="Playbook",
            excerpt="excerpt",
            url="https://confluence.example.com/x/1",
            confidence=0.9,
        )
        return SearchResponse(hits=[hit], next_start=None)

    async def search_parallel(self, *_, **kwargs):
        self.calls.append(("search", kwargs))
        hit = SearchHit(
            content_id="1",
            title="Playbook",
            excerpt="excerpt",
            url="https://confluence.example.com/x/1",
            confidence=0.9,
        )
        return SearchResponse(hits=[hit], next_start=None)

    async def fetch_content(self, content_id):
        self.calls.append(("fetch", {"content_id": content_id}))
        body = ContentBody(
            id="42",
            title="Runbook",
            url="https://confluence.example.com/x/42",
            markdown="# Title",
        )
        return ContentFetchResponse(content=body)


@pytest.mark.asyncio
async def test_fastmcp_tools_delegate_to_orchestrator(monkeypatch):
    orchestrator = _StubOrchestrator()
    monkeypatch.setattr(fastmcp_app, "_ORCHESTRATOR", orchestrator)
    monkeypatch.setattr(fastmcp_app, "_get_orchestrator", lambda: orchestrator)

    ctx = _StubContext()
    search_response = await fastmcp_app.search_confluence("dr guide", limit=2, ctx=ctx)
    fetch_response = await fastmcp_app.fetch_confluence_page("123", ctx=ctx)

    assert search_response["hits"][0]["title"] == "Playbook"
    assert "# Runbook" in fetch_response
    assert "**URL:**" in fetch_response
    assert ctx.messages[0].startswith("Executing Confluence search")
    assert any("Completed search" in message for message in ctx.messages)
    assert ctx.progress_calls[-1] == (100, 100)
    assert {name for name, _ in orchestrator.calls} == {"search", "fetch"}


def test_get_orchestrator_memoizes_instance(monkeypatch):
    class _Sentinel:
        pass

    sentinel = _Sentinel()
    monkeypatch.setattr(fastmcp_app, "ConfluenceSearchOrchestrator", lambda: sentinel)
    monkeypatch.setattr(fastmcp_app, "_ORCHESTRATOR", None)

    first = fastmcp_app._get_orchestrator()
    second = fastmcp_app._get_orchestrator()

    assert first is sentinel
    assert second is sentinel


def test_runtime_config_parses_http_env(monkeypatch):
    monkeypatch.setenv("CONFLUENCE_MCP_TRANSPORT", "http")
    monkeypatch.setenv("CONFLUENCE_MCP_HOST", "0.0.0.0")
    monkeypatch.setenv("CONFLUENCE_MCP_PORT", "9999")

    transport, kwargs = fastmcp_app._runtime_config()

    assert transport == "http"
    assert kwargs == {"host": "0.0.0.0", "port": 9999}


def test_runtime_config_handles_defaults_and_errors(monkeypatch):
    monkeypatch.delenv("CONFLUENCE_MCP_TRANSPORT", raising=False)
    transport, kwargs = fastmcp_app._runtime_config()
    assert transport == "stdio"
    assert kwargs == {}

    monkeypatch.setenv("CONFLUENCE_MCP_TRANSPORT", "invalid")
    with pytest.raises(ValueError):
        fastmcp_app._runtime_config()

    monkeypatch.setenv("CONFLUENCE_MCP_TRANSPORT", "http")
    monkeypatch.setenv("CONFLUENCE_MCP_PORT", "not-a-number")
    with pytest.raises(ValueError):
        fastmcp_app._runtime_config()


def test_runtime_config_uses_fastmcp_defaults(monkeypatch):
    monkeypatch.setenv("CONFLUENCE_MCP_TRANSPORT", "http")
    monkeypatch.delenv("CONFLUENCE_MCP_PORT", raising=False)
    monkeypatch.delenv("CONFLUENCE_MCP_HOST", raising=False)
    monkeypatch.setattr(fastmcp_app.fastmcp_settings, "host", "bind.local")
    monkeypatch.setattr(fastmcp_app.fastmcp_settings, "port", 8123)

    transport, kwargs = fastmcp_app._runtime_config()

    assert transport == "http"
    assert kwargs == {"host": "bind.local", "port": 8123}


@pytest.mark.asyncio
async def test_search_confluence_non_fuzzy_path(monkeypatch):
    orchestrator = _StubOrchestrator()
    monkeypatch.setattr(fastmcp_app, "_ORCHESTRATOR", orchestrator)
    monkeypatch.setattr(fastmcp_app, "_get_orchestrator", lambda: orchestrator)

    result = await fastmcp_app.search_confluence("query", fuzzy=False)

    assert result["hits"][0]["title"] == "Playbook"
    assert any(name == "search" for name, _ in orchestrator.calls)


def test_format_page_markdown_with_all_fields():
    content = ContentBody(
        id="1",
        title="My Page",
        url="https://confluence.example.com/x/1",
        markdown="## Content",
        space_key="MC",
        version=5,
        last_modified=datetime(2024, 6, 1, 10, 0, 0),
        labels=["ops", "runbook"],
        ancestors=["Docs", "Platform"],
    )
    result = fastmcp_app._format_page_markdown(content)

    assert "**Space:** MC" in result
    assert "**Version:** 5" in result
    assert "**Last modified:** 2024-06-01 10:00 UTC" in result
    assert "**Labels:** ops, runbook" in result
    assert "**Ancestors:** Docs > Platform" in result
    assert "## Content" in result
