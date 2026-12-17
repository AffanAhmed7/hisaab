"""HTTP + SSE contract tests (demo mode), including resumable streams and error cases."""

import json

import cv2
import numpy as np
import pytest

from app.core.config import Settings
from app.main import create_app


def parse_sse(text: str) -> list[tuple[int, str, dict]]:
    out, cur = [], {}
    for line in text.splitlines():
        if not line.strip():
            if "event" in cur:
                out.append((int(cur["id"]), cur["event"], json.loads(cur["data"])))
            cur = {}
        elif not line.startswith(":") and ":" in line:
            k, v = line.split(":", 1)
            cur[k] = v.strip()
    if "event" in cur:
        out.append((int(cur["id"]), cur["event"], json.loads(cur["data"])))
    return out


async def run_to_completion(aclient, app, **form) -> str:
    r = await aclient.post("/api/audits", data=form)
    assert r.status_code == 201, r.text
    audit_id = r.json()["audit_id"]
    runner = app.state.container.runner
    await runner.wait(audit_id)  # runs in the background; we just wait for the pause
    snap = (await aclient.get(f"/api/audits/{audit_id}")).json()
    assert snap["status"] == "waiting_for_user"
    assert (
        await aclient.post(f"/api/audits/{audit_id}/resume", json={"corrections": {}})
    ).status_code == 202
    await runner.wait(audit_id)
    return audit_id


async def test_full_flow_and_replay(aclient, app):
    audit_id = await run_to_completion(aclient, app, language="English")
    events = parse_sse((await aclient.get(f"/api/audits/{audit_id}/events")).text)
    kinds = [k for _, k, _ in events]
    assert kinds[0] == "progress" and "interrupt" in kinds and kinds[-1] == "done"
    assert [i for i, _, _ in events] == list(range(1, len(events) + 1))  # gapless ids
    summary = events[-1][2]["summary"]
    assert summary["issues"] >= 2 and summary["explanation_verified"] is True

    snap = (await aclient.get(f"/api/audits/{audit_id}")).json()
    assert snap["status"] == "done" and snap["explanation"] and snap["summary"]


async def test_last_event_id_resumes_without_duplicates(aclient, app):
    audit_id = await run_to_completion(aclient, app)
    all_events = parse_sse((await aclient.get(f"/api/audits/{audit_id}/events")).text)
    tail = parse_sse(
        (await aclient.get(f"/api/audits/{audit_id}/events", headers={"Last-Event-ID": "5"})).text
    )
    assert tail == all_events[5:]


async def test_resume_when_not_waiting_is_conflict(aclient, app):
    audit_id = await run_to_completion(aclient, app)
    r = await aclient.post(f"/api/audits/{audit_id}/resume", json={"corrections": {}})
    assert r.status_code == 409
    assert r.headers["content-type"].startswith("application/problem+json")


async def test_resume_rejects_uncorrectable_fields(aclient):
    r = await aclient.post("/api/audits/x/resume", json={"corrections": {"disco": "KE"}})
    assert r.status_code == 422


async def test_unknown_audit_is_404(aclient):
    assert (await aclient.get("/api/audits/nope")).status_code == 404
    assert (await aclient.get("/api/audits/nope/events")).status_code == 404


async def test_rejects_non_image_by_content_not_header(aclient):
    r = await aclient.post("/api/audits", files={"bill": ("bill.jpg", b"%PDF-1.7", "image/jpeg")})
    assert r.status_code == 415


async def test_photo_upload_runs_pipeline(aclient, app):
    img = cv2.imencode(".jpg", np.full((800, 600, 3), 230, np.uint8))[1].tobytes()
    r = await aclient.post("/api/audits", files={"bill": ("b.jpg", img, "image/jpeg")})
    assert r.status_code == 201
    audit_id = r.json()["audit_id"]
    await app.state.container.runner.wait(audit_id)
    assert await app.state.container.blobs.get(f"{audit_id}/upload.jpg")


async def test_request_id_header(aclient):
    r = await aclient.get("/health", headers={"X-Request-ID": "abc12345-test"})
    assert r.headers["x-request-id"] == "abc12345-test"


async def test_rules_catalogue(aclient):
    codes = {r["code"] for r in (await aclient.get("/api/rules")).json()}
    assert "BILLING_CYCLE_LONG" in codes


def test_upload_size_limit(blobs):
    from fastapi.testclient import TestClient

    s = Settings(env="test", max_upload_mb=1, log_json=False, _env_file=None)  # type: ignore[call-arg]
    with TestClient(create_app(s, blobs=blobs)) as c:
        r = c.post(
            "/api/audits",
            files={"bill": ("b.jpg", b"\xff\xd8\xff" + b"0" * (1024 * 1024 + 10), "image/jpeg")},
        )
    assert r.status_code == 413


def test_rate_limit(blobs):
    from fastapi.testclient import TestClient

    s = Settings(env="test", rate_limit_per_minute=2, log_json=False, _env_file=None)  # type: ignore[call-arg]
    with TestClient(create_app(s, blobs=blobs)) as c:
        codes = [c.post("/api/audits").status_code for _ in range(3)]
    assert codes == [201, 201, 429]


def test_openapi_exports_event_schemas(client):
    schemas = client.get("/openapi.json").json()["components"]["schemas"]
    assert {"AuditEvent", "FindingEvent", "DoneEvent", "InterruptEvent"} <= set(schemas)


@pytest.mark.parametrize("path", ["/health", "/ready", "/api/rules"])
def test_meta_endpoints(client, path):
    assert client.get(path).status_code == 200
