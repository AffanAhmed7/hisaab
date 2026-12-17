from __future__ import annotations

from collections.abc import AsyncIterator, Iterator
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.agents.graph import Deps, build_graph
from app.core.config import Settings
from app.infra.blobs import MemoryBlobStore
from app.llm.explainer import TemplateExplainer
from app.llm.extractor import FixtureExtractor
from app.main import create_app
from app.rules import RuleContext
from app.schemas.bill import Bill
from app.tariffs import TariffRegistry

FIXTURES = Path(__file__).parent / "fixtures"
SAMPLE = Path(__file__).parent.parent / "app" / "fixtures" / "sample_bill_lesco.json"


@pytest.fixture
def registry() -> TariffRegistry:
    return TariffRegistry.from_dir(FIXTURES / "tariffs")


@pytest.fixture
def sample_bill() -> Bill:
    return Bill.model_validate_json(SAMPLE.read_text(encoding="utf-8"))


@pytest.fixture
def blobs() -> MemoryBlobStore:
    return MemoryBlobStore()


@pytest.fixture
def graph(registry: TariffRegistry, blobs: MemoryBlobStore):  # type: ignore[no-untyped-def]
    return build_graph(
        Deps(
            extractor=FixtureExtractor(),
            explainer=TemplateExplainer(delay_s=0),
            blobs=blobs,
            rules=RuleContext(tariffs=registry),
        )
    )


@pytest.fixture
def settings() -> Settings:
    return Settings(
        env="test",
        demo_mode=True,
        log_json=False,
        log_level="WARNING",
        rate_limit_per_minute=1000,
        demo_token_delay_s=0,
        _env_file=None,
    )  # type: ignore[call-arg]


@pytest.fixture
def app(settings: Settings, blobs: MemoryBlobStore) -> FastAPI:
    return create_app(settings, blobs=blobs)


@pytest.fixture
def client(app: FastAPI) -> Iterator[TestClient]:
    with TestClient(app) as c:  # runs lifespan (container build/teardown)
        yield c


@pytest.fixture
async def aclient(app: FastAPI) -> AsyncIterator[object]:
    """Async client sharing the app's event loop, for tests that await background tasks."""
    import httpx
    from asgi_lifespan import LifespanManager

    async with LifespanManager(app) as manager:
        transport = httpx.ASGITransport(app=manager.app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as c:
            yield c
