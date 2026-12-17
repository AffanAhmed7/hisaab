"""Graph runs with fixture extractor + template explainer: no LLM, no network."""

import cv2
import numpy as np
from langgraph.types import Command

from app.schemas.events import FindingEvent, InterruptEvent, ProgressEvent, TokenEvent


async def run(graph, inp, thread: str):
    events, interrupt = [], None
    cfg = {"configurable": {"thread_id": thread}}
    async for mode, chunk in graph.astream(inp, cfg, stream_mode=["custom", "updates"]):
        if mode == "custom":
            events.append(chunk)
        elif "__interrupt__" in chunk:
            interrupt = InterruptEvent(**chunk["__interrupt__"][0].value)
    return events, interrupt


async def test_low_confidence_pauses_then_resumes_to_findings(graph):
    events, interrupt = await run(graph, {"audit_id": "t1"}, "t1")
    assert interrupt is not None and "units_billed" in interrupt.fields
    assert all(isinstance(e, ProgressEvent) for e in events)

    events, interrupt = await run(graph, Command(resume={"corrections": {}}), "t1")
    assert interrupt is None
    found = {e.finding.code for e in events if isinstance(e, FindingEvent)}
    assert {"BILLING_CYCLE_LONG", "SLAB_PUSH"} <= found
    text = "".join(e.text for e in events if isinstance(e, TokenEvent))
    assert "possible issue" in text

    state = await graph.aget_state({"configurable": {"thread_id": "t1"}})
    assert not state.next and state.values["human_confirmed"]
    assert state.values["unsupported_numbers"] == []  # template explainer only quotes findings


async def test_tokens_are_coalesced(graph):
    await run(graph, {"audit_id": "t3"}, "t3")
    events, _ = await run(graph, Command(resume={"corrections": {}}), "t3")
    tokens = [e for e in events if isinstance(e, TokenEvent)]
    words = len("".join(t.text for t in tokens).split())
    assert len(tokens) < words / 3  # far fewer SSE events than words


async def test_correction_is_applied_and_rechecked(graph):
    await run(graph, {"audit_id": "t2"}, "t2")
    events, _ = await run(graph, Command(resume={"corrections": {"units_billed": 250}}), "t2")
    found = {e.finding.code for e in events if isinstance(e, FindingEvent)}
    assert "READING_ARITHMETIC" in found


async def test_uncorrectable_fields_are_ignored(graph):
    await run(graph, {"audit_id": "t4"}, "t4")
    await run(graph, Command(resume={"corrections": {"disco": "KE"}}), "t4")
    state = await graph.aget_state({"configurable": {"thread_id": "t4"}})
    assert state.values["bill"]["disco"] == "LESCO"


async def test_photo_path_stores_blobs_not_bytes_in_state(graph, blobs):
    img = np.full((800, 600, 3), 230, np.uint8)
    await blobs.put("t5/upload.jpg", cv2.imencode(".jpg", img)[1].tobytes())
    await run(graph, {"audit_id": "t5", "image_key": "t5/upload.jpg"}, "t5")
    state = await graph.aget_state({"configurable": {"thread_id": "t5"}})
    assert state.values["processed_key"] == "t5/processed.png"
    assert await blobs.get("t5/processed.png")
    assert not any(isinstance(v, bytes) for v in state.values.values())
