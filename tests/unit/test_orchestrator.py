import pytest

from confluence_search.cache import DiskCache
from confluence_search.models import SearchResponse
from confluence_search.orchestrator import ConfluenceSearchOrchestrator
from confluence_search.settings import ConfluenceSettings

pytestmark = pytest.mark.unit


class _FakeClient:
    def __init__(self, payloads):
        self.payloads = payloads
        self.search_calls = 0

    async def stream_search(self, *_, **__):
        self.search_calls += 1
        for payload, next_start, retries in self.payloads:
            yield payload, next_start, retries


class _FetchClient:
    def __init__(self):
        self.calls = 0

    async def fetch_content(self, content_id):
        assert content_id == "999"
        self.calls += 1
        return (
            {
                "id": "999",
                "title": "Runbook",
                "body": {"storage": {"value": "<h1>Runbook</h1><p>Hello <b>team</b></p>"}},
                "version": {"number": 3, "when": "2024-06-02T10:00:00Z"},
                "space": {"key": "MC"},
                "metadata": {"labels": {"results": [{"name": "ops"}]}},
                "ancestors": [{"title": "Docs"}],
                "_links": {
                    "base": "https://confluence.example.com",
                    "webui": "/pages/999",
                },
            },
            0,
        )


@pytest.mark.unit
@pytest.mark.asyncio
async def test_orchestrator_merges_pages_and_strips_highlights():
    payloads = [
        (
            {
                "results": [
                    {
                        "title": "DR Guide",
                        "excerpt": '<p><span class="search-hit">Disaster</span> guide</p>',
                        "url": "https://confluence.example.com/x/abc",
                        "lastModified": "2024-06-01T10:00:00Z",
                        "resultParentContainer": {"title": "Platform"},
                    }
                ],
                "_links": {"next": "https://confluence.example.com/rest/api?start=25"},
            },
            25,
            1,
        )
    ]
    settings = ConfluenceSettings(
        confluence_url="https://confluence.example.com",
        personal_access_token="token",
    )
    orchestrator = ConfluenceSearchOrchestrator(settings=settings, client=_FakeClient(payloads))

    response: SearchResponse = await orchestrator.search("dr", limit=1)

    assert response.hits[0].excerpt == "**Disaster** guide"
    assert response.next_start == 25


@pytest.mark.unit
@pytest.mark.asyncio
async def test_orchestrator_stitches_paginated_results():
    payloads = [
        (
            {
                "results": [
                    {
                        "title": "Runbook Overview",
                        "excerpt": "<p>overview</p>",
                        "url": "https://confluence.example.com/x/a1",
                        "lastModified": "2024-06-01T10:00:00Z",
                        "resultParentContainer": {"title": "Platform"},
                        "_links": {
                            "base": "https://confluence.example.com",
                            "webui": "/pages/111",
                        },
                    },
                    {
                        "title": "DR Guide Capsule",
                        "excerpt": "<p>capsule</p>",
                        "url": "https://confluence.example.com/x/a2",
                        "lastModified": "2024-06-02T10:00:00Z",
                        "resultParentContainer": {"title": "Platform"},
                        "_links": {
                            "base": "https://confluence.example.com",
                            "webui": "/pages/112",
                        },
                    },
                ],
                "_links": {"next": "https://confluence.example.com/rest/api?start=2"},
            },
            2,
            0,
        ),
        (
            {
                "results": [
                    {
                        "title": "DR Guide Deep Dive",
                        "excerpt": "<p>dive</p>",
                        "url": "https://confluence.example.com/x/a3",
                        "lastModified": "2024-06-03T10:00:00Z",
                        "resultParentContainer": {"title": "SRE"},
                        "_links": {
                            "base": "https://confluence.example.com",
                            "webui": "/pages/113",
                        },
                    },
                    {
                        "title": "Overflow",
                        "excerpt": "<p>overflow</p>",
                        "url": "https://confluence.example.com/x/a4",
                        "lastModified": "2024-06-04T10:00:00Z",
                        "resultParentContainer": {"title": "SRE"},
                        "_links": {
                            "base": "https://confluence.example.com",
                            "webui": "/pages/114",
                        },
                    },
                ],
                "_links": {"next": "https://confluence.example.com/rest/api?start=4"},
            },
            4,
            2,
        ),
    ]
    settings = ConfluenceSettings(
        confluence_url="https://confluence.example.com",
        personal_access_token="token",
    )
    orchestrator = ConfluenceSearchOrchestrator(settings=settings, client=_FakeClient(payloads))

    response: SearchResponse = await orchestrator.search(
        "dr guides",
        limit=3,
    )

    assert [hit.title for hit in response.hits] == [
        "Runbook Overview",
        "DR Guide Capsule",
        "DR Guide Deep Dive",
    ]
    assert response.next_start == 4
    assert response.hits[-1].confidence == pytest.approx(0.86)


@pytest.mark.unit
@pytest.mark.asyncio
async def test_orchestrator_respects_dry_run():
    settings = ConfluenceSettings(
        confluence_url="https://confluence.example.com",
        personal_access_token="token",
    )
    orchestrator = ConfluenceSearchOrchestrator(settings=settings, client=_FakeClient([]))

    response = await orchestrator.search("anything", dry_run=True)
    assert response.hits == []


@pytest.mark.unit
@pytest.mark.asyncio
async def test_fetch_content_converts_html_to_markdown():
    settings = ConfluenceSettings(
        confluence_url="https://confluence.example.com",
        personal_access_token="token",
    )
    orchestrator = ConfluenceSearchOrchestrator(settings=settings, client=_FetchClient())

    response = await orchestrator.fetch_content("999")

    assert "# Runbook" in response.content.markdown
    assert "Hello **team**" in response.content.markdown
    assert response.content.version == 3
    assert response.content.ancestors == ["Docs"]


@pytest.mark.unit
@pytest.mark.asyncio
async def test_fetch_content_reads_from_cache(tmp_path):
    settings = ConfluenceSettings(
        confluence_url="https://confluence.example.com",
        personal_access_token="token",
        cache_dir=tmp_path,
        cache_enabled=True,
    )
    cache = DiskCache(settings.cache_path)
    client = _FetchClient()
    orchestrator = ConfluenceSearchOrchestrator(settings=settings, client=client, cache=cache)

    await orchestrator.fetch_content("999")
    assert client.calls == 1

    await orchestrator.fetch_content("999")
    assert client.calls == 1  # second call should use cache


def test_orchestrator_auto_inits_disk_cache(tmp_path):
    settings = ConfluenceSettings(
        confluence_url="https://confluence.example.com",
        personal_access_token="token",
        cache_dir=tmp_path,
        cache_enabled=True,
    )

    orchestrator = ConfluenceSearchOrchestrator(settings=settings, client=_FakeClient([]))

    assert isinstance(orchestrator.cache, DiskCache)


def test_resolve_url_handles_relative_paths():
    settings = ConfluenceSettings(
        confluence_url="https://confluence.example.com/",
        personal_access_token="token",
    )
    orchestrator = ConfluenceSearchOrchestrator(settings=settings)
    payload = {"_links": {"webui": "/spaces/MC"}}
    assert orchestrator._resolve_url(payload) == "https://confluence.example.com/spaces/MC"


def test_extract_labels_missing_values():
    orchestrator = ConfluenceSearchOrchestrator(
        settings=ConfluenceSettings(
            confluence_url="https://confluence.example.com",
            personal_access_token="token",
        )
    )
    assert orchestrator._extract_labels({}) == []


def test_require_value_raises_for_missing_payloads():
    with pytest.raises(ValueError):
        ConfluenceSearchOrchestrator._require_value(None, "missing")


def test_html_to_markdown_prefers_justhtml(monkeypatch):
    class _Doc:
        def __init__(self, html: str):
            self.html = html

        def to_markdown(self) -> str:
            return "converted"

    class _Stub:
        def __call__(self, html):
            return _Doc(html)

    monkeypatch.setattr("confluence_search.orchestrator.JustHTML", _Stub())
    assert ConfluenceSearchOrchestrator._html_to_markdown("<h1>Title</h1>") == "converted"


def test_html_to_markdown_falls_back_on_errors(monkeypatch):
    class _Broken:
        def __call__(self, html):
            class _Doc:
                def to_markdown(self_inner):
                    raise RuntimeError("boom")

            return _Doc()

    monkeypatch.setattr("confluence_search.orchestrator.JustHTML", _Broken())
    assert ConfluenceSearchOrchestrator._html_to_markdown("<b>bold</b>") == "**bold**"


def test_content_helpers_handle_missing_fields():
    assert ConfluenceSearchOrchestrator._extract_storage_html({}) is None
    assert ConfluenceSearchOrchestrator._extract_version_metadata({}) == (None, None)
    assert ConfluenceSearchOrchestrator._extract_history_timestamp({}) is None
    assert (
        ConfluenceSearchOrchestrator._extract_history_timestamp(
            {"history": {"lastUpdated": "invalid"}}
        )
        is None
    )
    assert ConfluenceSearchOrchestrator._extract_ancestors({}) == []


def test_label_results_guard_clauses():
    assert ConfluenceSearchOrchestrator._label_results({}) == []
    assert ConfluenceSearchOrchestrator._label_results({"metadata": {}}) == []
    assert ConfluenceSearchOrchestrator._label_results({"metadata": {"labels": {}}}) == []


@pytest.mark.asyncio
async def test_orchestrator_skips_results_without_url():
    settings = ConfluenceSettings(
        confluence_url="https://confluence.example.com",
        personal_access_token="token",
    )
    payloads = [
        (
            {
                "results": [
                    {
                        "title": "No URL",
                        "excerpt": "<p>restricted</p>",
                        "content": {"id": "99"},
                    }
                ]
            },
            None,
            0,
        )
    ]
    orchestrator = ConfluenceSearchOrchestrator(settings=settings, client=_FakeClient(payloads))

    response = await orchestrator.search("missing url", limit=2)

    assert response.hits == []
    assert response.next_start is None


def test_parse_datetime_handles_none():
    assert ConfluenceSearchOrchestrator._parse_datetime(None) is None


def test_extract_container_returns_none_when_missing():
    assert ConfluenceSearchOrchestrator._extract_container({}) is None


def test_extract_storage_html_handles_missing_storage_dict():
    payload = {"body": {"storage": "invalid"}}
    assert ConfluenceSearchOrchestrator._extract_storage_html(payload) is None


def test_extract_history_timestamp_reads_nested_value():
    payload = {"history": {"lastUpdated": {"when": "2024-05-05T10:00:00Z"}}}
    assert (
        ConfluenceSearchOrchestrator._extract_history_timestamp(payload) == "2024-05-05T10:00:00Z"
    )


@pytest.mark.asyncio
async def test_search_reads_from_cache(tmp_path):
    payloads = [
        (
            {
                "results": [
                    {
                        "title": "Cache Seed",
                        "excerpt": "<p>seed</p>",
                        "url": "https://confluence.example.com/x/seed",
                        "lastModified": "2024-06-01T10:00:00Z",
                        "resultParentContainer": {"title": "Ops"},
                    }
                ]
            },
            None,
            0,
        )
    ]
    cache_root = tmp_path / "cache"
    settings = ConfluenceSettings(
        confluence_url="https://confluence.example.com",
        personal_access_token="token",
        cache_enabled=True,
        cache_dir=cache_root,
    )
    cache = DiskCache(settings.cache_path)
    client = _FakeClient(payloads)
    orchestrator = ConfluenceSearchOrchestrator(settings=settings, client=client, cache=cache)

    await orchestrator.search("cache trial", limit=1)
    assert client.search_calls == 1

    await orchestrator.search("cache trial", limit=1)
    assert client.search_calls == 1  # second call should use cache


@pytest.mark.asyncio
async def test_search_bypass_cache_forces_network(tmp_path):
    payloads = [
        (
            {
                "results": [
                    {
                        "title": "Cache Seed",
                        "excerpt": "<p>seed</p>",
                        "url": "https://confluence.example.com/x/seed",
                        "lastModified": "2024-06-01T10:00:00Z",
                        "resultParentContainer": {"title": "Ops"},
                    }
                ]
            },
            None,
            0,
        )
    ]
    cache_root = tmp_path / "cache-bypass"
    settings = ConfluenceSettings(
        confluence_url="https://confluence.example.com",
        personal_access_token="token",
        cache_enabled=True,
        cache_dir=cache_root,
    )
    cache = DiskCache(settings.cache_path)
    client = _FakeClient(payloads)
    orchestrator = ConfluenceSearchOrchestrator(settings=settings, client=client, cache=cache)

    await orchestrator.search("cache trial", limit=1)
    await orchestrator.search("cache trial", limit=1, bypass_cache=True)

    assert client.search_calls == 2


def test_html_to_markdown_handles_empty_value():
    assert ConfluenceSearchOrchestrator._html_to_markdown(None) == ""


def test_html_to_markdown_when_parser_missing(monkeypatch):
    class _Missing:
        def __call__(self, html):
            raise ImportError("parser missing")

    monkeypatch.setattr("confluence_search.orchestrator.JustHTML", _Missing())
    html = "<h1>Doc</h1><p>Text</p>"
    result = ConfluenceSearchOrchestrator._html_to_markdown(html)
    assert result.startswith("# Doc")


def test_html_to_markdown_falls_back_on_blank_markdown(monkeypatch):
    class _StubJustHTML:
        def __init__(self, html):
            self.html = html

        def to_markdown(self):
            return "   "

    monkeypatch.setattr("confluence_search.orchestrator.JustHTML", _StubJustHTML)

    html = "<p><strong>Bold</strong></p>"
    result = ConfluenceSearchOrchestrator._html_to_markdown(html)

    assert result == "**Bold**"


@pytest.mark.asyncio
async def test_read_cache_returns_none_without_backend(tmp_path):
    settings = ConfluenceSettings(
        confluence_url="https://confluence.example.com",
        personal_access_token="token",
        cache_dir=tmp_path,
        cache_enabled=False,
    )
    orchestrator = ConfluenceSearchOrchestrator(settings=settings, client=_FakeClient([]))

    cached = await orchestrator._read_cache("search", {}, 120)

    assert cached is None


@pytest.mark.asyncio
async def test_write_cache_is_noop_without_backend(tmp_path):
    settings = ConfluenceSettings(
        confluence_url="https://confluence.example.com",
        personal_access_token="token",
        cache_dir=tmp_path,
        cache_enabled=False,
    )
    orchestrator = ConfluenceSearchOrchestrator(settings=settings, client=_FakeClient([]))
    response = SearchResponse(hits=[], next_start=None)

    await orchestrator._write_cache("search", {"query": "noop"}, response)

    assert not tmp_path.exists() or not any(tmp_path.iterdir())


@pytest.mark.asyncio
async def test_search_parallel_merges_results():
    payloads = [
        (
            {
                "results": [
                    {
                        "title": "Parallel Result",
                        "excerpt": "<p>parallel</p>",
                        "url": "https://confluence.example.com/x/p1",
                        "lastModified": "2024-06-01T10:00:00Z",
                        "resultParentContainer": {"title": "Ops"},
                    }
                ]
            },
            None,
            0,
        )
    ]
    settings = ConfluenceSettings(
        confluence_url="https://confluence.example.com",
        personal_access_token="token",
    )
    orchestrator = ConfluenceSearchOrchestrator(settings=settings, client=_FakeClient(payloads))

    response = await orchestrator.search_parallel("parallel result", limit=5)

    assert len(response.hits) >= 1
    assert any("Parallel" in h.title for h in response.hits)


@pytest.mark.asyncio
async def test_search_parallel_skips_results_without_url():
    payloads = [
        (
            {
                "results": [
                    {
                        "title": "No URL",
                        "excerpt": "<p>restricted</p>",
                        "content": {"id": "99"},
                    }
                ]
            },
            None,
            0,
        )
    ]
    settings = ConfluenceSettings(
        confluence_url="https://confluence.example.com",
        personal_access_token="token",
    )
    orchestrator = ConfluenceSearchOrchestrator(settings=settings, client=_FakeClient(payloads))

    response = await orchestrator.search_parallel("no url", limit=2)

    assert response.hits == []


@pytest.mark.asyncio
async def test_search_parallel_handles_task_exception():
    class _FailingClient:
        async def stream_search(self, *_, **__):
            raise RuntimeError("network error")
            yield  # make it an async generator

    settings = ConfluenceSettings(
        confluence_url="https://confluence.example.com",
        personal_access_token="token",
    )
    orchestrator = ConfluenceSearchOrchestrator(settings=settings, client=_FailingClient())

    # Should not raise - exceptions from tasks are caught and ignored
    response = await orchestrator.search_parallel("multi word query fails", limit=5)
    assert response.hits == []
    settings = ConfluenceSettings(
        confluence_url="https://confluence.example.com",
        personal_access_token="token",
    )
    orchestrator = ConfluenceSearchOrchestrator(settings=settings, client=_FakeClient([]))

    response = await orchestrator.search_parallel("", limit=5)

    assert response.hits == []


@pytest.mark.asyncio
async def test_search_parallel_reads_from_cache(tmp_path):
    payloads = [
        (
            {
                "results": [
                    {
                        "title": "Cached Parallel",
                        "excerpt": "<p>cached</p>",
                        "url": "https://confluence.example.com/x/cp1",
                        "lastModified": "2024-06-01T10:00:00Z",
                        "resultParentContainer": {"title": "Ops"},
                    }
                ]
            },
            None,
            0,
        )
    ]
    settings = ConfluenceSettings(
        confluence_url="https://confluence.example.com",
        personal_access_token="token",
        cache_enabled=True,
        cache_dir=tmp_path,
    )
    cache = DiskCache(settings.cache_path)
    client = _FakeClient(payloads)
    orchestrator = ConfluenceSearchOrchestrator(settings=settings, client=client, cache=cache)

    await orchestrator.search_parallel("cached parallel", limit=1)
    first_calls = client.search_calls

    await orchestrator.search_parallel("cached parallel", limit=1)
    assert client.search_calls == first_calls  # second call should use cache
