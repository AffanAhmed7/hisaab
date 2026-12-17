from fastapi import APIRouter
from pydantic import BaseModel

from app.api.deps import ContainerDep
from app.rules import catalogue

router = APIRouter(tags=["meta"])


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
