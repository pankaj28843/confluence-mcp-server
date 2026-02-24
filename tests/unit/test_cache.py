from __future__ import annotations

import json

import pytest

from confluence_search.cache import DiskCache

pytestmark = pytest.mark.unit


@pytest.mark.asyncio
async def test_disk_cache_read_write(tmp_path):
    cache = DiskCache(tmp_path)
    key = {"query": "dr"}
    payload = {"results": [1, 2, 3]}

    await cache.write("search", key, payload)
    cached = await cache.read("search", key, ttl_seconds=60)

    assert cached is not None
    data, age = cached
    assert data == payload
    assert age >= 0


@pytest.mark.asyncio
async def test_disk_cache_expires_entries(tmp_path, monkeypatch):
    base_time = 1_700_000_000
    monkeypatch.setattr("confluence_search.cache.time.time", lambda: base_time)
    cache = DiskCache(tmp_path)
    key = {"query": "soon-to-expire"}
    payload = {"value": "payload"}

    await cache.write("search", key, payload)

    monkeypatch.setattr("confluence_search.cache.time.time", lambda: base_time + 601)
    cached = await cache.read("search", key, ttl_seconds=600)

    assert cached is None


@pytest.mark.asyncio
async def test_disk_cache_handles_corruption(tmp_path):
    cache = DiskCache(tmp_path)
    key = {"query": "corrupt"}
    payload = {"value": 1}

    await cache.write("search", key, payload)

    hashed = cache._hash_key(key)
    path = cache._bucket_path("search") / f"{hashed}.json"
    path.write_text("{bad json", encoding="utf-8")

    cached = await cache.read("search", key, ttl_seconds=60)

    assert cached is None
    assert not path.exists()


@pytest.mark.asyncio
async def test_disk_cache_drops_records_without_created(tmp_path):
    cache = DiskCache(tmp_path)
    key = {"query": "missing-created"}

    hashed = cache._hash_key(key)
    path = cache._bucket_path("search") / f"{hashed}.json"
    path.write_text(json.dumps({"payload": {"value": 1}}), encoding="utf-8")

    cached = await cache.read("search", key, ttl_seconds=60)

    assert cached is None
    assert not path.exists()


@pytest.mark.asyncio
async def test_disk_cache_drops_records_with_non_dict_payload(tmp_path, monkeypatch):
    base_time = 1_700_000_000
    monkeypatch.setattr("confluence_search.cache.time.time", lambda: base_time)
    cache = DiskCache(tmp_path)
    key = {"query": "non-dict"}

    hashed = cache._hash_key(key)
    path = cache._bucket_path("search") / f"{hashed}.json"
    path.write_text(
        json.dumps({"created": base_time, "payload": [1, 2, 3]}),
        encoding="utf-8",
    )

    cached = await cache.read("search", key, ttl_seconds=600)

    assert cached is None
    assert not path.exists()


@pytest.mark.asyncio
async def test_disk_cache_skips_reads_when_ttl_disabled(tmp_path):
    cache = DiskCache(tmp_path)
    key = {"query": "ttl-off"}
    payload = {"value": "cached"}

    await cache.write("search", key, payload)
    cached = await cache.read("search", key, ttl_seconds=0)

    assert cached is None
    # Entry remains on disk because TTL guard returns before touching the file.
    assert (cache._bucket_path("search") / f"{cache._hash_key(key)}.json").exists()
