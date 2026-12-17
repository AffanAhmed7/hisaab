# Hisaab: Design Document

> **Hisaab** (حساب, "account / reckoning"): an agent that audits Pakistani electricity bills, explains them in Urdu or English, and drafts the complaint, with every claim grounded in the tariff and NEPRA's Consumer Service Manual.

Status: v0.1 (scaffold) · Owner: Affan Ahmed Khan · Last updated: 2026-12-17

---

## 1. Problem

Pakistani households receive a paper electricity bill every month. Most cannot verify it, and the regulator has repeatedly found that the bills are often wrong:

- NEPRA's inquiry into the July–August 2023 bills found that **no distribution company (DISCO) was billing correctly**. The causes it named included billing cycles longer than 30 days (some over 40), meter readings taken late on purpose, and "fake and frivolous" detection bills.
- A NEPRA inquiry into April–June 2024 found overbilling at **every DISCO, including K-Electric**. A probe ordered by the Prime Minister in August 2025 confirmed it again in Lahore.
- The rules change constantly:
  - The **200-unit protected threshold**: going over it moves the whole account to the non-protected rate, reportedly for six months.
  - **Fixed charges** were introduced in 2025.
  - The protected category is planned to be **abolished by 2027**.
  - In February 2026, **net metering was replaced by net billing** for solar users, and existing contracts were then partly restored to the old terms.

What exists today: the government's *Apna Meter, Apni Reading* app (you submit a photo of your meter), apps that look up a bill by reference number, and simple unit calculators. **Nothing audits a bill against the rules, explains the result, or produces a complaint backed by evidence.** Hisaab fills that gap.

## 2. Users

| Persona | Situation | What they need from Hisaab |
|---|---|---|
| **Salaried household (Lahore/Multan)** | 180–260 units a month; living on the protected edge | "Did a 38-day cycle push me over 200 units?" |
| **Elderly parent** | Receives bills, can't read the English layout | Urdu voice explanation via WhatsApp, done by a child remotely |
| **Solar prosumer** | Net-metering contract from 2024, or a new net-billing contract | "Was my export credited at the right rate for my contract date?" |
| **Small shop owner** | Commercial tariff, gets detection bills | "Is this detection bill legitimate under the Consumer Service Manual?" |
| **Landlord / multi-meter household** | 3–10 meters | Dashboard; flag the meter that is behaving oddly |
| **Consumer advocate / journalist** | Investigating overbilling patterns | Anonymised aggregate view by DISCO / subdivision |

## 3. Product surface

### Core (v1)
1. **Audit a bill.** Upload a photo or PDF, or enter a reference number. The pipeline streams progress live, and the result is a list of findings, each with evidence and citations, plus an estimate of the overcharge in rupees.
2. **Confirm uncertain fields.** If OCR confidence is low or the arithmetic doesn't add up, the agent pauses and shows the cropped field for the user to confirm.
3. **Complaint pack.** A bilingual letter to the SDO/XEN, a draft for NEPRA's complaint portal, and an evidence appendix (bill crop, meter photo, calculation table, cited clauses), exported as PDF. **Never filed automatically.**
4. **Ask about my bill.** A chat agent with tools ("Why is FPA so high this month?"), grounded in the extracted bill and the regulation corpus.

### Differentiators (v2)
5. **Meter cross-check.** Photograph the meter on reading day; OpenCV and Tesseract read the LCD digits and the app compares them with the billed reading.
6. **Monthly watch.** A reminder on the expected reading date; seasonal anomaly detection against the same month last year.
7. **Solar net-billing audit.** Check imported and exported units and the buyback rate against the contract date (old net metering vs. the 2026 net billing).
8. **Multi-meter dashboard** for landlords and joint families.

### Reach (v3)
9. **WhatsApp bot** (Meta Cloud API): send a photo, get the audit back. **Urdu voice notes**: questions transcribed with Whisper; answers via TTS.
10. **Overbilling map**: an opt-in, anonymised heatmap of findings by DISCO and subdivision. Results are only shown for groups of at least 10 bills (k-anonymity, k ≥ 10).
11. **MCP server** exposing `audit_bill` and `explain_charge` so other AI clients can use Hisaab.

## 4. Detection catalogue

Every check is a **deterministic function**. The LLM decides what to explain and how; it never computes the money.

| Code | Check | Inputs | Method | Typical citation |
|---|---|---|---|---|
| `READING_ARITHMETIC` | Units billed match the meter readings | prev/present reading, multiplier | `(present − prev) × multiplier == units` | CSM meter reading clause |
| `LINE_ITEM_TOTAL` | Charges add up to the total | line items, total | Sum within ±Rs 1 | Bill format |
| `BILLING_CYCLE_LONG` | Reading interval longer than 30 days | reading dates | `days > 30`; pro-rate units to 30 days | NEPRA 2023 inquiry; CSM reading schedule |
| `SLAB_PUSH` | Long cycle pushed the bill into a higher slab or out of protected status | units, days, tariff | Pro-rated units ≤ threshold < billed units | as above |
| `PROTECTED_STATUS` | Charged non-protected rates although the last N months were ≤ 200 units | 12-month history, category | Rolling-window rule (N configurable; currently 6) | Tariff notification |
| `ESTIMATED_READING` | Identical units for 3+ months in a row (suggests estimated or "average" billing) | history | Run-length detection | CSM; NEPRA decisions against estimated billing |
| `ENERGY_CHARGE_MISMATCH` | Billed energy charge differs from what the tariff gives | units, category, period | Versioned tariff engine | Tariff SRO |
| `TAX_STATUS` | Advance income tax applied although the consumer is a filer | ATL status, line items | Look up the FBR Active Taxpayer List (ATL) | Income Tax Ordinance (bill provisions) |
| `DETECTION_BILL` | Detection charges without the required procedure | line items, user answers | Checklist, plus asking the user via interrupt | CSM detection billing chapter |
| `METER_MISMATCH` | Photographed meter reading is below the billed reading | meter photo OCR | Digit OCR plus confidence | CSM meter reading clause |
| `SEASONAL_ANOMALY` | Usage far above the same month last year | history | Robust z-score / median absolute deviation (MAD) | — (informational) |
| `NET_BILLING_RATE` | Wrong export rate for the contract vintage | contract date, export units | Prosumer Regulations rule table | NEPRA Prosumer Regulations 2026 |

Each finding has the shape `{code, severity, title, evidence, estimated_overcharge_pkr?, citations[], confidence}`.

## 5. System architecture

```
┌─────────────── Clients ───────────────┐
│ Next.js PWA (camera, Urdu RTL)        │   WhatsApp Cloud API (v3)
│   └─ EventSource ◄── SSE ──┐          │          │
└────────────────────────────┼──────────┘          │
                             │                     ▼
┌──────────────────── FastAPI (apps/api) ─────────────────────┐
│ /api/audits  (upload)       /api/audits/{id}/events  (SSE)  │
│ /api/audits/{id}/resume (human-in-the-loop)  /api/chat      │
│                                                             │
│  LangGraph orchestrator ─────────────┐                      │
│   preprocess → ocr → extract →       │ tools:               │
│   validate ─┬─► confirm (interrupt)  │  tariff engine       │
│             └─► audit → explain      │  rule checks         │
│                                      │  regulation RAG      │
│  Checkpointer (Memory → Postgres)    │  ATL lookup          │
└──────┬───────────────┬───────────────┴──────────────────────┘
       │               │
  Postgres+pgvector   Redis (job queue, rate limits)   Object storage (bill images)
  bills, audits,      Worker: OpenCV + Tesseract        Langfuse (traces, cost)
  tariffs, chunks     LiteLLM → Gemini / OpenAI / Groq / Claude
```

**Monorepo layout**

```
apps/api      FastAPI + LangGraph + OCR + tariff/rules engine (Python 3.12)
apps/web      Next.js (App Router, TypeScript, Tailwind)
evals/        golden set, synthetic bill generator, metric runners
infra/        docker-compose, deployment notes
docs/         this document, ADRs
```

### Runtime architecture (implemented)

The HTTP layer never runs the agent itself. Uploads are stored, an audit record is created and a
background **runner** drives the graph; every event goes into a per-audit **event log**, and SSE
clients are just readers of that log ([ADR 0004](adr/0004-background-runner-and-event-log.md)).

```
POST /api/audits ─► validate + normalise image ─► BlobStore.put ─► AuditRepository.create ─► AuditRunner.start
                                                                                                │ asyncio task
GET  /events ◄── SSE (id = seq) ◄── EventLog.subscribe(after=Last-Event-ID) ◄── EventLog.publish ◄┘ graph.astream
POST /resume ─► AuditRunner.resume(Command(resume=…)) ─► same task model, same event log
```

| Component | Protocol | Single process (default) | Multi-instance ([ADR 0005](adr/0005-postgres-and-redis-adapters.md)) |
|---|---|---|---|
| `AuditRepository` | `create / get / transition (CAS) / expired / delete` | in-memory | **Postgres** (conditional `UPDATE`) |
| Checkpointer | LangGraph saver | `InMemorySaver`, optional SQLite | **`AsyncPostgresSaver`** on the same pool |
| `EventLog` | `publish / subscribe(after) / forget` | in-memory, `asyncio.Condition` fan-out | **Redis Streams** (`XADD 0-*`, `XREAD BLOCK`) |
| `Cache` | `get / set` | in-memory TTL + LRU | **Redis** `SET EX` |
| `RateLimiter` | `check(key)` | in-memory sliding window | **Redis** sorted-set sliding window |
| `BlobStore` | `put / get / delete_prefix` | memory, local files (atomic writes, path-escape checks) | **S3 / R2 / MinIO** via obstore ([ADR 0006](adr/0006-s3-blob-store.md)) |

Adapters are chosen by configuration: `HISAAB_DATABASE_URL` switches on Postgres (records +
checkpoints, migrations applied at startup under an advisory lock) and `HISAAB_REDIS_URL` switches
on Redis, and `HISAAB_BLOB_URL` (`s3://bucket/prefix`) switches images to object storage. `/ready`
probes whichever are configured; `/health` stays a pure liveness check.

All of it is wired once in a **composition root** (`app/container.py`) inside the FastAPI lifespan;
`create_app(settings)` is a factory, so tests build isolated apps with fake stores and no globals.
A sweeper task deletes audits, events and images after `HISAAB_AUDIT_TTL_S`.

## 6. Agent graph

### State
Graph state holds **keys, not bytes**: images live in the blob store, so checkpoints stay small
and nothing large is copied on every super-step.

```python
class AuditState(TypedDict, total=False):
    audit_id: str
    language: str
    disco_hint: str | None
    image_key: str | None        # blob key of the normalised upload
    processed_key: str | None    # blob key of the OpenCV output
    page_found: bool
    ocr_text: str | None         # non-PII zones only
    ocr_confidence: dict[str, float]
    pii_terms: list[str]         # redacted before any LLM call
    bill: dict                   # Bill, JSON-serialised for the checkpointer
    issues: list[str]            # validation problems that need a human
    human_confirmed: bool
    findings: list[dict]
    explanation: str
    unsupported_numbers: list[str]          # guardrail output
    llm_cost_usd: Annotated[float, add]     # reducer: summed across nodes
```

### Nodes and routing
| Node | What it does | Emits (SSE) |
|---|---|---|
| `preprocess` | OpenCV: find the page outline, correct perspective, deskew, adaptive threshold | `progress` |
| `ocr` | Identify the template (ORB), then zonal Tesseract OCR with per-field confidence. If Tesseract is unavailable, skip and leave the work to the vision model | `progress` |
| `extract` | LLM **forced function call** `submit_bill(Bill)`: OCR text in; image crops only for fields with low confidence | `progress` |
| `validate` | Arithmetic and internal-consistency checks; collects `issues` | `progress` |
| `confirm` | `interrupt({fields, issues})`. The UI shows the fields and the user's corrections are merged back in | `interrupt` |
| `audit` | Runs the detection catalogue and the tariff engine | `finding` × N |
| `explain` | LLM streams a plain-language summary in the user's language, citing only clauses that were actually retrieved | `token` × N |

Routing: `validate → confirm` if `issues` exist, otherwise `validate → audit`. `confirm → validate` (re-check after the user's corrections).

**Checkpointing:** `thread_id = audit_id`. MemorySaver during development, PostgresSaver in production. This makes audits resumable after an interrupt or a dropped connection.

### SSE event contract
Events are Pydantic models (`app/schemas/events.py`), discriminated on `type`, published in the
OpenAPI document and turned into TypeScript types with `openapi-typescript`, so the browser and the
server cannot drift apart (CI fails if the generated files are stale).

```
id: 7   event: progress   data: {"type":"progress","node":"ocr","message":"Reading 14 fields…"}
id: 9   event: interrupt  data: {"type":"interrupt","fields":{"units_billed":243},"issues":[…]}
id: 12  event: finding    data: {"type":"finding","finding":{…Finding}}
id: 20  event: token      data: {"type":"token","text":"آپ کا بل"}
id: 41  event: done       data: {"type":"done","summary":{"findings":4,"issues":3,
                                  "estimated_overcharge_pkr":null,"explanation_verified":true,
                                  "unsupported_numbers":[],"llm_cost_usd":0.0012}}
id: 41  event: error      data: {"type":"error","code":"extraction_failed","message":"…"}
```

- **One stream per audit**, open through the human-review pause; resuming is a `POST`, and progress
  continues on the same connection.
- **Resumable:** `id` is a gapless per-audit sequence. On reconnect the browser sends
  `Last-Event-ID` and only missed events are replayed; `?after=` is the fallback for a fresh
  `EventSource`. The client reducer ignores ids it has already applied, so replays are idempotent.
- Tokens are **coalesced** (48 chars or 50 ms) to cut SSE frames ~10× without visible lag.
- `retry: 3000` on the first frame, comment pings every 15 s, `X-Accel-Buffering: no` for proxies.

## 7. OCR pipeline

1. **Upload normalisation:** the browser downsizes to 2400 px and re-encodes (dropping EXIF/GPS); the server sniffs magic bytes (not the declared type), caps decoded pixels (decompression-bomb guard, also `OPENCV_IO_MAX_IMAGE_PIXELS`), applies EXIF rotation and re-encodes to JPEG, stripping metadata again.
2. **Preprocess (OpenCV):** page detection runs on a **1000 px proxy** (Canny → largest convex quadrilateral), and the corners are scaled back so the full image is warped **once**, straight to ≤ 3000 px. Uneven lighting is removed by dividing by a morphological-close background estimate, then Otsu binarisation. Benchmark on a synthetic 12 MP photo: **2154 ms → 159 ms (13.5×)** with equal text quality (`scripts/bench_preprocess.py`).
3. **Template registry:** one entry per DISCO layout. Each zone is a box relative to the page (`x, y, w, h` as fractions of width and height), plus a type (`int`, `date`, `money`, `text`, `table`). Templates are identified by ORB feature matching against reference images (logo and header).
4. **Zonal OCR:** `pytesseract.image_to_data` per zone, run **in parallel** on a thread pool (Tesseract releases the GIL; `OMP_THREAD_LIMIT=1` avoids oversubscription), with a per-zone `--psm` mode and a character whitelist (digits for readings). Confidence is the mean word confidence.
5. **Routing by confidence:** fields below the threshold are cropped and sent to a vision model. If they're still uncertain, the user confirms them via interrupt. **Only the crops go out**, never the whole bill: cheaper and more private.
6. **Meter LCD reading:** isolate the digit window (largest bright rectangle), then use a seven-segment Tesseract model or a small digit classifier. Compare the result with the billed reading.
7. **Urdu:** bill fields are printed in English digits and labels, where Tesseract is strong. Tesseract is weak at Urdu Nastaliq (published benchmarks show high error rates), so any Urdu text goes to the vision model.

## 8. Tariff and rules engine

- Tariffs are **data, not code**: YAML files under `apps/api/app/tariffs/data/`, one per notification, each with `effective_from`, `effective_to`, `source_url` and `verified`.
- **Lookup by date:** a bill is priced with the tariff in force for its reading period. If the period spans two tariffs, it is split by days.
- **Data provenance:** every rate carries a source. If a value hasn't been verified, the engine returns `unverified` components rather than guessing, and the UI says so.
- Slab methods are configurable per category (`telescopic` vs `single_slab`), so a policy change is a data change, not a code change.

## 9. Regulation RAG

- **Corpus:**
  - the NEPRA Consumer Service Manual (approved November 2025, plus any amendments)
  - tariff and FPA notifications
  - the Prosumer Regulations 2026
  - published NEPRA complaint decisions (hundreds of PDFs on nepra.org.pk)
- **Chunking:** split the Consumer Service Manual by clause number (`6.1`, `6.2`, …) so citations are exact. Split decisions into *facts / DISCO response / finding / order*.
- **Retrieval:** hybrid search (BM25 + pgvector embeddings), reranked, with filters on DISCO and year.
- **Citation check:** the explainer may only cite chunk IDs that were retrieved. A post-check rejects any clause number that isn't in the retrieved text.
- **"Similar cases":** find NEPRA decisions whose facts look like the current findings ("estimated billing for 4 months, QESCO, 2025").

## 10. LLM strategy

| Role | Default model | Fallback | Why |
|---|---|---|---|
| Extraction (function calling) | Gemini Flash | GPT mini-class / Groq Llama | Cheap and fast; strict schema |
| Vision on crops | Gemini Flash (vision) | GPT-4o-class | Only low-confidence crops |
| Explanation / complaint | Claude Sonnet / Gemini Pro | GPT-class | Quality of Urdu and of reasoning |
| Chat agent | Same as explanation | — | Tool use |

- Routing and fallback via **LiteLLM**, with model choices set in config, not code.
- **Budget:** target < Rs 5 per audit; logged per audit in Langfuse.
- **Prompt-injection defence:** bill text is wrapped and labelled as untrusted data. The tools available to the model are read-only. Output is validated against a schema.
- **The LLM never does arithmetic.** Numbers in the explanation are filled in from tool results.
- **Separate DTO for the model** ([ADR 0003](adr/0003-llm-dto-separate-from-domain.md)): the tool schema is `BillExtraction`, flattened (`$ref` inlined, titles dropped) so every provider accepts it, and without PII fields. It is converted to the domain `Bill` (exact `Decimal` money) after validation.
- **Validation-repair loop:** if the tool arguments fail Pydantic validation, the errors are sent back as a `tool` message and the model gets one more attempt (configurable) before the audit fails with a friendly error.
- **Resilience:** per-call timeout, retries with backoff and a fallback model list, all via LiteLLM.
- **Extraction cache:** keyed by a hash of the redacted OCR text or the image bytes, so re-uploading the same bill costs nothing.
- **Cost accounting:** a per-audit `UsageMeter` records model, purpose, cost and cache hits; the total is in the `done` event and the audit snapshot.
- **Numeric guardrail:** after streaming, every number in the explanation (Western or Urdu digits) is checked against the numbers in the findings; mismatches are flagged in the UI instead of silently trusted.

## 11. Privacy, safety, legal

- **Redaction before any LLM call:** CNIC, phone numbers, names and addresses (from the template's name and address zones). The reference number is extracted locally with a regex.
- **Retention:** images are deleted after 30 days by default; users can delete them immediately.
- **Not legal advice.** A banner says so, every complaint draft needs the user's approval, and nothing is filed automatically.
- **Aggregation** is opt-in only, with k-anonymity (k ≥ 10).
- **Duplicate bills** are fetched only for the user's own reference number, when they ask. No bulk scraping.

## 12. Data model (Postgres)

**Implemented** (`apps/api/app/infra/migrations/`, applied at startup):

```
schema_migrations(version pk, checksum, applied_at)        -- migration runner bookkeeping
audits(id pk, status CHECK (…), language, disco_hint, image_key, created_at, updated_at)
  index (updated_at)                                        -- TTL sweeps
checkpoints, checkpoint_blobs, checkpoint_writes, …        -- owned by LangGraph's AsyncPostgresSaver
```

**Planned** (accounts, history and RAG):

```
users(id, phone, locale, created_at)
meters(id, user_id, disco, reference_hash, tariff_code, label)
bills(id, meter_id, period_start, period_end, units, total, raw_image_key, extracted jsonb, extraction_version)
audits(id, bill_id, status, findings jsonb, overcharge_pkr, model_costs jsonb, created_at)
tariff_versions(id, name, effective_from, effective_to, source_url, verified, payload jsonb)
reg_chunks(id, doc_id, clause, text, embedding vector(768), meta jsonb)
complaints(id, audit_id, language, body, status, exported_at)
```

## 13. API

| Method | Path | Purpose |
|---|---|---|
| `GET` | `/health` | Liveness and readiness (tariff versions loaded, demo mode) |
| `GET` | `/api/rules` | Detection catalogue, generated from the rule registry |
| `POST` | `/api/audits` | Multipart (`bill` optional, `language`, `disco_hint`) → `201 {audit_id, status, events_url}`; starts the run |
| `GET` | `/api/audits/{id}/events` | SSE stream; honours `Last-Event-ID` (or `?after=`) |
| `POST` | `/api/audits/{id}/resume` | `{"corrections": {field: value}}` → `202`; only correctable fields accepted, `409` unless waiting |
| `GET` | `/api/audits/{id}` | Snapshot: status, bill, findings, explanation, summary |
| `POST` | `/api/chat` | (v1.1) Tool-using bill chat, also over SSE |

Errors are RFC 9457 `application/problem+json` (`413` too large, `415` not an image, `422`
invalid correction, `429` rate limited, `404`, `409`). Every response carries `X-Request-ID`.
Uploads are size-limited while streaming, before the whole body is buffered.

## 14. Evals and quality

| Suite | Data | Metric | CI gate |
|---|---|---|---|
| Extraction | 100 hand-labelled bills plus 1,000 synthetic | Per-field exact match; CER on text | ≥ 95% on numeric fields |
| Detection | Labelled findings per bill | Precision / recall per code | Precision ≥ 0.9 |
| Tariff engine | Bills where the energy charge is known | Absolute error in Rs | 0 for verified tariffs |
| RAG | 60 questions with gold clauses | Recall@5, citation faithfulness | ≥ 0.85 |
| Explanation | 40 bills | LLM-as-judge rubric (accuracy, clarity, Urdu fluency) plus a human spot check | No regression |

**Implemented gates (run on every push):** ruff (lint + format), mypy `--strict`, pytest with branch coverage ≥ 85% (currently ~93%), Hypothesis property tests on the tariff engine (monotonic, every unit billed exactly once, single-slab ≥ telescopic, period splits sum to the period), the extraction eval, OpenAPI/TypeScript contract drift, ESLint + `tsc` + Vitest on the web app, and Docker builds.

**Synthetic bill generator:** HTML bill templates filled with random but internally consistent data (Faker plus the tariff engine), rendered to PNG with Playwright, then augmented with blur, perspective warp, shadows and JPEG artefacts. The labels are perfect by construction.

## 15. Observability
- Langfuse traces per audit: node latency, tokens, cost, model, retries.
- Structured JSON logs; `request_id` and `audit_id` are carried in `contextvars`, so every line from a request or a background run is correlated. Pure-ASGI middleware (no `BaseHTTPMiddleware`, which breaks streaming) sets `X-Request-ID` and logs latency.
- Dashboards: p95 audit latency, routing rate (Tesseract → vision → human), cost per audit, findings per DISCO.

## 16. Deployment (Pakistan-specific)

| Piece | Free / cheap option | Notes |
|---|---|---|
| Web | Vercel Hobby | |
| API + worker | Hugging Face Docker Space, or Render | Docker image includes Tesseract |
| DB + storage + auth | Supabase free tier | pgvector included |
| Redis | Upstash free tier | |
| LLMs | Gemini API (Pakistan supported; free tier for development), OpenAI / Claude via a virtual USD card | Don't send real user data on the free tier (it may be used for training) |
| Payments (optional demo) | Safepay / Easypaisa sandbox | Stripe does not onboard Pakistani merchants |

## 17. Roadmap

| Phase | Scope | Exit criteria |
|---|---|---|
| **0. Scaffold** ✅ | Monorepo, graph skeleton, SSE, tariff engine, rules, demo mode, CI | `pytest` green; web build green; sample audit streams end to end |
| **1. Real extraction** | LESCO template calibrated, Tesseract zones, LiteLLM function-calling extractor, confirm interrupt UI | 20 real LESCO bills ≥ 90% field accuracy |
| **2. Rules + RAG** | Verified FY25-26 tariff, Consumer Service Manual ingest, citation check, Postgres persistence | 60-question RAG eval ≥ 0.85 |
| **3. Product polish** | Complaint PDF, Urdu UI, auth, history, K-Electric template | Demo video; 5 external testers |
| **4. Differentiators** | Meter LCD OCR, net-billing audit, monthly watch, Langfuse dashboards | Eval gates in CI |
| **5. Reach** | WhatsApp bot, voice notes, overbilling map, MCP server | Public beta |

## 18. Risks

| Risk | Mitigation |
|---|---|
| Many bill layouts that change over time | Template registry + vision fallback; start with LESCO + KE |
| Tariffs change often | Versioned data with provenance; unverified values shown as such |
| Wrong accusation against a DISCO | Confidence thresholds, human confirmation, "possible issue" wording, evidence attached |
| Free-tier limits on LLMs | LiteLLM fallback chain; caching; crops only |
| PII leakage | Local redaction, crops only, retention limits |
| Legal exposure | Information only, user files the complaint, disclaimers |

## 19. Demo script (2 minutes)

The numbers below are illustrative.

1. Phone photo of a crumpled LESCO bill → the live trace shows deskew → OCR → extraction.
2. One field has low confidence → the agent pauses → the user confirms.
3. Findings stream in: **"38-day billing cycle pushed you from 192 to 243 units, out of protected status. Estimated overcharge Rs 3,410."** With CSM clause citations.
4. Urdu explanation streams; tap "Complaint pack" → bilingual PDF.
5. Cut to the Langfuse trace (cost Rs 2.1, 11.4 s) and the eval dashboard in CI.
