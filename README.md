# Hisaab · حساب

**An agent that checks Pakistani electricity bills.** Photograph your WAPDA/DISCO or K-Electric bill. Hisaab reads it with OpenCV and Tesseract, structures it with LLM function calling, checks every line against the versioned NEPRA tariff and the Consumer Service Manual, and streams back findings with citations in Urdu or English. It can then draft your complaint.

> NEPRA's own 2023 inquiry found that *no* distribution company was billing correctly. Hisaab turns those findings into checks that anyone can run on their own bill.

## What it demonstrates

| Area | Implementation |
|---|---|
| **Agent orchestration** | LangGraph state machine with conditional routing, an `interrupt()` pause for human review, and checkpointing |
| **LLM function calling** | Forced `submit_bill` tool from a provider-safe DTO ([ADR 0003](docs/adr/0003-llm-dto-separate-from-domain.md)), validation-repair loop, fallbacks, extraction cache, per-audit cost tracking |
| **Streaming** | Background runner → per-audit event log → resumable SSE (`Last-Event-ID` replay, coalesced tokens) → idempotent React reducer |
| **Computer vision / OCR** | OpenCV page detection on a downscaled proxy (13.5× faster), single warp, illumination flattening; parallel zonal Tesseract with per-field confidence |
| **Correctness** | The LLM never computes money ([ADR 0001](docs/adr/0001-llm-never-does-arithmetic.md)); `Decimal` money; tariffs are versioned data with interval math ([ADR 0002](docs/adr/0002-tariffs-as-versioned-data.md)); numbers in AI text are checked against the findings |
| **Privacy & security** | EXIF/GPS stripped in the browser and again on the server; magic-byte sniffing, pixel caps, streaming size limits, rate limiting; PII redacted before any LLM call; CSP and security headers |
| **Quality** | 83 pytest tests (93% branch coverage) including Hypothesis property tests, mypy `--strict`, ruff, Vitest, ESLint; extraction eval and OpenAPI→TypeScript contract checks in CI |
| **Full stack** | Next.js 16 (App Router, TypeScript, Tailwind v4), FastAPI with a lifespan composition root, uv lockfile, multi-stage non-root Docker images |
| **Scaling** | Postgres (audit records with compare-and-set transitions, LangGraph checkpoints, checksummed migrations), Redis (Streams event log, cache, shared rate limits) and S3/R2 images, selected by config; proven by a two-instance integration test ([ADR 0005](docs/adr/0005-postgres-and-redis-adapters.md), [0006](docs/adr/0006-s3-blob-store.md)) |

Full design: **[docs/DESIGN.md](docs/DESIGN.md)**

## Architecture

```
Next.js ──POST /api/audits──► FastAPI ──► AuditRunner (background task) ──► LangGraph
   │                                                                          preprocess → ocr → extract → validate ─┬─► confirm (interrupt)
   │                                              EventLog ◄── typed events ◄─────────────────────────────────────────┴─► audit → explain
   └── SSE /events (Last-Event-ID) ◄── replay + tail ──┘
```
Details: [ADR 0004](docs/adr/0004-background-runner-and-event-log.md) and [DESIGN.md §5–6](docs/DESIGN.md#5-system-architecture).

## Quick start (demo mode, no API keys)

Demo mode runs the whole pipeline with a synthetic sample bill and a templated explanation.

**API** (needs [uv](https://docs.astral.sh/uv/))
```powershell
cd apps/api
uv sync
uv run uvicorn --factory app.main:create_app --reload
```

**Web** (in a second terminal)
```powershell
cd apps/web
npm install
npm run dev
```

Open http://localhost:3000 and click **Try a sample LESCO bill**.

**Checks** (the same ones CI runs)
```powershell
cd apps/api
uv run ruff check . ; uv run mypy ; uv run pytest --cov
```
```powershell
cd apps/web
npm run check
```
With `make` available: `make check`. After changing an API model, run `make contract` to regenerate `openapi.json` and the TypeScript types.

**Docker** (API, web, Postgres and Redis)
```powershell
docker compose up --build
```

### Postgres and Redis
Without `HISAAB_DATABASE_URL` and `HISAAB_REDIS_URL` everything runs in-process. To use real services (and to run the integration tests):
```powershell
docker compose up -d db redis
```
```powershell
$env:HISAAB_TEST_DATABASE_URL="postgresql://hisaab:hisaab-local-only@localhost:5432/hisaab"; $env:HISAAB_TEST_REDIS_URL="redis://localhost:6379/0"; uv run pytest
```
To run the API against them, set `HISAAB_DATABASE_URL` / `HISAAB_REDIS_URL` in `.env`. For several instances, also set `HISAAB_BLOB_URL=s3://bucket/prefix` (S3, or R2/MinIO with `HISAAB_S3_ENDPOINT_URL`) so every instance sees the same images; S3 tests run on in-process moto and need no setup. On Windows, psycopg's async mode needs the selector loop: add `--loop asyncio:SelectorEventLoop` to the uvicorn command.

### Using real models
Copy `.env.example` to `.env`, set `HISAAB_DEMO_MODE=false`, and add a provider key. Gemini's free tier is available in Pakistan. LiteLLM model IDs are set in config, so any provider can be swapped in. Install [Tesseract](https://github.com/UB-Mannheim/tesseract/wiki) for local OCR; without it, the pipeline falls back to the vision model.

## Repository layout

```
apps/api/app
  agents/     LangGraph graph, state, LLM tools
  ocr/        OpenCV preprocessing, bill templates, zonal Tesseract
  llm/        LiteLLM extractor (function calling) and streaming explainer
  rules/      deterministic bill checks → Findings
  tariffs/    versioned tariff engine + YAML data
  privacy/    PII redaction
  api/        FastAPI routes (upload, SSE, resume), middleware, rate limiting
  infra/      protocols + adapters: in-memory, Postgres (repository, migrations), Redis (event log, cache, rate limit), S3 (images)
  core/       settings, JSON logging, problem+json errors, Decimal money
  container.py  composition root built in the app lifespan
apps/web/src  Next.js app: upload (client-side compression), live audit trace, field confirmation
             lib/api.gen.ts is generated from apps/web/openapi.json
evals/        golden labels, eval runners
docs/         design doc, ADRs
```

## Status

Phase 0 (scaffold), the hardening pass and the Postgres/Redis adapters (Phase 2) are complete. See the roadmap in [DESIGN.md §17](docs/DESIGN.md#17-roadmap). Tariff values are only partly verified; unverified rates are reported as such, never guessed.

*Hisaab gives information, not legal advice.*
