"""Postgres and Redis adapters, and two API instances sharing them (skip without services)."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

import httpx
import pytest
from asgi_lifespan import LifespanManager

from app.core.config import Settings
from app.core.errors import RateLimited
from app.infra import postgres
from app.infra.blobs import MemoryBlobStore
from app.main import create_app
from tests.conftest import TEST_REDIS_URL
from tests.test_api import parse_sse

# ------------------------------------------------------------------ migrations


async def test_migrations_are_idempotent(pg_pool):
    assert await postgres.migrate(pg_pool) == []  # pg_pool already migrated once
    async with pg_pool.connection() as conn:
        cur = await conn.execute("SELECT version FROM schema_migrations")
        assert [r["version"] for r in await cur.fetchall()] == ["0001_audits"]


async def test_edited_migration_is_rejected(pg_pool, monkeypatch):
    original = postgres._migrations()
    monkeypatch.setattr(
        postgres, "_migrations", lambda: [(v, sql + "\n-- edited") for v, sql in original]
    )
    with pytest.raises(RuntimeError, match="edited after being applied"):
        await postgres.migrate(pg_pool)


async def test_concurrent_startups_migrate_once(pg_url):
    async with postgres.open_pool(pg_url) as a, postgres.open_pool(pg_url) as b:
        applied = await asyncio.gather(postgres.migrate(a), postgres.migrate(b))
    assert sorted(applied) == [[], ["0001_audits"]]


# ------------------------------------------------------------------ redis cache + rate limit


async def test_redis_cache_round_trip(redis_client, key_prefix):
    from app.infra.redis import RedisCache

    cache = RedisCache(redis_client, ttl_s=60, prefix=key_prefix)
    assert await cache.get("k") is None
    await cache.set("k", "v")
    assert await cache.get("k") == "v"
    assert 0 < await redis_client.ttl(f"{key_prefix}k") <= 60


async def test_rate_limit_is_shared_across_instances(redis_client, key_prefix):
    from app.infra.redis import RedisRateLimiter

    # Two limiters = two API instances behind a load balancer, same Redis.
    a = RedisRateLimiter(redis_client, 3, prefix=key_prefix)
    b = RedisRateLimiter(redis_client, 3, prefix=key_prefix)
    for limiter in (a, b, a):
        await limiter.check("1.2.3.4")
    with pytest.raises(RateLimited):
        await b.check("1.2.3.4")
    with pytest.raises(RateLimited):  # rejected attempts don't consume the window...
        await a.check("1.2.3.4")
    assert await redis_client.zcard(f"{key_prefix}1.2.3.4") == 3  # ...nor stay recorded
    await a.check("5.6.7.8")  # other clients are unaffected


# ------------------------------------------------------------------ distributed deployment


def _settings(pg_url: str) -> Settings:
    return Settings(
        env="test",
        demo_mode=True,
        demo_token_delay_s=0,
        log_json=False,
        log_level="WARNING",
        rate_limit_per_minute=1000,
        database_url=pg_url,
        redis_url=TEST_REDIS_URL,
        _env_file=None,
    )  # type: ignore[call-arg]


@asynccontextmanager
async def instance(settings: Settings, blobs: MemoryBlobStore) -> AsyncIterator[Any]:
    app = create_app(settings, blobs=blobs)
    async with LifespanManager(app, startup_timeout=30) as manager:
        transport = httpx.ASGITransport(app=manager.app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            client.container = app.state.container  # type: ignore[attr-defined]
            yield client


@pytest.fixture
async def two_instances(pg_url, redis_client) -> AsyncIterator[tuple[Any, Any]]:
    blobs = MemoryBlobStore()  # object storage stand-in, shared like S3 would be
    async with instance(_settings(pg_url), blobs) as a, instance(_settings(pg_url), blobs) as b:
        yield a, b


async def test_audit_moves_between_instances(two_instances):
    a, b = two_instances
    audit_id = (await a.post("/api/audits")).json()["audit_id"]
    await a.container.runner.wait(audit_id)  # A runs until the human-review pause
    assert (await b.get(f"/api/audits/{audit_id}")).json()["status"] == "waiting_for_user"

    # The user's confirmation is retried and lands on both instances at once: exactly one wins.
    body = {"corrections": {}}
    r_a, r_b = await asyncio.gather(
        a.post(f"/api/audits/{audit_id}/resume", json=body),
        b.post(f"/api/audits/{audit_id}/resume", json=body),
    )
    assert sorted([r_a.status_code, r_b.status_code]) == [202, 409]
    winner = a if r_a.status_code == 202 else b
    await winner.container.runner.wait(audit_id)  # resumed from the Postgres checkpoint

    # Either instance serves the full, gapless stream from the shared Redis log.
    for client in (a, b):
        events = parse_sse((await client.get(f"/api/audits/{audit_id}/events")).text)
        assert [i for i, _, _ in events] == list(range(1, len(events) + 1))
        kinds = [k for _, k, _ in events]
        assert kinds[0] == "progress" and "interrupt" in kinds and kinds[-1] == "done"
    snap = (await a.get(f"/api/audits/{audit_id}")).json()
    assert snap["status"] == "done" and snap["summary"]["issues"] >= 2


async def test_live_stream_on_one_instance_sees_work_done_by_another(two_instances):
    a, b = two_instances
    audit_id = (await a.post("/api/audits")).json()["audit_id"]
    await a.container.runner.wait(audit_id)
    watcher = asyncio.create_task(
        b.get(f"/api/audits/{audit_id}/events", headers={"Last-Event-ID": "0"})
    )
    await asyncio.sleep(0.1)
    assert (
        await a.post(f"/api/audits/{audit_id}/resume", json={"corrections": {}})
    ).status_code == 202
    events = parse_sse((await asyncio.wait_for(watcher, 10)).text)
    assert events[-1][1] == "done"


async def test_sweep_removes_records_events_and_checkpoints(two_instances, pg_url):
    a, _ = two_instances
    audit_id = (await a.post("/api/audits")).json()["audit_id"]
    await a.container.runner.wait(audit_id)
    assert await a.container.runner.sweep(ttl_s=-1) == 1
    assert (await a.get(f"/api/audits/{audit_id}")).status_code == 404
    async with a.container.audits.pool.connection() as conn:
        cur = await conn.execute(
            "SELECT count(*) AS n FROM checkpoints WHERE thread_id = %s", (audit_id,)
        )
        assert (await cur.fetchone())["n"] == 0


async def test_readiness_checks_every_service(two_instances):
    a, _ = two_instances
    r = await a.get("/ready")
    assert r.status_code == 200
    assert r.json()["checks"] == {"postgres": "ok", "redis": "ok"}

    async def down() -> None:
        raise ConnectionError

    a.container.health_checks["redis"] = down
    r = await a.get("/ready")
    assert r.status_code == 503 and "redis" in r.json()["detail"]
