# Medical RAG Platform

[Phase 18 short notice retrieval](docs/NOTICE_RETRIEVAL.md) compares two layouts and three thresholds on the same 36 held-out questions. The original visitor-policy regression now passes all eight cases after reindexing.

[Phase 17 answer reliability](docs/ANSWER_RELIABILITY.md) covers local extractive QA, numbered evidence selection, the eight-case evaluation and remaining OpenRouter limitations.

[Generation budgets and verification](docs/GENERATION_BUDGETS.md) explains shared UTC caps, per-membership accounting and the isolated live check.

[Redis and cost optimization](docs/REDIS_AND_COST_OPTIMIZATION.md) explains activation, cross-worker reuse, measured latency, usage estimates and the semantic cache experiment.

[Security and medical safety validation](docs/SECURITY_AND_MEDICAL_SAFETY.md) summarizes local checks, Redis behavior and remaining release decisions.

[Monitoring and observability](docs/MONITORING_AND_OBSERVABILITY.md) explains the hospital administrator dashboard, stage timings, trace IDs and usage reporting.

[Feedback and continuous improvement](docs/FEEDBACK_AND_CONTINUOUS_IMPROVEMENT.md) covers ratings, reviewer decisions, metrics and regression checks.

[How we evaluated and improved RAG](docs/HOW_WE_EVALUATE_RAG.md) walks through the actual questions, formulas, percentages and limits of the 70% to 86.67% experiment.

A secure, multi-tenant medical knowledge assistant for verified doctors and authorized hospital employees. The initial scope is approved hospital reference documents only; patient records and patient-identifying data are out of scope.

**Current phase** - Local short notice retrieval. [Local embeddings and worker reliability](docs/LOCAL_EMBEDDINGS.md). Install the pinned model before starting Compose. See [implementation status](IMPLEMENTATION_STATUS.md) for validation limits.

## Stage 1 — Backend foundation

The FastAPI backend includes environment-backed settings, async SQLAlchemy/PostgreSQL, Redis lifecycle and readiness checks, Alembic, structured request logs, safe errors, request IDs, CORS, health endpoints, and local Docker Compose configuration. The isolated Compose stack previously passed readiness verification.

## Stage 2 — Authentication and RBAC (Completed)

The project owner reports that the Stage 2 migration was applied and all **28 tests passed**. The run produced one Starlette/httpx deprecation warning, recorded as non-blocking technical debt. This workspace has not independently rerun the Docker-backed suite.

Implemented authentication and authorization include invite-only registration, login/logout, password reset, HttpOnly access/refresh cookies, CSRF checks, session rotation/revocation, hospital memberships, permission checks, user and invitation administration, platform hospital operations, audit events, and PostgreSQL RLS. MFA is deferred by owner decision. See [implementation status](IMPLEMENTATION_STATUS.md) and [technical decisions](docs/TECHNICAL_DECISIONS.md).

## Stage 3 — Frontend foundation (Completed)

The `frontend` app uses strict TypeScript, React, Vite, Tailwind, React Router, TanStack Query, Zustand, React Hook Form, Zod, and Lucide. It provides responsive authentication screens, a permission-aware hospital workspace, profile/session management, hospital user/invitation administration, and platform hospital operations. The Stage 5 chat page sends one stateless question to the authenticated API, displays server-validated citations and abstentions, and does not save history. Other pages without backend support show explicit empty or unavailable states. No clinical or analytics data is fabricated.

The API client sends credentials with requests and echoes the readable `csrf_token` cookie in `X-CSRF-Token` for mutations. Auth tokens are never stored in browser storage. The backend remains authoritative for authorization and hospital isolation.

## Stage 4 — Document management and ingestion (In Progress)

Stage 4 now includes permission-scoped knowledge bases, explicit member grants, private uploads, immutable versions, processing status/retry, separately permissioned document approval, approved-version downloads, archive, and a two-step permanent purge. The responsive document workspace is available at **Library → Documents**. Uploads require an explicit library grant. In local learning mode, `ALLOW_UNSCANNED_UPLOADS=true` skips malware scanning; use only trusted public or synthetic files because uploads are not scanned. The flag is rejected in staging/production. Unapproved documents are not retrieval-eligible. The worker extracts PDF, DOCX, TXT, or Markdown, chunks by section/page, encodes passages locally by default, validates persisted chunk indexes, and retries within configured bounds. Development stores uploads in the ignored repository directory `var/private-objects`; Compose bind-mounts it into the API and worker. Uploads are capped at 50 MiB. Production selects S3-compatible storage with server-side encryption.

When you are ready to test malware scanning, start the worker and scanner from the repository root:

```powershell
docker compose --profile ingestion up --build -d backend document-worker clamav
```

Development uses [local MiniLM](docs/LOCAL_EMBEDDINGS.md) for embeddings. In OpenRouter mode, answer generation can send the question and evidence to OpenRouter. Use only synthetic or public data. The local scanner is opt-in.

The public SciFact benchmark is complete. For any additional evaluation, use a non-PHI corpus and human-reviewed relevance judgments; keep JSONL inputs outside version control. The runner expects corpus fields `id` and `text`, and query fields `query` and `relevant_ids`. From `backend/`, run:

```powershell
python scripts/benchmark_embeddings.py --corpus C:\secure\stage4-corpus.jsonl --queries C:\secure\stage4-judgments.jsonl --output C:\secure\stage4-metrics.json
```

The runner reports aggregate Recall@1, Recall@3, and MRR for keyword overlap and the configured embedding model. The completed public BEIR SciFact evaluation and metrics are recorded in [implementation status](IMPLEMENTATION_STATUS.md); source corpus and judgments stay outside version control. This general scientific retrieval result is not a clinical evaluation. See [implementation status](IMPLEMENTATION_STATUS.md) for remaining owner acceptance gates.

Stage 4 automated verification includes the backend checks and **37 focused learning-policy/configuration tests**, Ruff check/format, frontend **11 component tests**, lint and strict production build, and **10 Playwright desktop/tablet checks**. The owner reports a prior full backend suite of **70 tests**, including 4 PostgreSQL integration tests against an isolated migrated test database. The refreshed worker image builds without Torch/CUDA; Compose configuration validates. Stage 4 provider handling, resource limits, and hospital permissions remain deferred owner checks. ClamAV deployment verification is deferred; local uploads use the explicit learning-only bypass. Stage 5 includes authorized retrieval and a development chat path with opt-in history; current workspace verification is recorded in [implementation status](IMPLEMENTATION_STATUS.md). Use public/synthetic content only because the development chat sends questions and retrieved passages to the external OpenRouter service. [Quality calibration](docs/EVALUATION.md#phase-9f-quality-experiment) records synthetic multi-source results and provider limitations. [Phase 9 evaluation](docs/EVALUATION.md#phase-9-offline-comparison) compares two retrieval plans with a local dashboard. [Phase 8 chat](docs/RAG_IMPLEMENTATION.md#inspecting-the-evidence) adds saved question search, expandable citations and authorized PDF previews. Phase 7 backend verification on isolated PostgreSQL: 160 passed; Ruff check/format pass. The updated SciFact RRF benchmark attempt was rate-limited and must be retried.

### Run the frontend

With the backend running at `http://localhost:8000`:

```powershell
Set-Location frontend
npm install
npm run dev
```

Vite proxies `/api` to `http://localhost:8000`. Set `VITE_API_BASE_URL` when the API is hosted elsewhere. The API's allowed frontend origin must include the Vite origin, typically `http://localhost:5173`.

### Frontend checks

From `frontend`:

```powershell
npm run build
npm run lint
npm test
npm run test:e2e
```

`npm run build`, `npm run lint`, and `npm test` pass; the component suite has 9 passing tests covering permission-filtered navigation, cookie/CSRF use, login, session revocation, logout, hospital switching, API error request IDs, and the absence of feature-data requests for later-stage pages. All 8 Playwright desktop/tablet browser checks pass using mocked API responses. Backend Compose tests passed (30 tests, including PostgreSQL RLS integration) with one non-blocking Starlette/httpx deprecation warning. The owner confirms live UI and API workflows are working.

If Playwright's managed browser is unavailable but Microsoft Edge is installed, point Playwright at Edge in PowerShell before running the browser checks:

```powershell
$env:PLAYWRIGHT_CHROMIUM_EXECUTABLE = "C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"
npm run test:e2e
```

In this workspace Playwright's Chromium download returned `EACCES`, and its default install location returned `EPERM`; the browser checks ran with installed Microsoft Edge.

## Run the backend

For a fresh database, run these commands from the repository root with Docker Desktop running. The initializer creates an ignored .env with separate random credentials and refuses to overwrite existing files. Install the [local model files](docs/ANSWER_RELIABILITY.md) before starting the services.

```powershell
python backend/scripts/init_local_env.py
docker compose up --build -d
```

For an existing database volume, preserve .env and the volume. POSTGRES_PASSWORD must match the migration role password already stored in PostgreSQL. APP_DATABASE_PASSWORD must match the application role. Changing environment variables alone does not rotate existing database passwords. Update both connection URLs or use the variable references in .env.example. Use an independent random AUTH_TOKEN_SECRET. Never commit .env.

Local PostgreSQL maps to host port `55432`, Redis to `16379`, and Mailpit to `8025`. Bootstrap the first platform administrator after the backend is healthy:

```powershell
docker compose exec backend python -m app.auth.bootstrap admin@example.test
```

The command prompts for a password. Use platform hospital APIs to create a hospital and issue the first administrator invitation. Invitation and password-reset messages are visible in the local Mailpit inbox at `http://localhost:8025`.

Liveness: `http://localhost:8000/api/v1/health/live`  
Readiness: `http://localhost:8000/api/v1/health/ready`

## Backend checks

From the repository root in PowerShell:

```powershell
Set-Location backend
python -m pip install -e "[dev]"
Set-Location ..
$env:PYTHONPATH = "backend"
python -m pytest backend/tests -q
ruff check backend
ruff format --check backend
```

To run the Compose suite including PostgreSQL RLS integration:

```powershell
docker compose --profile test run --build --rm test
```

## Architecture and planning

- [Architecture](docs/ARCHITECTURE.md)
- [Database design](docs/DATABASE.md)
- [Security and privacy](docs/SECURITY.md)
- [Saved conversations, follow-ups and retention](docs/RAG_IMPLEMENTATION.md#6-conversational-retrieval)
- [Medical safety boundaries](docs/RAG_IMPLEMENTATION.md#medical-safety-boundaries) and [safety checks](docs/EVALUATION.md#phase-6-safety-regression)
- [How excerpts and citations are verified](docs/RAG_IMPLEMENTATION.md#how-verification-works)
- [Configure local reranking](docs/RAG_IMPLEMENTATION.md#local-setup) and [compare results](docs/EVALUATION.md#phase-5e-reranking)
- [Compare hybrid retrieval strategies](docs/EVALUATION.md#phase-5d-hybrid-retrieval)
- [Compare document chunking strategies](docs/EVALUATION.md#phase-5c-chunking-comparison)
- [Run the RAG evaluation and interpret its baseline](docs/EVALUATION.md)
- [How RAG works in this repository](docs/RAG_IMPLEMENTATION.md)
- [RAG, ingestion, caching, and safety](docs/RAG_PIPELINE.md)
- [API conventions](docs/API.md)
- [Evaluation framework](docs/EVALUATION.md)
- [Technical decisions](docs/TECHNICAL_DECISIONS.md)
- [Implementation plan](docs/IMPLEMENTATION_PLAN.md)
- [Implementation status](IMPLEMENTATION_STATUS.md)
- [Development roadmap](MEDICAL_RAG_DEVELOPMENT_ROADMAP.md)
