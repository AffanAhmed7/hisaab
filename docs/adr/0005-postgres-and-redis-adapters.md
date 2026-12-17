# ADR 0005: Postgres for state, Redis for streams, chosen by configuration

- Status: Accepted
- Date: 2026-12-17

## Context
ADR 0004 put the event log, audit records, cache and rate limits behind protocols, implemented in
memory. That limits Hisaab to one API process: an audit paused for human review can only be
resumed by the process holding its state, a restart loses everything in flight, and rate limits
reset per process.

## Decision
- **Postgres** (psycopg 3, one async pool) holds audit records and LangGraph checkpoints
  (`AsyncPostgresSaver` on the same pool), so any instance can resume any audit.
  - Status changes are a single conditional `UPDATE … WHERE status = ANY(expected)`: an atomic
    compare-and-set. The repository protocol exposes exactly that (`transition`), which is how
    "exactly one resume wins" holds across instances.
  - Schema changes are numbered SQL files applied at startup under a Postgres advisory lock, each in
    its own transaction, and checksummed so an edited, already-applied migration fails loudly. No
    ORM: the schema is one table, and the queries are static strings.
  - Pool connections are autocommit, use dict rows and no server-side prepared statements, which the
    saver requires and which keeps PgBouncer (transaction mode) viable.
- **Redis** (redis-py asyncio, Redis ≥ 7) holds the short-lived, high-churn data:
  - **Event log:** one stream per audit, entries added with id `0-*`. Redis fixes the millisecond
    part at 0 and auto-increments the sequence, so stream ids are exactly `0-1, 0-2, …`: the SSE id
    is the stream id. It is atomic and gapless without Lua or a counter key, and `Last-Event-ID: n`
    is simply `XREAD BLOCK … 0-n`. Streams expire with the audit TTL.
  - **Extraction cache:** `SET … EX`.
  - **Rate limiter:** a sliding-window log in a sorted set, one `MULTI/EXEC` per check.
    Rejected attempts are removed, so retries don't extend a client's lockout.
- **Selection by configuration.** Without `HISAAB_DATABASE_URL`/`HISAAB_REDIS_URL` the in-memory
  adapters are used: zero setup for development, demos and unit tests. The composition root opens
  only what is configured (an `AsyncExitStack`), and warns if exactly one of the two is set.
- **Readiness vs liveness.** `/ready` probes every configured service concurrently with a 2 s
  timeout and returns 503 on failure. `/health` doesn't touch them, so a Redis blip takes an
  instance out of rotation instead of restarting it.
- **Contract tests.** The same test suite runs against the in-memory and the real adapter. An
  integration test boots two app instances on one Postgres and Redis and checks that an audit
  started on one can be resumed on the other, and that concurrent resumes produce exactly one
  202 and one 409.

## Consequences
- Horizontal scaling works for the audit lifecycle. Two gaps remain, both behind protocols:
  - Blobs are still local files. Nodes after the human-review step don't read images, so resumes
    work, but each instance sweeps only its own files. Next step: an S3/R2 `BlobStore`.
  - A process crash (not a graceful shutdown) leaves its in-flight audits `running` until the TTL
    sweep. A lease/heartbeat column, or a real task queue, would reclaim them sooner.
- Each SSE subscriber holds one Redis connection while blocked on `XREAD`. That is fine at this
  scale. At thousands of concurrent viewers, a per-process fan-out (one reader per audit) would
  replace it.
- psycopg's async mode needs a selector event loop. That's the default on Linux; Windows
  developers using Postgres run uvicorn with `--loop asyncio:SelectorEventLoop`, and the test
  suite selects it automatically.
