"""Blob storage for images. Graph state holds only keys, so checkpoints stay small.

Adapters: `MemoryBlobStore` (tests), `LocalFileBlobStore` (single node) and `S3BlobStore`
(AWS S3, Cloudflare R2, MinIO; shared by every API instance).
"""

from __future__ import annotations

import asyncio
import re
from pathlib import Path
from typing import TYPE_CHECKING, Protocol
from urllib.parse import urlparse

if TYPE_CHECKING:
    from obstore.store import S3Store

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


class S3BlobStore:
    """Any S3-compatible object store, via obstore (async bindings to Rust's `object_store`).

    Credentials come from the standard AWS environment (`AWS_ACCESS_KEY_ID`,
    `AWS_SECRET_ACCESS_KEY`, `AWS_SESSION_TOKEN`, or an instance/task role), never from Hisaab's
    own settings. Requires the `s3` extra.
    """

    _DELETE_BATCH = 1000  # S3 DeleteObjects limit

    def __init__(self, store: S3Store) -> None:
        self.store = store

    @classmethod
    def from_url(
        cls, url: str, *, endpoint: str | None = None, region: str | None = None
    ) -> S3BlobStore:
        """`s3://bucket` or `s3://bucket/key/prefix`. `endpoint` selects R2/MinIO; an http://
        endpoint (local MinIO, tests) also enables plain HTTP and path-style addressing."""
        from obstore.store import S3Store

        parsed = urlparse(url)
        if parsed.scheme != "s3" or not parsed.netloc:
            raise ValueError(f"blob url must look like s3://bucket[/prefix], got {url!r}")
        config: dict[str, str | bool] = {}
        if endpoint:
            config["endpoint"] = endpoint
            config["virtual_hosted_style_request"] = False
        if region:
            config["region"] = region
        store = S3Store(
            parsed.netloc,
            prefix=parsed.path.strip("/") or None,
            client_options={"allow_http": bool(endpoint and endpoint.startswith("http://"))},
            **config,  # type: ignore[arg-type]
        )
        return cls(store)

    async def put(self, key: str, data: bytes) -> None:
        import obstore

        await obstore.put_async(self.store, _check(key), data)

    async def get(self, key: str) -> bytes:
        import obstore

        result = await obstore.get_async(self.store, _check(key))  # FileNotFoundError if missing
        return bytes(await result.bytes_async())

    async def delete_prefix(self, prefix: str) -> None:
        """Delete every object under `prefix/` (path-segment match: `ab/` never matches `abc/`)."""
        import obstore

        paths: list[str] = []
        async for batch in obstore.list(self.store, prefix=_check(prefix.rstrip("/"))):
            paths.extend(meta["path"] for meta in batch)
        for i in range(0, len(paths), self._DELETE_BATCH):
            await obstore.delete_async(self.store, paths[i : i + self._DELETE_BATCH])

    async def ping(self) -> None:
        """Readiness: one cheap LIST proves the endpoint, bucket and credentials all work."""
        import obstore

        async for _ in obstore.list(self.store, prefix="_ready", chunk_size=1):
            break
