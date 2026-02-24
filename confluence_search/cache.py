"""Disk-backed cache helpers for orchestrator responses."""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
import time
from pathlib import Path
from typing import Any


class DiskCache:
    """Simple JSON cache that stores payloads under hashed filenames."""

    def __init__(self, base_dir: Path):
        self.base_dir = base_dir
        self.base_dir.mkdir(parents=True, exist_ok=True)
        self._locks: dict[str, asyncio.Lock] = {}

    def _lock_for(self, bucket: str, key: str) -> asyncio.Lock:
        lock_key = f"{bucket}:{key}"
        lock = self._locks.get(lock_key)
        if lock is None:
            lock = asyncio.Lock()
            self._locks[lock_key] = lock
        return lock

    @staticmethod
    def _normalize(data: dict[str, Any]) -> str:
        return json.dumps(data, sort_keys=True, separators=(",", ":"))

    def _hash_key(self, data: dict[str, Any]) -> str:
        normalized = self._normalize(data)
        return hashlib.sha256(normalized.encode("utf-8")).hexdigest()

    def _bucket_path(self, bucket: str) -> Path:
        bucket_path = self.base_dir / bucket
        bucket_path.mkdir(parents=True, exist_ok=True)
        return bucket_path

    async def read(
        self,
        bucket: str,
        key_data: dict[str, Any],
        ttl_seconds: int,
    ) -> tuple[dict[str, Any], float] | None:
        if ttl_seconds <= 0:
            return None
        cache_key = self._hash_key(key_data)
        path = self._bucket_path(bucket) / f"{cache_key}.json"
        if not path.exists():
            return None
        try:
            raw_text = await asyncio.to_thread(path.read_text, encoding="utf-8")
            payload = json.loads(raw_text)
        except (OSError, json.JSONDecodeError):
            await asyncio.to_thread(path.unlink, missing_ok=True)
            return None
        created = payload.get("created")
        if not isinstance(created, (int, float)):
            await asyncio.to_thread(path.unlink, missing_ok=True)
            return None
        age_seconds = time.time() - created
        if age_seconds > ttl_seconds:
            await asyncio.to_thread(path.unlink, missing_ok=True)
            return None
        data = payload.get("payload")
        if not isinstance(data, dict):
            await asyncio.to_thread(path.unlink, missing_ok=True)
            return None
        return data, age_seconds

    async def write(
        self,
        bucket: str,
        key_data: dict[str, Any],
        payload: dict[str, Any],
    ) -> None:
        cache_key = self._hash_key(key_data)
        path = self._bucket_path(bucket) / f"{cache_key}.json"
        record = json.dumps(
            {
                "created": time.time(),
                "payload": payload,
            },
            separators=(",", ":"),
        )
        lock = self._lock_for(bucket, cache_key)
        async with lock:
            temp_path = path.with_suffix(".tmp")
            await asyncio.to_thread(temp_path.write_text, record, "utf-8")
            await asyncio.to_thread(os.replace, temp_path, path)
