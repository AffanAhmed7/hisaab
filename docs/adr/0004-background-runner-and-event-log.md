# ADR 0004: Audits run in the background; SSE replays an event log

- Status: Accepted
- Date: 2026-12-17

## Context
Originally the SSE endpoint ran the LangGraph graph inside the HTTP response generator. That made
the agent's lifetime equal to one TCP connection:

- A dropped mobile connection (common on Pakistani 3G/4G) cancelled the audit mid-run.
- React strict mode and browser reconnects opened a second stream and started a second run.
- The human-review pause closed the stream, so the client had to reconnect and the server had to
  guess whether to start or resume.
- Nothing could be replayed: a client that missed events lost them.

## Decision
- `POST /api/audits` stores the upload and calls `AuditRunner.start()`, which runs the graph in an
  `asyncio` task owned by the runner, not by any request. `POST /resume` does the same with
  `Command(resume=…)`. State transitions (`queued → running ⇄ waiting_for_user → done | failed`)
  are checked, so a duplicate resume gets `409`, not a second run.
- Every event the graph emits is appended to a per-audit **event log** with a gapless sequence
  number. SSE handlers only read: they replay from `Last-Event-ID` (or `?after=`) and then tail
  live events until a terminal `done`/`error`.
- Stores sit behind small protocols (`EventLog`, `AuditRepository`, `BlobStore`), implemented in
  memory today and swappable for Redis Streams / Postgres / object storage without touching
  routes or the runner. A sweeper enforces the retention TTL; shutdown cancels running tasks and
  marks them failed.

## Consequences
- Reconnecting is free and lossless; any number of tabs can watch one audit.
- The client is a pure reducer over an append-only stream, which made it easy to unit-test and
  idempotent under replays.
- In-memory stores mean a single API process. The Postgres and Redis adapters
  ([ADR 0005](0005-postgres-and-redis-adapters.md)) remove that limit; a real task queue is still
  needed if in-flight audits must survive a process crash.
