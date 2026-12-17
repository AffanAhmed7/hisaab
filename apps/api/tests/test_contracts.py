"""Adapter contract tests: every implementation of a protocol must behave identically.

Each test runs against the in-memory adapter and the real one (Postgres / Redis / S3). Postgres
and Redis variants skip when their service isn't configured; S3 runs on in-process moto.
"""

from __future__ import annotations

import asyncio
from typing import Any

import pytest

from app.infra.audits import AuditStatus, InMemoryAuditRepository
from app.infra.blobs import LocalFileBlobStore, MemoryBlobStore, S3BlobStore
from app.infra.event_log import InMemoryEventLog
from app.schemas.events import AuditSummary, DoneEvent, ErrorEvent, ProgressEvent

S = AuditStatus


# ------------------------------------------------------------------ audit repository
@pytest.fixture(params=["memory", "postgres"])
def repo(request: pytest.FixtureRequest) -> Any:
    if request.param == "memory":
        return InMemoryAuditRepository()
    from app.infra.postgres import PostgresAuditRepository

    return PostgresAuditRepository(request.getfixturevalue("pg_pool"))


async def test_create_and_get(repo):
    rec = await repo.create(language="Urdu", disco_hint="LESCO", image_key="a/upload.jpg")
    got = await repo.get(rec.id)
    assert got is not None
    assert (got.status, got.language, got.disco_hint, got.image_key) == (
        S.QUEUED,
        "Urdu",
        "LESCO",
        "a/upload.jpg",
    )
    assert await repo.get("missing") is None


async def test_transition_is_compare_and_set(repo):
    rec = await repo.create(language="English", disco_hint=None, image_key=None)
    assert await repo.transition(rec.id, S.RUNNING, expect={S.QUEUED})
    assert not await repo.transition(rec.id, S.RUNNING, expect={S.QUEUED})  # already moved on
    assert await repo.transition(rec.id, S.FAILED)  # unconditional
    assert (await repo.get(rec.id)).status is S.FAILED
    assert not await repo.transition("missing", S.DONE)


async def test_concurrent_resumes_have_exactly_one_winner(repo):
    rec = await repo.create(language="English", disco_hint=None, image_key=None)
    await repo.transition(rec.id, S.WAITING)
    results = await asyncio.gather(
        *(repo.transition(rec.id, S.RUNNING, expect={S.WAITING}) for _ in range(20))
    )
    assert results.count(True) == 1


async def test_expired_and_delete(repo):
    rec = await repo.create(language="English", disco_hint=None, image_key=None)
    assert await repo.expired(ttl_s=3600) == []
    assert await repo.expired(ttl_s=-1) == [rec.id]
    await repo.delete(rec.id)
    assert await repo.get(rec.id) is None
    await repo.delete(rec.id)  # idempotent


# ------------------------------------------------------------------ event log
@pytest.fixture(params=["memory", "redis"])
def log(request: pytest.FixtureRequest) -> Any:
    if request.param == "memory":
        return InMemoryEventLog()
    from app.infra.redis import RedisEventLog

    return RedisEventLog(
        request.getfixturevalue("redis_client"),
        ttl_s=60,
        block_ms=200,
        prefix=request.getfixturevalue("key_prefix"),
    )


DONE = DoneEvent(summary=AuditSummary(findings=0, issues=0, estimated_overcharge_pkr=None))


async def collect(log, audit_id: str = "a", after: int = 0) -> list[tuple[int, str]]:
    return [(i, getattr(e, "message", e.type)) async for i, e in log.subscribe(audit_id, after)]


async def test_ids_are_gapless_and_replay_respects_after(log):
    ids = [await log.publish("a", ProgressEvent(node="ocr", message=m)) for m in "xyz"]
    assert ids == [1, 2, 3]
    await log.publish("a", DONE)
    assert await collect(log) == [(1, "x"), (2, "y"), (3, "z"), (4, "done")]
    assert await collect(log, after=2) == [(3, "z"), (4, "done")]


async def test_events_round_trip_with_types(log):
    await log.publish("a", ErrorEvent(code="extraction_failed", message="unreadable"))
    [(seq, event)] = [x async for x in log.subscribe("a")]
    assert seq == 1 and isinstance(event, ErrorEvent) and event.code == "extraction_failed"


async def test_live_subscribers_all_receive_new_events(log):
    tasks = [asyncio.create_task(collect(log)) for _ in range(3)]
    await asyncio.sleep(0.05)
    await log.publish("a", ProgressEvent(node="ocr", message="late"))
    await log.publish("a", DONE)
    results = await asyncio.wait_for(asyncio.gather(*tasks), 5)
    assert results == [[(1, "late"), (2, "done")]] * 3


async def test_streams_are_isolated_and_forgettable(log):
    await log.publish("a", ProgressEvent(node="ocr", message="for a"))
    await log.publish("b", DONE)
    assert await collect(log, "b") == [(1, "done")]
    await log.forget("a")
    await log.publish("a", DONE)
    assert await collect(log, "a") == [(1, "done")]  # a fresh stream after forget


# ------------------------------------------------------------------ blob store
@pytest.fixture(params=["memory", "local", "s3"])
def blobs_impl(request: pytest.FixtureRequest, tmp_path) -> Any:
    if request.param == "memory":
        return MemoryBlobStore()
    if request.param == "local":
        return LocalFileBlobStore(tmp_path)
    return S3BlobStore.from_url(
        request.getfixturevalue("s3_bucket"),
        endpoint=request.getfixturevalue("s3_endpoint"),
        region="us-east-1",
    )


async def test_blob_round_trip_and_overwrite(blobs_impl):
    await blobs_impl.put("a1/upload.jpg", b"\xff\xd8 first")
    await blobs_impl.put("a1/upload.jpg", b"\xff\xd8 second")
    assert await blobs_impl.get("a1/upload.jpg") == b"\xff\xd8 second"


async def test_missing_blob_is_file_not_found(blobs_impl):
    with pytest.raises(FileNotFoundError):
        await blobs_impl.get("nope/upload.jpg")


async def test_delete_prefix_removes_one_audit_only(blobs_impl):
    for key in ("a1/upload.jpg", "a1/processed.png", "a10/upload.jpg"):
        await blobs_impl.put(key, b"x")
    await blobs_impl.delete_prefix("a1/")
    for key in ("a1/upload.jpg", "a1/processed.png"):
        with pytest.raises(FileNotFoundError):
            await blobs_impl.get(key)
    assert await blobs_impl.get("a10/upload.jpg") == b"x"  # `a1/` must not match `a10/`
    await blobs_impl.delete_prefix("a1/")  # idempotent


@pytest.mark.parametrize("key", ["../escape", "/abs", "a/../../x", ""])
async def test_unsafe_keys_are_rejected(blobs_impl, key):
    with pytest.raises(ValueError):
        await blobs_impl.put(key, b"x")


def test_s3_url_must_name_a_bucket():
    for bad in ("https://bucket/x", "s3://", "bills"):
        with pytest.raises(ValueError, match="s3://bucket"):
            S3BlobStore.from_url(bad)
