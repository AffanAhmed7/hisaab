"""The audit pipeline as a LangGraph state machine.

preprocess → ocr → extract → validate ─┬─► confirm (interrupt) ─► validate
                                       └─► audit → explain → END

Nodes emit typed events (app/schemas/events.py) through LangGraph's custom stream; the
AuditRunner forwards them to the replayable event log that SSE clients read.
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any, Literal

from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.config import get_stream_writer
from langgraph.graph import END, START, StateGraph
from langgraph.graph.state import CompiledStateGraph
from langgraph.types import interrupt
from pydantic import BaseModel

from app.agents.state import AuditState
from app.infra.blobs import BlobStore
from app.llm.explainer import Explainer
from app.llm.extractor import Extractor
from app.llm.guardrails import unsupported_numbers
from app.llm.usage import UsageMeter
from app.ocr.images import decode
from app.ocr.preprocess import encode_png, preprocess
from app.ocr.templates import BillTemplate, get_template
from app.ocr.zonal import OcrUnavailable, run_zonal_ocr
from app.rules import RuleContext, run_all_checks, validate_bill
from app.schemas.audit import Finding
from app.schemas.bill import CORRECTABLE_FIELDS, Bill
from app.schemas.events import FindingEvent, ProgressEvent, StepId, TokenEvent

AuditGraph = CompiledStateGraph[AuditState, None, AuditState, AuditState]


@dataclass
class Deps:
    extractor: Extractor
    explainer: Explainer
    blobs: BlobStore
    rules: RuleContext = field(default_factory=RuleContext)
    min_confidence: float = 70.0
    tesseract_cmd: str | None = None
    ocr_workers: int = 4
    template_for: Callable[[str], BillTemplate | None] = get_template
    token_flush_chars: int = 48
    token_flush_s: float = 0.05


def _emit(event: BaseModel) -> None:
    get_stream_writer()(event)


def _progress(node: StepId, message: str) -> None:
    _emit(ProgressEvent(node=node, message=message))


def build_graph(deps: Deps, checkpointer: BaseCheckpointSaver | None = None) -> AuditGraph:
    async def preprocess_node(state: AuditState) -> dict[str, Any]:
        if not state.get("image_key"):
            _progress("preprocess", "No photo uploaded, using the sample bill")
            return {}
        _progress("preprocess", "Straightening and cleaning the photo…")
        raw = await deps.blobs.get(state["image_key"])  # type: ignore[arg-type]
        res = await asyncio.to_thread(preprocess, raw)
        key = f"{state['audit_id']}/processed.png"
        await deps.blobs.put(key, await asyncio.to_thread(encode_png, res.image))
        _progress(
            "preprocess",
            "Page edges found"
            if res.page_found
            else "Couldn't find page edges, using the full photo",
        )
        return {"processed_key": key, "page_found": res.page_found}

    async def ocr_node(state: AuditState) -> dict[str, Any]:
        empty: dict[str, Any] = {"ocr_text": None, "ocr_confidence": {}, "pii_terms": []}
        if not state.get("processed_key"):
            _progress("ocr", "Skipped: the sample bill is already typed")
            return empty
        template = deps.template_for(state.get("disco_hint") or "LESCO")
        if template is None:
            _progress("ocr", "Unknown bill layout, using the vision model")
            return empty
        _progress("ocr", f"Reading {len(template.zones)} fields with Tesseract…")
        png = await deps.blobs.get(state["processed_key"])  # type: ignore[arg-type]
        try:
            img = decode(png, 0)  # 0 = IMREAD_GRAYSCALE
            result = await asyncio.to_thread(
                run_zonal_ocr,
                img,
                template,
                tesseract_cmd=deps.tesseract_cmd,
                workers=deps.ocr_workers,
            )
        except OcrUnavailable:
            _progress("ocr", "Tesseract not installed, using the vision model")
            return empty
        return {
            "ocr_text": result.text_for_llm(),
            "ocr_confidence": result.confidences(),
            "pii_terms": result.pii_terms(),
        }

    async def extract_node(state: AuditState) -> dict[str, Any]:
        _progress("extract", "Structuring the bill (function calling)…")
        usage = UsageMeter()
        image = None
        if not state.get("ocr_text") and state.get("processed_key"):
            image = await deps.blobs.get(state["processed_key"])  # type: ignore[arg-type]
        bill = await deps.extractor.extract(
            ocr_text=state.get("ocr_text"),
            image=image,
            pii_terms=state.get("pii_terms", []),
            usage=usage,
        )
        conf = dict(bill.field_confidence)  # keep the lower of OCR and model confidence
        for name, c in (state.get("ocr_confidence") or {}).items():
            conf[name] = min(c, conf.get(name, 100.0))
        bill.field_confidence = conf
        _progress(
            "extract", f"{bill.disco} bill · {bill.units_billed} units · {bill.billing_days} days"
        )
        return {"bill": bill.model_dump(mode="json"), "llm_cost_usd": usage.cost_usd}

    async def validate_node(state: AuditState) -> dict[str, Any]:
        issues = validate_bill(Bill.model_validate(state["bill"]), deps.min_confidence)
        if issues and not state.get("human_confirmed"):
            _progress("validate", f"{len(issues)} thing(s) need your check")
        else:
            _progress("validate", "Numbers are consistent")
        return {"issues": issues}

    def route_after_validate(state: AuditState) -> Literal["confirm", "audit"]:
        return "confirm" if state.get("issues") and not state.get("human_confirmed") else "audit"

    async def confirm_node(state: AuditState) -> dict[str, Any]:
        # Code before interrupt() re-runs on resume, so keep it pure.
        bill = dict(state["bill"])
        low = sorted(
            n for n, c in bill.get("field_confidence", {}).items() if c < deps.min_confidence
        )
        answer = interrupt(
            {"issues": state.get("issues", []), "fields": {n: bill.get(n) for n in low}}
        )
        corrections = {
            k: v
            for k, v in ((answer or {}).get("corrections") or {}).items()
            if k in CORRECTABLE_FIELDS
        }
        bill.update(corrections)
        bill["field_confidence"] = {
            **bill.get("field_confidence", {}),
            **{n: 100.0 for n in {*low, *corrections}},
        }
        Bill.model_validate(bill)  # reject corrections that break the schema
        return {"bill": bill, "human_confirmed": True}

    async def audit_node(state: AuditState) -> dict[str, Any]:
        _progress("audit", "Checking against tariff and NEPRA rules…")
        findings = run_all_checks(Bill.model_validate(state["bill"]), deps.rules)
        for f in findings:
            _emit(FindingEvent(finding=f))
        return {"findings": [f.model_dump(mode="json") for f in findings]}

    async def explain_node(state: AuditState) -> dict[str, Any]:
        _progress("explain", "Writing your explanation…")
        findings = [Finding.model_validate(f) for f in state.get("findings", [])]
        usage = UsageMeter()
        parts: list[str] = []
        buf: list[str] = []
        buffered, last_flush = 0, time.monotonic()
        # Coalesce tokens: ~20 SSE events/s instead of one per token (less network + re-render).
        async for chunk in deps.explainer.stream(findings, state.get("language", "English"), usage):
            parts.append(chunk)
            buf.append(chunk)
            buffered += len(chunk)
            now = time.monotonic()
            if buffered >= deps.token_flush_chars or now - last_flush >= deps.token_flush_s:
                _emit(TokenEvent(text="".join(buf)))
                buf.clear()
                buffered, last_flush = 0, now
        if buf:
            _emit(TokenEvent(text="".join(buf)))
        text = "".join(parts)
        return {
            "explanation": text,
            "unsupported_numbers": unsupported_numbers(text, findings),
            "llm_cost_usd": usage.cost_usd,
        }

    g = StateGraph(AuditState)
    g.add_node("preprocess", preprocess_node)
    g.add_node("ocr", ocr_node)
    g.add_node("extract", extract_node)
    g.add_node("validate", validate_node)
    g.add_node("confirm", confirm_node)
    g.add_node("audit", audit_node)
    g.add_node("explain", explain_node)

    g.add_edge(START, "preprocess")
    g.add_edge("preprocess", "ocr")
    g.add_edge("ocr", "extract")
    g.add_edge("extract", "validate")
    g.add_conditional_edges("validate", route_after_validate)
    g.add_edge("confirm", "validate")
    g.add_edge("audit", "explain")
    g.add_edge("explain", END)

    return g.compile(checkpointer=checkpointer or InMemorySaver())
