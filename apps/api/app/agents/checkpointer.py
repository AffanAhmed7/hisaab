"""Checkpointer selection by URL.

- `memory`: dev/tests, single process.
- `sqlite:///file.db`: durable single node (`--extra sqlite`).
- `postgres`: LangGraph's `AsyncPostgresSaver` on the app's shared pool (`--extra postgres`), so
  any instance can resume any audit after the human-review pause.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import TYPE_CHECKING

from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.checkpoint.memory import InMemorySaver

if TYPE_CHECKING:
    from app.infra.postgres import Pool

_SETUP_LOCK = 7_372_012  # serialises saver.setup() across instances starting together


@asynccontextmanager
async def open_checkpointer(
    url: str, *, pool: Pool | None = None
) -> AsyncIterator[BaseCheckpointSaver[str]]:
    if url == "memory":
        yield InMemorySaver()
    elif url.startswith("sqlite:///"):
        from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver

        async with AsyncSqliteSaver.from_conn_string(url.removeprefix("sqlite:///")) as saver:
            yield saver
    elif url == "postgres":
        if pool is None:
            raise ValueError("checkpointer 'postgres' needs HISAAB_DATABASE_URL")
        from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver

        pg_saver = AsyncPostgresSaver(pool)
        async with pool.connection() as conn:
            await conn.execute("SELECT pg_advisory_lock(%s)", (_SETUP_LOCK,))
            try:
                await pg_saver.setup()  # idempotent; runs the saver's own migrations
            finally:
                await conn.execute("SELECT pg_advisory_unlock(%s)", (_SETUP_LOCK,))
        yield pg_saver
    else:
        raise ValueError(f"unsupported checkpointer url: {url!r}")
