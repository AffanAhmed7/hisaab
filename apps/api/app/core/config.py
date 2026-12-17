"""Typed application settings, loaded once at startup (see app.main.lifespan)."""

from enum import StrEnum
from pathlib import Path

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Environment(StrEnum):
    DEV = "dev"
    TEST = "test"
    PROD = "prod"


class Settings(BaseSettings):
    # .env may live in apps/api or at the repo root
    model_config = SettingsConfigDict(
        env_prefix="HISAAB_", env_file=(".env", "../../.env"), extra="ignore"
    )

    env: Environment = Environment.DEV
    log_level: str = "INFO"
    log_json: bool = True

    demo_mode: bool = True
    demo_token_delay_s: float = 0.015  # simulated streaming speed in demo mode
    cors_origins: str = "http://localhost:3000"  # comma-separated

    # --- LLM (LiteLLM model ids) ---
    extraction_model: str = "gemini/gemini-2.5-flash"
    explanation_model: str = "gemini/gemini-2.5-flash"
    fallback_models: str = ""  # comma-separated
    llm_timeout_s: float = 45.0
    llm_max_retries: int = 2
    extraction_repair_attempts: int = 1

    # --- OCR ---
    tesseract_cmd: str | None = None
    ocr_min_confidence: float = 70.0
    ocr_workers: int = 4

    # --- Uploads ---
    max_upload_mb: int = 10
    max_image_megapixels: int = 40
    stored_image_max_edge: int = 3000

    # --- Pipeline infrastructure ---
    # Unset URLs mean in-process adapters (one instance). Set both for a multi-instance deployment:
    # Postgres holds audit records + LangGraph checkpoints, Redis the event log, cache and limits.
    database_url: str | None = None  # postgresql://user:pass@host:5432/db
    db_pool_max: int = Field(default=10, ge=1)
    redis_url: str | None = None  # redis://host:6379/0
    blob_dir: Path = Path("var/blobs")  # used when blob_url is unset
    # Shared image storage: s3://bucket[/prefix]. Credentials come from the standard AWS_* env vars
    # (or an instance role), never from HISAAB_ settings.
    blob_url: str | None = None
    s3_endpoint_url: str | None = None  # R2: https://<account>.r2.cloudflarestorage.com
    s3_region: str | None = None  # R2: "auto"
    checkpointer_url: str = "auto"  # auto | memory | sqlite:///path.db | postgres
    audit_ttl_s: int = 6 * 3600  # how long audits, events and images are kept
    extraction_cache_ttl_s: int = 7 * 24 * 3600

    # --- Abuse protection ---
    rate_limit_per_minute: int = Field(default=10, ge=1)

    # --- Rule parameters (policy, not code) ---
    protected_threshold_units: int = 200
    protected_lookback_months: int = 6
    max_billing_days: int = 30
    estimated_reading_run: int = 3

    @property
    def cors_origin_list(self) -> list[str]:
        return [o.strip() for o in self.cors_origins.split(",") if o.strip()]

    @property
    def fallback_model_list(self) -> list[str]:
        return [m.strip() for m in self.fallback_models.split(",") if m.strip()]

    @property
    def resolved_checkpointer_url(self) -> str:
        if self.checkpointer_url != "auto":
            return self.checkpointer_url
        return "postgres" if self.database_url else "memory"

    @property
    def max_upload_bytes(self) -> int:
        return self.max_upload_mb * 1024 * 1024
