"""Infrastructure + failure paths: blob store safety, cache expiry, runner errors, sweeping."""

import asyncio
from types import SimpleNamespace

import numpy as np
import pytest

from app.agents.graph import Deps, build_graph
from app.agents.runner import AuditRunner
from app.infra.audits import AuditStatus, InMemoryAuditRepository
from app.infra.blobs import LocalFileBlobStore, MemoryBlobStore
from app.infra.cache import TTLCache
from app.infra.event_log import InMemoryEventLog
from app.llm.explainer import LiteLLMExplainer, TemplateExplainer
from app.llm.extractor import ExtractionFailed, FixtureExtractor
from app.llm.usage import UsageMeter
from app.ocr import zonal
from app.ocr.templates import LESCO_2025
from app.rules import RuleContext
from app.schemas.events import ErrorEvent


async def test_local_blob_store_roundtrip_and_prefix_delete(tmp_path):
    store = LocalFileBlobStore(tmp_path)
    await store.put("a1/upload.jpg", b"img")
    await store.put("a1/processed.png", b"png")
    assert await store.get("a1/upload.jpg") == b"img"
    await store.delete_prefix("a1/")
    with pytest.raises(FileNotFoundError):
        await store.get("a1/upload.jpg")


@pytest.mark.parametrize("key", ["../etc/passwd", "/abs", "a/../../x", ""])
async def test_blob_keys_cannot_escape_root(tmp_path, key):
    with pytest.raises(ValueError):
        await LocalFileBlobStore(tmp_path).put(key, b"x")


async def test_ttl_cache_expires_and_evicts():
    c = TTLCache(ttl_s=0)
    await c.set("k", "v")
    assert await c.get("k") is None
    lru = TTLCache(ttl_s=60, max_items=2)
    for k in "abc":
        await lru.set(k, k)
    assert await lru.get("a") is None and await lru.get("c") == "c"


class FailingExtractor(FixtureExtractor):
    async def extract(self, **kwargs):
        raise ExtractionFailed("unreadable")


def make_runner(extractor, registry):
    blobs, events, audits = MemoryBlobStore(), InMemoryEventLog(), InMemoryAuditRepository()
    graph = build_graph(
        Deps(
            extractor=extractor,
            explainer=TemplateExplainer(delay_s=0),
            blobs=blobs,
            rules=RuleContext(tariffs=registry),
        )
    )
    return AuditRunner(graph, events, audits, blobs), audits, events, blobs


async def test_runner_publishes_friendly_error_on_failure(registry):
    runner, audits, events, _ = make_runner(FailingExtractor(), registry)
    rec = await audits.create(language="English", disco_hint=None, image_key=None)
    await runner.start(rec)
    await runner.wait(rec.id)
    assert (await audits.get(rec.id)).status is AuditStatus.FAILED
    last = [e async for _, e in events.subscribe(rec.id)][-1]
    assert isinstance(last, ErrorEvent) and last.code == "extraction_failed"
    assert "unreadable" not in last.message  # internals never leak to users


async def test_sweep_drops_expired_audits(registry):
    runner, audits, _, blobs = make_runner(FixtureExtractor(), registry)
    rec = await audits.create(language="English", disco_hint=None, image_key=None)
    await blobs.put(f"{rec.id}/upload.jpg", b"x")
    await runner.start(rec)
    await runner.wait(rec.id)
    assert await runner.sweep(ttl_s=-1) == 1
    assert await audits.get(rec.id) is None
    with pytest.raises(FileNotFoundError):
        await blobs.get(f"{rec.id}/upload.jpg")


async def test_shutdown_cancels_running_audits(registry):
    class SlowExtractor(FixtureExtractor):
        async def extract(self, **kwargs):
            await asyncio.sleep(10)

    runner, audits, *_ = make_runner(SlowExtractor(), registry)
    rec = await audits.create(language="English", disco_hint=None, image_key=None)
    await runner.start(rec)
    await asyncio.sleep(0.05)
    await runner.shutdown()
    assert (await audits.get(rec.id)).status is AuditStatus.FAILED


async def test_litellm_explainer_streams_and_records_cost(monkeypatch, sample_bill):
    import litellm

    def chunk(text):
        return SimpleNamespace(choices=[SimpleNamespace(delta=SimpleNamespace(content=text))])

    async def fake_stream():
        for t in ("Hello ", "there"):
            yield chunk(t)

    async def acompletion(**kwargs):
        assert kwargs["stream"] is True
        return fake_stream()

    monkeypatch.setattr(litellm, "acompletion", acompletion)
    monkeypatch.setattr(litellm, "stream_chunk_builder", lambda chunks, messages: object())
    usage = UsageMeter()
    out = [t async for t in LiteLLMExplainer("m").stream([], "English", usage)]
    assert "".join(out) == "Hello there"
    assert usage.calls[0]["purpose"] == "explanation"


def test_zonal_ocr_parses_tesseract_output(monkeypatch):
    import pytesseract

    def fake_data(img, config, output_type):
        return {"text": ["", "10693", ""], "conf": ["-1", "91.5", "-1"]}

    monkeypatch.setattr(zonal, "tesseract_available", lambda cmd=None: True)
    monkeypatch.setattr(pytesseract, "image_to_data", fake_data)
    result = zonal.run_zonal_ocr(np.full((1000, 800), 255, np.uint8), LESCO_2025, workers=2)
    assert result.fields["present_reading"].text == "10693"
    assert result.fields["present_reading"].confidence == pytest.approx(91.5)
    assert "consumer_name" not in result.text_for_llm()  # PII zone excluded
    assert "consumer_name" not in result.confidences()


def test_zonal_ocr_unavailable(monkeypatch):
    monkeypatch.setattr(zonal, "tesseract_available", lambda cmd=None: False)
    with pytest.raises(zonal.OcrUnavailable):
        zonal.run_zonal_ocr(np.zeros((10, 10), np.uint8), LESCO_2025)
