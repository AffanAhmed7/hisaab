from __future__ import annotations

import asyncio
import os
import sys
import uuid
from collections.abc import AsyncIterator, Iterator
from pathlib import Path
from typing import Any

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


if sys.platform == "win32":
    # psycopg's async mode can't use Windows' default Proactor loop, so tests use the Selector
    # loop there. Defined only on Windows: pytest-asyncio rejects a hook that returns None, and
    # Linux (CI, production) needs no override.
    def pytest_asyncio_loop_factories(config: Any, item: Any) -> Any:
        return {"selector": asyncio.SelectorEventLoop}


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
        database_url=None,  # never pick up a developer's real HISAAB_DATABASE_URL
        redis_url=None,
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


# ------------------------------------------------------------------ real backing services
# Integration tests run against real Postgres/Redis when these are set (CI provides both as
# service containers); otherwise they skip. `docker compose up db redis` works locally.
TEST_DATABASE_URL = os.environ.get("HISAAB_TEST_DATABASE_URL")
TEST_REDIS_URL = os.environ.get("HISAAB_TEST_REDIS_URL")


@pytest.fixture
async def pg_url() -> AsyncIterator[str]:
    """A fresh, empty database per test (created and force-dropped around it)."""
    if not TEST_DATABASE_URL:
        pytest.skip("HISAAB_TEST_DATABASE_URL not set")
    import psycopg
    from psycopg import sql
    from psycopg.conninfo import make_conninfo

    name = f"hisaab_test_{uuid.uuid4().hex[:12]}"
    async with await psycopg.AsyncConnection.connect(TEST_DATABASE_URL, autocommit=True) as admin:
        await admin.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(name)))
    try:
        yield make_conninfo(TEST_DATABASE_URL, dbname=name)
    finally:
        async with await psycopg.AsyncConnection.connect(
            TEST_DATABASE_URL, autocommit=True
        ) as admin:
            await admin.execute(
                sql.SQL("DROP DATABASE IF EXISTS {} WITH (FORCE)").format(sql.Identifier(name))
            )


@pytest.fixture
async def pg_pool(pg_url: str) -> AsyncIterator[Any]:
    from app.infra.postgres import migrate, open_pool

    async with open_pool(pg_url) as pool:
        await migrate(pool)
        yield pool


@pytest.fixture
async def redis_client() -> AsyncIterator[Any]:
    if not TEST_REDIS_URL:
        pytest.skip("HISAAB_TEST_REDIS_URL not set")
    from app.infra.redis import open_redis

    async with open_redis(TEST_REDIS_URL) as r:
        yield r


@pytest.fixture
def key_prefix() -> str:
    """Unique Redis key namespace per test, so tests never see each other's data."""
    return f"test:{uuid.uuid4().hex[:8]}:"


# ------------------------------------------------------------------ S3 (moto, in-process)
# Unlike Postgres/Redis, S3 tests never skip: moto serves the S3 API from a thread.
@pytest.fixture(scope="session")
def s3_endpoint() -> Iterator[str]:
    from moto.server import ThreadedMotoServer

    with pytest.MonkeyPatch.context() as mp:
        # Fake credentials for the S3 client; obstore reads the standard AWS_* variables.
        mp.setenv("AWS_ACCESS_KEY_ID", "test")
        mp.setenv("AWS_SECRET_ACCESS_KEY", "test")
        server = ThreadedMotoServer(ip_address="127.0.0.1", port=0, verbose=False)
        server.start()
        host, port = server.get_host_and_port()
        try:
            yield f"http://{host}:{port}"
        finally:
            server.stop()


@pytest.fixture
def s3_bucket(s3_endpoint: str) -> str:
    """A fresh bucket per test; returns its s3:// URL (with a key prefix, as in production)."""
    import boto3

    name = f"hisaab-test-{uuid.uuid4().hex[:10]}"
    boto3.client(
        "s3",
        endpoint_url=s3_endpoint,
        region_name="us-east-1",
        aws_access_key_id="test",
        aws_secret_access_key="test",
    ).create_bucket(Bucket=name)
    return f"s3://{name}/hisaab"
