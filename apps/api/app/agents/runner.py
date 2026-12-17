"""Runs audits as background tasks, decoupled from HTTP connections (ADR 0004).

- start/resume spawn a task that streams the graph and publishes typed events to the EventLog.
- Status is the single source of truth for what may happen next (resume only when WAITING).
  Every change is an atomic compare-and-set in the repository, so two requests can't double-run
  an audit, even on different API instances.
- Expired audits are swept: events, blobs and repository records are dropped.
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any, cast

from langchain_core.runnables import RunnableConfig
from langgraph.types import Command

from app.agents.graph import AuditGraph
from app.core.errors import Conflict, NotFound
from app.core.logging import audit_id_var
from app.infra.audits import AuditRecord, AuditRepository, AuditStatus
from app.infra.blobs import BlobStore
from app.infra.event_log import EventLog
from app.llm.extractor import ExtractionFailed
from app.schemas.events import AuditSummary, DoneEvent, ErrorEvent, InterruptEvent

log = logging.getLogger(__name__)


def build_summary(values: dict[str, Any]) -> AuditSummary:
    findings = values.get("findings", [])
    over = sum(f.get("estimated_overcharge_pkr") or 0 for f in findings)
    unsupported = values.get("unsupported_numbers", [])
    return AuditSummary(
        findings=len(findings),
        issues=sum(1 for f in findings if f.get("severity") != "info"),
        estimated_overcharge_pkr=round(over, 2) or None,
        explanation_verified=not unsupported,
        unsupported_numbers=unsupported,
        llm_cost_usd=round(values.get("llm_cost_usd", 0.0), 6) or None,
    )


class AuditRunner:
    def __init__(
        self, graph: AuditGraph, events: EventLog, audits: AuditRepository, blobs: BlobStore
    ) -> None:
        self.graph = graph
        self.events = events
        self.audits = audits
        self.blobs = blobs
        self._tasks: dict[str, asyncio.Task[None]] = {}

    @staticmethod
    def config(audit_id: str) -> RunnableConfig:
        return {"configurable": {"thread_id": audit_id}}

    # ------------------------------------------------------------------ commands
    async def start(self, rec: AuditRecord) -> None:
        if not await self.audits.transition(
            rec.id, AuditStatus.RUNNING, expect={AuditStatus.QUEUED}
        ):
            raise Conflict("audit has already started")
        graph_input = {
            "audit_id": rec.id,
            "language": rec.language,
            "disco_hint": rec.disco_hint,
            "image_key": rec.image_key,
        }
        self._spawn(rec.id, graph_input)

    async def resume(self, audit_id: str, corrections: dict[str, Any]) -> None:
        if not await self.audits.transition(
            audit_id, AuditStatus.RUNNING, expect={AuditStatus.WAITING}
        ):
            rec = await self.audits.get(audit_id)
            if rec is None:
                raise NotFound("audit not found")
            raise Conflict(f"audit is {rec.status}, nothing to resume")
        self._spawn(audit_id, Command(resume={"corrections": corrections}))

    def _spawn(self, audit_id: str, graph_input: Any) -> None:
        task = asyncio.create_task(self._run(audit_id, graph_input), name=f"audit:{audit_id}")
        self._tasks[audit_id] = task

        def _forget(t: asyncio.Task[None]) -> None:
            if self._tasks.get(audit_id) is t:
                del self._tasks[audit_id]

        task.add_done_callback(_forget)

    # ------------------------------------------------------------------ execution
    async def _run(self, audit_id: str, graph_input: Any) -> None:
        audit_id_var.set(audit_id)
        cfg = self.config(audit_id)
        interrupted = False
        try:
            stream = self.graph.astream(graph_input, cfg, stream_mode=["custom", "updates"])
            async for part in stream:
                mode, chunk = cast("tuple[str, Any]", part)  # multi-mode → (mode, data)
                if mode == "custom":
                    await self.events.publish(audit_id, chunk)
                elif "__interrupt__" in chunk:
                    interrupted = True
                    for intr in chunk["__interrupt__"]:
                        await self.events.publish(audit_id, InterruptEvent(**intr.value))
            if interrupted:
                await self.audits.transition(
                    audit_id, AuditStatus.WAITING, expect={AuditStatus.RUNNING}
                )
                return
            state = await self.graph.aget_state(cfg)
            await self.audits.transition(audit_id, AuditStatus.DONE, expect={AuditStatus.RUNNING})
            await self.events.publish(audit_id, DoneEvent(summary=build_summary(state.values)))
            log.info("audit finished", extra={"llm_cost_usd": state.values.get("llm_cost_usd")})
        except asyncio.CancelledError:
            raise  # shutdown() records the failure and tells subscribers
        except ExtractionFailed as e:
            await self._fail(
                audit_id,
                "extraction_failed",
                "We couldn't read this bill. Try a sharper, well-lit photo.",
                e,
            )
        except Exception as e:
            await self._fail(
                audit_id, "pipeline_failed", "Something went wrong while checking this bill.", e
            )

    async def _fail(self, audit_id: str, code: str, message: str, exc: Exception) -> None:
        log.error("audit failed", exc_info=exc, extra={"code": code})
        await self.audits.transition(audit_id, AuditStatus.FAILED)
        await self.events.publish(audit_id, ErrorEvent(code=code, message=message))

    # ------------------------------------------------------------------ lifecycle
    async def wait(self, audit_id: str) -> None:
        """Test helper: wait for the current task of an audit, if any."""
        if (t := self._tasks.get(audit_id)) is not None:
            await asyncio.shield(t)

    async def sweep(self, ttl_s: float) -> int:
        expired = [i for i in await self.audits.expired(ttl_s) if i not in self._tasks]
        for audit_id in expired:
            await self.events.forget(audit_id)
            await self.blobs.delete_prefix(f"{audit_id}/")
            if hasattr(self.graph.checkpointer, "adelete_thread"):
                await self.graph.checkpointer.adelete_thread(audit_id)  # type: ignore[union-attr]
            await self.audits.delete(audit_id)
        return len(expired)

    async def shutdown(self) -> None:
        """Cancel in-flight audits and say so: subscribers (possibly on other instances, with a
        shared event log) get a terminal error instead of waiting forever."""
        tasks = dict(self._tasks)
        for t in tasks.values():
            t.cancel()
        await asyncio.gather(*tasks.values(), return_exceptions=True)
        for audit_id in tasks:
            try:
                await self.audits.transition(audit_id, AuditStatus.FAILED)
                await self.events.publish(
                    audit_id,
                    ErrorEvent(
                        code="interrupted",
                        message="The server restarted while checking this bill. Please start again.",
                    ),
                )
            except Exception:  # stores may already be closing; never block shutdown
                log.warning("could not record interrupted audit", extra={"audit_id": audit_id})
