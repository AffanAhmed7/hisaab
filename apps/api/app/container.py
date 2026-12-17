"""Composition root: builds every long-lived dependency once, at startup, from Settings.

Routes receive the container via `request.app.state`, so tests can build an app with any
settings (or fakes) without touching globals or monkeypatching.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
from collections.abc import AsyncIterator
from dataclasses import dataclass

from app.agents.checkpointer import open_checkpointer
from app.agents.graph import AuditGraph, Deps, build_graph
from app.agents.runner import AuditRunner
from app.api.ratelimit import RateLimiter
from app.core.config import Settings
from app.infra.audits import InMemoryAuditRepository
from app.infra.blobs import BlobStore, LocalFileBlobStore
from app.infra.cache import TTLCache
from app.infra.event_log import InMemoryEventLog
from app.llm.explainer import Explainer, LiteLLMExplainer, TemplateExplainer
from app.llm.extractor import CachedExtractor, Extractor, FixtureExtractor, LiteLLMExtractor
from app.rules import RuleContext
from app.tariffs import TariffRegistry

log = logging.getLogger(__name__)
SWEEP_INTERVAL_S = 300


@dataclass
class Container:
    settings: Settings
    tariffs: TariffRegistry
    blobs: BlobStore
    events: InMemoryEventLog
    audits: InMemoryAuditRepository
    graph: AuditGraph
    runner: AuditRunner
    limiter: RateLimiter


def _llm(settings: Settings, cache: TTLCache) -> tuple[Extractor, Explainer]:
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
    blobs = blobs or LocalFileBlobStore(settings.blob_dir)
    events, audits = InMemoryEventLog(), InMemoryAuditRepository()
    extractor, explainer = _llm(settings, TTLCache(settings.extraction_cache_ttl_s))
    if not settings.demo_mode:
        _configure_tracing()
    rules = RuleContext(
        tariffs=tariffs,
        protected_threshold_units=settings.protected_threshold_units,
        protected_lookback_months=settings.protected_lookback_months,
        max_billing_days=settings.max_billing_days,
        estimated_reading_run=settings.estimated_reading_run,
    )
    async with open_checkpointer(settings.checkpointer_url) as saver:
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
            settings,
            tariffs,
            blobs,
            events,
            audits,
            graph,
            runner,
            RateLimiter(settings.rate_limit_per_minute),
        )

        async def sweeper() -> None:
            while True:
                await asyncio.sleep(SWEEP_INTERVAL_S)
                if n := await runner.sweep(settings.audit_ttl_s):
                    log.info("swept expired audits", extra={"count": n})

        sweep_task = asyncio.create_task(sweeper(), name="audit-sweeper")
        try:
            yield container
        finally:
            sweep_task.cancel()
            await runner.shutdown()
            with contextlib.suppress(asyncio.CancelledError):
                await sweep_task
