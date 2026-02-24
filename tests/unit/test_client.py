from __future__ import annotations

from typing import Any

import httpx
import pytest

from confluence_search.client import ConfluenceClient
from confluence_search.settings import ConfluenceSettings

pytestmark = pytest.mark.unit


class _StubClient(ConfluenceClient):
    def __init__(self, settings: ConfluenceSettings, responses: list[tuple[dict[str, Any], int]]):
        super().__init__(settings)
        self._responses = list(responses)
        self.calls: list[tuple[str, str, dict[str, Any]]] = []

    @property
    def remaining(self) -> int:
        return len(self._responses)

    async def _request(
        self,
        method: str,
        path: str,
        params: dict[str, Any] | None = None,
    ) -> tuple[dict[str, Any], int]:
        self.calls.append((method, path, dict(params or {})))
        if not self._responses:
            raise AssertionError("No queued responses remain")
        entry = self._responses.pop(0)
        if isinstance(entry, tuple) and len(entry) == 3:
            payload, _, retries = entry
        else:
            payload, retries = entry
        return payload, retries


class _FakeResponse:
    def __init__(
        self, payload: dict[str, Any], *, status_code: int = 200, error: Exception | None = None
    ):  # noqa: E501
        self._payload = payload
        self.status_code = status_code
        self._error = error

    def json(self) -> dict[str, Any]:
        return self._payload

    def raise_for_status(self) -> None:
        if self._error:
            raise self._error


class _AsyncClientFactory:
    def __init__(self, responses: list[_FakeResponse]):
        self.responses = list(responses)
        self.calls: list[dict[str, Any]] = []

    def __call__(self, *_, **__):  # pragma: no cover - helper used only in tests
        factory = self

        class _ContextManager:
            async def __aenter__(self_inner):
                return self_inner

            async def __aexit__(self_inner, exc_type, exc, tb):
                return False

            async def request(self_inner, method, url, params=None, headers=None):
                factory.calls.append(
                    {"method": method, "url": url, "params": params, "headers": headers}
                )  # noqa: E501
                if not factory.responses:
                    raise AssertionError("No queued responses remaining")
                return factory.responses.pop(0)

        return _ContextManager()


def _http_error(status_code: int = 500) -> httpx.HTTPStatusError:
    request = httpx.Request("GET", "https://confluence.example.com/rest/api/content/search")
    response = httpx.Response(status_code=status_code, request=request)
    return httpx.HTTPStatusError("boom", request=request, response=response)


@pytest.mark.unit
@pytest.mark.asyncio
async def test_stream_search_respects_limit_and_next_pointer():
    settings = ConfluenceSettings(
        confluence_url="https://confluence.example.com",
        personal_access_token="token",
    )
    responses = [
        (
            {
                "results": [{"id": "1"}, {"id": "2"}],
                "_links": {
                    "next": "https://confluence.example.com/rest/api/content/search?start=2",
                },
            },
            1,
        ),
        (
            {
                "results": [{"id": "3"}],
                "_links": {
                    "next": "https://confluence.example.com/rest/api/content/search?start=99",
                },
            },
            0,
        ),
        (
            {
                "results": [{"id": "4"}],
            },
            0,
        ),
    ]
    client = _StubClient(settings, responses)

    pages: list[tuple[int | None, int | None, int]] = []
    async for payload, next_pointer, retries in client.stream_search(cql="space = OPS", limit=3):
        pages.append((len(payload.get("results", [])), next_pointer, retries))

    assert [(size, pointer) for size, pointer, _ in pages] == [(2, 2), (1, 99)]
    assert [call[2]["limit"] for call in client.calls] == [3, 1]
    assert [call[2]["start"] for call in client.calls] == [0, 2]
    assert [call[2]["excerpt"] for call in client.calls] == ["highlight", "highlight"]
    assert client.remaining == 1


@pytest.mark.unit
@pytest.mark.asyncio
async def test_stream_search_stops_when_empty_page():
    settings = ConfluenceSettings(
        confluence_url="https://confluence.example.com",
        personal_access_token="token",
    )
    responses = [
        (
            {
                "results": [],
            },
            None,
            0,
        )
    ]
    client = _StubClient(settings, responses)

    pages = [payload async for payload, *_ in client.stream_search(cql="space = OPS", limit=5)]
    assert pages == []


@pytest.mark.asyncio
async def test_stream_search_breaks_when_next_pointer_missing():
    settings = ConfluenceSettings(
        confluence_url="https://confluence.example.com",
        personal_access_token="token",
    )
    responses = [
        (
            {
                "results": [{"id": "1"}],
            },
            0,
        )
    ]
    client = _StubClient(settings, responses)

    pages = [payload async for payload, *_ in client.stream_search(cql="space = OPS", limit=5)]

    assert len(pages) == 1
    assert client.remaining == 0


def test_extract_next_start_handles_missing_and_invalid():
    payload = {
        "_links": {
            "next": "https://confluence.example.com/rest/api/content/search?limit=5&start=10"
        }
    }
    assert ConfluenceClient._extract_next_start(payload) == 10
    assert (
        ConfluenceClient._extract_next_start(
            {"_links": {"next": "https://confluence.example.com/rest/api/content/search?limit=5"}}
        )
        is None
    )
    assert ConfluenceClient._extract_next_start({"_links": {"next": "?start=bad"}}) is None
    assert ConfluenceClient._extract_next_start({}) is None


def test_sanitize_params_truncates_cql_and_whitelists_keys():
    long_cql = "type=page " + "AND label=ops " * 40
    params = {
        "cql": long_cql,
        "limit": 50,
        "start": 0,
        "excerpt": "highlight",
        "expand": "metadata.labels",
    }
    sanitized = ConfluenceClient._sanitize_params(params)

    assert set(sanitized.keys()) == {"cql", "limit", "start", "excerpt"}
    assert len(sanitized["cql"]) == 200
    assert sanitized["limit"] == 50
    assert sanitized["start"] == 0
    assert sanitized["excerpt"] == "highlight"

    assert ConfluenceClient._sanitize_params(None) is None


def test_sanitize_params_handles_custom_objects():
    class _CQL:
        def __str__(self):
            return "type=page"

    params = {"cql": _CQL(), "limit": 10}
    sanitized = ConfluenceClient._sanitize_params(params)

    assert sanitized["cql"] == "type=page"


@pytest.mark.unit
@pytest.mark.asyncio
async def test_request_retries_then_succeeds(monkeypatch):
    settings = ConfluenceSettings(
        confluence_url="https://confluence.example.com",
        personal_access_token="token",
    )
    error_response = _FakeResponse({}, error=_http_error(502))
    success_response = _FakeResponse({"ok": True})
    factory = _AsyncClientFactory([error_response, success_response])
    monkeypatch.setattr("confluence_search.client.httpx.AsyncClient", factory)

    slept: list[float] = []

    async def fake_sleep(duration: float) -> None:
        slept.append(duration)

    monkeypatch.setattr("confluence_search.client.asyncio.sleep", fake_sleep)

    client = ConfluenceClient(settings)
    payload, retries = await client._request("GET", "/content/search", params={"start": 0})

    assert payload == {"ok": True}
    assert retries == 1
    assert slept == [settings.retry_backoff_seconds]
    assert len(factory.calls) == 2
    assert factory.calls[0]["params"] == {"start": 0}


@pytest.mark.unit
@pytest.mark.asyncio
async def test_request_raises_after_max_retries(monkeypatch):
    settings = ConfluenceSettings(
        confluence_url="https://confluence.example.com",
        personal_access_token="token",
        max_retries=1,
    )
    factory = _AsyncClientFactory(
        [
            _FakeResponse({}, error=_http_error(500)),
            _FakeResponse({}, error=_http_error(500)),
        ]
    )
    monkeypatch.setattr("confluence_search.client.httpx.AsyncClient", factory)

    async def fake_sleep(_):
        return None

    monkeypatch.setattr("confluence_search.client.asyncio.sleep", fake_sleep)

    client = ConfluenceClient(settings)

    with pytest.raises(httpx.HTTPStatusError):
        await client._request("GET", "/content/search")

    assert len(factory.calls) == 2


@pytest.mark.unit
@pytest.mark.asyncio
async def test_health_check_invokes_expected_params(monkeypatch):
    captured: dict[str, Any] = {}

    async def fake_request(self, method, path, params=None):
        captured.update({"method": method, "path": path, "params": params})
        return {"size": 1}, 0

    monkeypatch.setattr(ConfluenceClient, "_request", fake_request)

    settings = ConfluenceSettings(
        confluence_url="https://confluence.example.com",
        personal_access_token="token",
    )
    client = ConfluenceClient(settings)
    payload = await client.health_check()

    assert payload == {"size": 1}
    assert captured == {
        "method": "GET",
        "path": "/content/search",
        "params": {"cql": "type=page", "limit": 1},
    }


@pytest.mark.unit
@pytest.mark.asyncio
async def test_fetch_content_uses_expected_path(monkeypatch):
    calls: list[tuple[str, str, dict[str, Any] | None]] = []

    async def fake_request(self, method, path, params=None):
        calls.append((method, path, params))
        return {"results": []}, 0

    monkeypatch.setattr(ConfluenceClient, "_request", fake_request)

    settings = ConfluenceSettings(
        confluence_url="https://confluence.example.com",
        personal_access_token="token",
    )
    client = ConfluenceClient(settings)

    await client.fetch_content("123")

    assert calls[0][1] == "/content/123"
