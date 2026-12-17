"""Composition root: builds every long-lived dependency once, at startup, from Settings.

Routes receive the container via `request.app.state`, so tests can build an app with any
settings (or fakes) without touching globals or monkeypatching.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
from collections.abc import AsyncIterator, Awaitable, Callable
from dataclasses import dataclass, field

from app.agents.checkpointer import open_checkpointer
from app.agents.graph import AuditGraph, Deps, build_graph
from app.agents.runner import AuditRunner
from app.api.ratelimit import InMemoryRateLimiter, RateLimiter
from app.core.config import Settings
from app.infra.audits import AuditRepository, InMemoryAuditRepository
from app.infra.blobs import BlobStore, LocalFileBlobStore, S3BlobStore
from app.infra.cache import Cache, TTLCache
from app.infra.event_log import EventLog, InMemoryEventLog
from app.llm.explainer import Explainer, LiteLLMExplainer, TemplateExplainer
from app.llm.extractor import CachedExtractor, Extractor, FixtureExtractor, LiteLLMExtractor
from app.rules import RuleContext
from app.tariffs import TariffRegistry

log = logging.getLogger(__name__)
SWEEP_INTERVAL_S = 300

HealthCheck = Callable[[], Awaitable[None]]


def _require(extra: str, setting: str) -> None:
    """Turn a missing optional dependency into an instruction, at startup."""
    module = {"postgres": "psycopg", "redis": "redis.asyncio", "s3": "obstore"}[extra]
    try:
        __import__(module)
    except ImportError as e:
        raise RuntimeError(
            f"{setting} is set but the '{extra}' extra isn't installed: uv sync --extra {extra}"
        ) from e


@dataclass
class Container:
    settings: Settings
    tariffs: TariffRegistry
    blobs: BlobStore
    events: EventLog
    audits: AuditRepository
    graph: AuditGraph
    runner: AuditRunner
    limiter: RateLimiter
    # name → probe; /ready runs them all. Empty when everything is in-process.
    health_checks: dict[str, HealthCheck] = field(default_factory=dict)


def _llm(settings: Settings, cache: Cache) -> tuple[Extractor, Explainer]:
    if settings.demo_mode:
        return FixtureExtractor(), TemplateExplainer(delay_s=settings.demo_token_delay_s)
    fallbacks, timeout, retries = (
        settings.fallback_model_list,
        settings.llm_timeout_s,
        settings.llm_max_retries,
    )
    extractor = LiteLLMExtractor(
        settings.extraction_model,
        fallbacks=fallbacks,
        timeout_s=timeout,
        max_retries=retries,
        repair_attempts=settings.extraction_repair_attempts,
    )
    explainer = LiteLLMExplainer(
        settings.explanation_model, fallbacks=fallbacks, timeout_s=timeout, max_retries=retries
    )
    return CachedExtractor(extractor, cache), explainer


def _configure_tracing() -> None:
    """Send LiteLLM traces to Langfuse when its keys are present (optional dependency)."""
    import os

    if os.getenv("LANGFUSE_PUBLIC_KEY") and os.getenv("LANGFUSE_SECRET_KEY"):
        import litellm

        litellm.success_callback = ["langfuse"]
        litellm.failure_callback = ["langfuse"]
        log.info("langfuse tracing enabled")


@contextlib.asynccontextmanager
async def build_container(
    settings: Settings, *, blobs: BlobStore | None = None
) -> AsyncIterator[Container]:
    tariffs = TariffRegistry.from_dir()  # fail fast on bad tariff data
    checks: dict[str, HealthCheck] = {}
    if blobs is None:
        if settings.blob_url:
            _require("s3", "HISAAB_BLOB_URL")
            s3 = S3BlobStore.from_url(
                settings.blob_url, endpoint=settings.s3_endpoint_url, region=settings.s3_region
            )
            blobs, checks["blobs"] = s3, s3.ping
        else:
            blobs = LocalFileBlobStore(settings.blob_dir)

    async with contextlib.AsyncExitStack() as stack:
        # ---- Postgres: audit records (+ checkpoints, below)
        pool = None
        audits: AuditRepository
        if settings.database_url:
            _require("postgres", "HISAAB_DATABASE_URL")
            from app.infra.postgres import PostgresAuditRepository, migrate, open_pool

            pool = await stack.enter_async_context(
                open_pool(settings.database_url, max_size=settings.db_pool_max)
            )
            await migrate(pool)
            pg = PostgresAuditRepository(pool)
            audits, checks["postgres"] = pg, pg.ping
        else:
            audits = InMemoryAuditRepository()

        # ---- Redis: event log, extraction cache, rate limits
        events: EventLog
        cache: Cache
        limiter: RateLimiter
        if settings.redis_url:
            _require("redis", "HISAAB_REDIS_URL")
            from app.infra.redis import (
                RedisCache,
                RedisEventLog,
                RedisRateLimiter,
                open_redis,
                ping,
            )

            r = await stack.enter_async_context(open_redis(settings.redis_url))
            events = RedisEventLog(r, ttl_s=settings.audit_ttl_s)
            cache = RedisCache(r, ttl_s=settings.extraction_cache_ttl_s)
            limiter = RedisRateLimiter(r, settings.rate_limit_per_minute)
            checks["redis"] = lambda: ping(r)
        else:
            events = InMemoryEventLog()
            cache = TTLCache(settings.extraction_cache_ttl_s)
            limiter = InMemoryRateLimiter(settings.rate_limit_per_minute)

        shared = [bool(settings.database_url), bool(settings.redis_url), bool(settings.blob_url)]
        if any(shared) and not all(shared):
            log.warning(
                "database_url, redis_url and blob_url are not all set: audits can't move "
                "between instances; run a single instance or configure all three"
            )

        extractor, explainer = _llm(settings, cache)
        if not settings.demo_mode:
            _configure_tracing()
        rules = RuleContext(
            tariffs=tariffs,
            protected_threshold_units=settings.protected_threshold_units,
            protected_lookback_months=settings.protected_lookback_months,
            max_billing_days=settings.max_billing_days,
            estimated_reading_run=settings.estimated_reading_run,
        )
        saver = await stack.enter_async_context(
            open_checkpointer(settings.resolved_checkpointer_url, pool=pool)
        )
        graph = build_graph(
            Deps(
                extractor=extractor,
                explainer=explainer,
                blobs=blobs,
                rules=rules,
                min_confidence=settings.ocr_min_confidence,
                tesseract_cmd=settings.tesseract_cmd,
                ocr_workers=settings.ocr_workers,
            ),
            checkpointer=saver,
        )
        runner = AuditRunner(graph, events, audits, blobs)
        container = Container(
            settings, tariffs, blobs, events, audits, graph, runner, limiter, checks
        )
        log.info(
            "container ready",
            extra={
                "audits": type(audits).__name__,
                "events": type(events).__name__,
                "checkpointer": settings.resolved_checkpointer_url,
                "blobs": type(blobs).__name__,
            },
        )

        async def sweeper() -> None:
            while True:
                await asyncio.sleep(SWEEP_INTERVAL_S)
                try:
                    if n := await runner.sweep(settings.audit_ttl_s):
                        log.info("swept expired audits", extra={"count": n})
                except Exception:  # a transient DB/Redis error must not kill the sweeper
                    log.exception("sweep failed")

        sweep_task = asyncio.create_task(sweeper(), name="audit-sweeper")
        try:
            yield container
        finally:
            sweep_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await sweep_task
            await runner.shutdown()  # before the stack closes Redis/Postgres
