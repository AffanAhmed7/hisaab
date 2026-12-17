"""Blob storage for images. Graph state holds only keys, so checkpoints stay small.

LocalFileBlobStore for dev/single node; an S3/R2/Supabase adapter implements the same protocol.
"""

from __future__ import annotations

import asyncio
import re
from pathlib import Path
from typing import Protocol

_SAFE_KEY = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._/-]{0,200}$")


class BlobStore(Protocol):
    async def put(self, key: str, data: bytes) -> None: ...
    async def get(self, key: str) -> bytes: ...
    async def delete_prefix(self, prefix: str) -> None: ...


def _check(key: str) -> str:
    if not _SAFE_KEY.match(key) or ".." in key:
        raise ValueError(f"unsafe blob key: {key!r}")
    return key


class MemoryBlobStore:
    def __init__(self) -> None:
        self._data: dict[str, bytes] = {}

    async def put(self, key: str, data: bytes) -> None:
        self._data[_check(key)] = data

    async def get(self, key: str) -> bytes:
        try:
            return self._data[_check(key)]
        except KeyError as e:
            raise FileNotFoundError(key) from e

    async def delete_prefix(self, prefix: str) -> None:
        for k in [k for k in self._data if k.startswith(prefix)]:
            del self._data[k]


class LocalFileBlobStore:
    def __init__(self, root: Path) -> None:
        self.root = root.resolve()
        self.root.mkdir(parents=True, exist_ok=True)

    def _path(self, key: str) -> Path:
        p = (self.root / _check(key)).resolve()
        if self.root not in p.parents:
            raise ValueError(f"blob key escapes root: {key!r}")
        return p

    async def put(self, key: str, data: bytes) -> None:
        path = self._path(key)

        def _write() -> None:
            path.parent.mkdir(parents=True, exist_ok=True)
            tmp = path.with_suffix(path.suffix + ".tmp")
            tmp.write_bytes(data)
            tmp.replace(path)  # atomic on the same filesystem

        await asyncio.to_thread(_write)

    async def get(self, key: str) -> bytes:
        return await asyncio.to_thread(self._path(key).read_bytes)

    async def delete_prefix(self, prefix: str) -> None:
        base = self._path(prefix.rstrip("/"))

        def _rm() -> None:
            if base.is_dir():
                for f in sorted(base.rglob("*"), reverse=True):
                    f.unlink() if f.is_file() else f.rmdir()
                base.rmdir()

        await asyncio.to_thread(_rm)
