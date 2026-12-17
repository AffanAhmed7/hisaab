import asyncio

from app.infra.event_log import InMemoryEventLog
from app.schemas.events import AuditSummary, DoneEvent, ProgressEvent


def p(msg: str) -> ProgressEvent:
    return ProgressEvent(node="ocr", message=msg)


async def collect(log: InMemoryEventLog, after: int = 0) -> list[tuple[int, str]]:
    return [(i, getattr(e, "message", e.type)) async for i, e in log.subscribe("a", after)]


async def test_replay_then_terminate_on_done():
    log = InMemoryEventLog()
    for m in ("one", "two"):
        await log.publish("a", p(m))
    await log.publish(
        "a", DoneEvent(summary=AuditSummary(findings=0, issues=0, estimated_overcharge_pkr=None))
    )
    assert await collect(log) == [(1, "one"), (2, "two"), (3, "done")]


async def test_resume_after_last_event_id():
    log = InMemoryEventLog()
    for m in ("one", "two", "three"):
        await log.publish("a", p(m))
    await log.publish(
        "a", DoneEvent(summary=AuditSummary(findings=0, issues=0, estimated_overcharge_pkr=None))
    )
    assert await collect(log, after=2) == [(3, "three"), (4, "done")]


async def test_live_subscriber_receives_future_events():
    log = InMemoryEventLog()
    task = asyncio.create_task(collect(log))
    await asyncio.sleep(0)
    await log.publish("a", p("late"))
    await log.publish(
        "a", DoneEvent(summary=AuditSummary(findings=0, issues=0, estimated_overcharge_pkr=None))
    )
    assert await asyncio.wait_for(task, 1) == [(1, "late"), (2, "done")]


async def test_many_subscribers_see_the_same_stream():
    log = InMemoryEventLog()
    tasks = [asyncio.create_task(collect(log)) for _ in range(5)]
    await asyncio.sleep(0)
    await log.publish("a", p("x"))
    await log.publish(
        "a", DoneEvent(summary=AuditSummary(findings=0, issues=0, estimated_overcharge_pkr=None))
    )
    results = await asyncio.wait_for(asyncio.gather(*tasks), 1)
    assert all(r == results[0] for r in results)
