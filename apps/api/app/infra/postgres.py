"""Postgres adapters: a shared async connection pool, a tiny migration runner and the audit
repository. LangGraph's `AsyncPostgresSaver` uses the same pool for checkpoints.

Requires the `postgres` extra (`uv sync --extra postgres`).
"""

from __future__ import annotations

import hashlib
import logging
from collections.abc import AsyncIterator, Collection
from contextlib import asynccontextmanager
from importlib import resources
from typing import Any

from psycopg import AsyncClientCursor, AsyncConnection
from psycopg.rows import dict_row
from psycopg_pool import AsyncConnectionPool

from app.infra.audits import AuditRecord, AuditStatus, new_audit_id

log = logging.getLogger(__name__)

# Arbitrary constant: every instance takes the same advisory lock, so only one migrates at a time.
_MIGRATION_LOCK = 7_372_011

Pool = AsyncConnectionPool[AsyncConnection[dict[str, Any]]]


@asynccontextmanager
async def open_pool(url: str, *, min_size: int = 1, max_size: int = 10) -> AsyncIterator[Pool]:
    """Connections are autocommit with dict rows and no server-side prepared statements, which
    is what `AsyncPostgresSaver` requires and keeps the pool usable behind PgBouncer."""
    pool: Pool = AsyncConnectionPool(
        url,
        min_size=min_size,
        max_size=max_size,
        kwargs={"autocommit": True, "prepare_threshold": 0, "row_factory": dict_row},
        open=False,
        name="hisaab",
    )
    await pool.open(wait=True, timeout=10)
    try:
        yield pool
    finally:
        await pool.close()


# --------------------------------------------------------------------------- migrations
def _migrations() -> list[tuple[str, str]]:
    files = resources.files("app.infra") / "migrations"
    return sorted(
        (f.name.removesuffix(".sql"), f.read_text(encoding="utf-8"))
        for f in files.iterdir()
        if f.name.endswith(".sql")
    )


async def migrate(pool: Pool) -> list[str]:
    """Apply pending `migrations/*.sql` in order, each in its own transaction, under an advisory
    lock (safe when several instances start at once). Applied files are checksummed: editing one
    after it shipped is an error, not a silent drift. Returns the versions applied now."""
    applied_now: list[str] = []
    async with pool.connection() as conn:
        await conn.execute("SELECT pg_advisory_lock(%s)", (_MIGRATION_LOCK,))
        try:
            await conn.execute(
                """CREATE TABLE IF NOT EXISTS schema_migrations (
                       version    text PRIMARY KEY,
                       checksum   text NOT NULL,
                       applied_at timestamptz NOT NULL DEFAULT now())"""
            )
            cur = await conn.execute("SELECT version, checksum FROM schema_migrations")
            done = {r["version"]: r["checksum"] for r in await cur.fetchall()}
            for version, sql in _migrations():
                checksum = hashlib.sha256(sql.encode()).hexdigest()
                if version in done:
                    if done[version] != checksum:
                        raise RuntimeError(f"migration {version} was edited after being applied")
                    continue
                async with conn.transaction():
                    # Simple query protocol: a migration file may hold several statements.
                    async with AsyncClientCursor(conn) as cur:
                        await cur.execute(sql)  # packaged SQL, never user input
                    await conn.execute(
                        "INSERT INTO schema_migrations (version, checksum) VALUES (%s, %s)",
                        (version, checksum),
                    )
                applied_now.append(version)
                log.info("applied migration", extra={"version": version})
        finally:
            await conn.execute("SELECT pg_advisory_unlock(%s)", (_MIGRATION_LOCK,))
    return applied_now


# --------------------------------------------------------------------------- repository
# Timestamps come back as epoch floats, matching AuditRecord. Queries are static strings: no
# SQL is ever built by formatting.
_INSERT = """
    INSERT INTO audits (id, language, disco_hint, image_key) VALUES (%s, %s, %s, %s)
    RETURNING id, status, language, disco_hint, image_key,
              extract(epoch FROM created_at)::float8 AS created,
              extract(epoch FROM updated_at)::float8 AS updated"""
_SELECT = """
    SELECT id, status, language, disco_hint, image_key,
           extract(epoch FROM created_at)::float8 AS created,
           extract(epoch FROM updated_at)::float8 AS updated
    FROM audits WHERE id = %s"""


def _record(row: dict[str, Any]) -> AuditRecord:
    return AuditRecord(
        id=row["id"],
        status=AuditStatus(row["status"]),
        language=row["language"],
        disco_hint=row["disco_hint"],
        image_key=row["image_key"],
        created=row["created"],
        updated=row["updated"],
    )


class PostgresAuditRepository:
    def __init__(self, pool: Pool) -> None:
        self.pool = pool

    async def create(
        self,
        *,
        language: str,
        disco_hint: str | None,
        image_key: str | None,
        audit_id: str | None = None,
    ) -> AuditRecord:
        async with self.pool.connection() as conn:
            cur = await conn.execute(
                _INSERT, (audit_id or new_audit_id(), language, disco_hint, image_key)
            )
            row = await cur.fetchone()
        if row is None:  # pragma: no cover - INSERT … RETURNING always yields a row
            raise RuntimeError("insert returned no row")
        return _record(row)

    async def get(self, audit_id: str) -> AuditRecord | None:
        async with self.pool.connection() as conn:
            cur = await conn.execute(_SELECT, (audit_id,))
            row = await cur.fetchone()
        return _record(row) if row else None

    async def transition(
        self, audit_id: str, to: AuditStatus, *, expect: Collection[AuditStatus] | None = None
    ) -> bool:
        # A single conditional UPDATE is atomic: concurrent callers serialise on the row lock and
        # the loser sees zero rows, so exactly one resume wins across all instances.
        async with self.pool.connection() as conn:
            if expect is None:
                cur = await conn.execute(
                    "UPDATE audits SET status = %s, updated_at = now() WHERE id = %s",
                    (to.value, audit_id),
                )
            else:
                cur = await conn.execute(
                    """UPDATE audits SET status = %s, updated_at = now()
                       WHERE id = %s AND status = ANY(%s)""",
                    (to.value, audit_id, [s.value for s in expect]),
                )
            return cur.rowcount == 1

    async def expired(self, ttl_s: float, *, limit: int = 500) -> list[str]:
        async with self.pool.connection() as conn:
            cur = await conn.execute(
                """SELECT id FROM audits
                   WHERE updated_at < now() - make_interval(secs => %s)
                   ORDER BY updated_at LIMIT %s""",
                (ttl_s, limit),
            )
            return [r["id"] for r in await cur.fetchall()]

    async def delete(self, audit_id: str) -> None:
        async with self.pool.connection() as conn:
            await conn.execute("DELETE FROM audits WHERE id = %s", (audit_id,))

    async def ping(self) -> None:
        async with self.pool.connection(timeout=2) as conn:
            await conn.execute("SELECT 1")
