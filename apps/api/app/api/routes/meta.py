import asyncio

from fastapi import APIRouter
from pydantic import BaseModel

from app.api.deps import ContainerDep
from app.core.errors import ServiceUnavailable
from app.rules import catalogue

router = APIRouter(tags=["meta"])


class Ready(BaseModel):
    status: str
    checks: dict[str, str]


class Health(BaseModel):
    status: str
    demo_mode: bool
    tariff_versions: int


class RuleInfo(BaseModel):
    code: str
    summary: str


@router.get("/health", response_model=Health)
async def health(c: ContainerDep) -> Health:
    """Liveness + basic readiness: the container (tariffs, graph, stores) was built."""
    return Health(
        status="ok", demo_mode=c.settings.demo_mode, tariff_versions=len(c.tariffs.versions)
    )


@router.get("/api/rules", response_model=list[RuleInfo])
async def rules() -> list[RuleInfo]:
    """The detection catalogue, generated from the rule registry."""
    return [RuleInfo(**r) for r in catalogue()]


@router.get(
    "/ready", response_model=Ready, responses={503: {"description": "A dependency is down"}}
)
async def ready(c: ContainerDep) -> Ready:
    """Readiness for load balancers: every configured backing service answers within 2 s.
    Liveness (`/health`) deliberately doesn't check them, so a Redis blip doesn't restart pods."""

    async def probe(check: object) -> str:
        try:
            await asyncio.wait_for(check(), timeout=2)  # type: ignore[operator]
            return "ok"
        except Exception as e:  # report, don't raise: we want every check's result
            return f"error: {type(e).__name__}"

    names = list(c.health_checks)
    results = dict(
        zip(names, await asyncio.gather(*(probe(c.health_checks[n]) for n in names)), strict=True)
    )
    if any(v != "ok" for v in results.values()):
        failed = ", ".join(n for n, v in results.items() if v != "ok")
        raise ServiceUnavailable(f"not ready: {failed}")
    return Ready(status="ready", checks=results)
