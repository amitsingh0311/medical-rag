# Medical RAG Platform Architecture

**Status:** Stage 0 proposal; pending project owner approval  
**Roadmap:** [`MEDICAL_RAG_DEVELOPMENT_ROADMAP.md`](../MEDICAL_RAG_DEVELOPMENT_ROADMAP.md)

## Purpose and intended use

The Medical RAG platform is a hospital-scoped clinical knowledge support tool for verified doctors and authorized hospital employees. It retrieves evidence from approved hospital reference documents and presents cited answers. It does not independently diagnose patients, prescribe treatment, replace clinical judgment, or initially process patient records or patient-identifying data.

## Architecture at a glance

Use a modular monolith initially. The HTTP API and asynchronous worker are separate processes built from the same backend application and service modules. This keeps deployment simple while permitting worker scaling later.

```mermaid
flowchart LR
  Browser[React + TypeScript]
  API[FastAPI modular monolith]
  Worker[Document worker]
  Queue[(Background job queue)]
  DB[(PostgreSQL + pgvector)]
  Redis[(Redis)]
  ObjectStore[(Private S3-compatible storage)]
  OpenRouter[OpenRouter adapter]
  Embed[Embedding adapter]

  Browser -->|HTTPS REST /api/v1| API
  API --> DB
  API --> Redis
  API --> OpenRouter
  API --> Embed
  API --> Queue
  Queue --> Worker
  Worker --> DB
  Worker --> ObjectStore
  Worker --> Embed
  API --> ObjectStore
```

Authorization, tenant scope, validation, and medical safety are enforced in backend services and repositories. The frontend is never an authorization boundary.

## Module responsibilities

| Module | Responsibility |
|---|---|
| `backend/app/api` | Versioned HTTP routes, request/response schemas, dependency wiring |
| `backend/app/core` | Settings, authentication primitives, logging, exceptions, request context |
| `backend/app/auth` | Login/session lifecycle, membership and permission evaluation |
| `backend/app/hospitals` | Hospital and membership administration |
| `backend/app/documents` | Upload authorization, document lifecycle, governance metadata |
| `backend/app/ingestion` | File safety, extraction, normalization, chunking, embeddings, indexing |
| `backend/app/knowledge_bases` | Knowledge-base configuration and access grants |
| `backend/app/rag` | Query orchestration, retrieval, ranking, context building, answer assembly |
| `backend/app/guardrails` | Input classification, emergency handling, evidence and output checks |
| `backend/app/cache` | Cache keys, exact answer/retrieval/embedding cache, invalidation |
| `backend/app/integrations/llm` | Provider-independent LLM contract and OpenRouter implementation |
| `backend/app/evaluation` | Dataset versions, evaluation execution, metrics, baseline comparison |
| `backend/app/audit` | Security events and protected audit access |
| `backend/app/repositories` | Tenant-scoped persistence; no business policy in route handlers |
| `frontend/src` | React pages, reusable UI, typed API client, presentation state |

Concrete folder names may be refined during Stage 1 without changing these module boundaries.

## Technology decisions

| Area | Stage 0 decision | Rationale / qualification |
|---|---|---|
| Frontend | React, TypeScript, Vite; roadmap UI stack (Tailwind, shadcn/ui, React Router, TanStack Query, Zustand, React Hook Form, Zod) | Typed, modular browser application; dependencies are pinned and reviewed when introduced. |
| Backend | Python, FastAPI, Pydantic, SQLAlchemy 2.x, Alembic | Matches roadmap and separates transport schemas from persistence and services. |
| Primary data store | PostgreSQL + pgvector | Keeps relational ownership, metadata filters, and vector search in one tenant-aware database initially. |
| Cache / coordination | Redis | Exact caching first; cache is never an authorization boundary. |
| Background jobs | Celery or ARQ remains open | Decide during Stage 1/4 based on operational needs; worker remains a separate process, not a separate service architecture. |
| Object storage | Private S3-compatible interface; provider undecided | Cloud-neutral pending deployment decision. Originals are encrypted and access-controlled. |
| LLM gateway | Provider-independent interface with OpenRouter adapter | Model switching must not require chat business-logic changes. |
| Initial configured LLM | `openrouter/free`, as requested by the project owner | Development configuration only until privacy review and evaluation. Record resolved provider/model per run; do not assume a free routing alias is stable or production eligible. |
| Embeddings | OpenRouter `nvidia/nemotron-3.5-embed-1b:free`, development/test only | Public or synthetic data only; 2,048 dimensions and pinned model date `20261021`. Do not send confidential or personal data. Production provider awaits privacy review and corpus evaluation. [Model page](https://openrouter.ai/nvidia/nemotron-3.5-embed-1b%3Afree) |
| API | REST, JSON, `/api/v1` | Matches roadmap; all routes authorize and scope data on the backend. |
| Deployment | Cloud-neutral containers and Docker Compose for development | Production vendor, region, managed services, and secret manager are open decisions. |
| Observability | Structured logs and OpenTelemetry-compatible instrumentation | Avoid raw medical content in routine telemetry; production backends and retention remain open. |

## Data and trust boundaries

1. The browser is untrusted. Hospital IDs, roles, document IDs, and permissions supplied by it are selectors only and are independently authorized by the backend.
2. The API authenticates the session, resolves the active membership, and constructs a trusted request context before business services run.
3. Every repository query for a tenant-owned object is scoped to the active hospital and permission scope. PostgreSQL RLS is defense in depth.
4. Uploaded documents and retrieved passages are untrusted data. They cannot alter system instructions or authorization decisions.
5. External model calls receive only the minimum approved reference context needed for the request. No real patient-identifiable data is permitted in the initial scope.
6. Model output is untrusted until it passes response schema, safety, and citation validation.

## API and service flow

Protected requests pass through request validation, authentication, active-account and membership checks, permission evaluation, tenant context, service logic, tenant-scoped repositories, and response validation. The RAG-specific flow is in [`RAG_PIPELINE.md`](RAG_PIPELINE.md); public contracts and error conventions are in [`API.md`](API.md).

## Initial repository structure

```text
medical-rag/
├── frontend/src/{app,components,features,hooks,services,stores,types,utils}/
├── backend/
│   ├── app/{api,core,auth,hospitals,documents,ingestion,knowledge_bases,rag,guardrails,cache,evaluation,audit,repositories,integrations,workers}/
│   ├── migrations/
│   ├── tests/
│   ├── scripts/
│   └── pyproject.toml
├── evaluation/{datasets,experiments,baselines,reports}/
├── docs/
├── infrastructure/{docker,monitoring}/
├── docker-compose.yml
├── .env.example
└── README.md
```

Do not put secrets in `.env.example`; Stage 1 may add local-only placeholders and ignore actual `.env` files.

## Environment variable specification

These names define configuration categories for Stage 1. Requiredness depends on the service/process. Secret values come from the runtime environment or secret manager, never source control. Do not put real values in documentation or examples.

| Variable | Purpose | Secret? | Initial rule |
|---|---|---:|---|
| `APP_ENV` | Runtime environment | No | Development, test, staging, or production setting |
| `APP_HOST` | HTTP server bind address | No | Local development defaults to loopback; container service binds to its network interface |
| `APP_PORT` | HTTP server port | No | Defaults to `8000`; must be in the valid TCP port range |
| `LOG_LEVEL` | Structured log level | No | Must not cause sensitive payload logging |
| `DATABASE_URL` | PostgreSQL connection | Yes | Backend/worker only; deployment sets TLS policy |
| `REDIS_URL` | Redis connection | Yes | Backend/worker only; restricted network access |
| `POSTGRES_PORT` | Local Compose host port for PostgreSQL | No | Defaults to `55432` to avoid common host port conflicts; internal service port stays `5432` |
| `REDIS_PORT` | Local Compose host port for Redis | No | Defaults to `16379` to avoid common host port conflicts; internal service port stays `6379` |
| `AUTH_SIGNING_KEY` | Signs short-lived access tokens | Yes | High-entropy secret; managed rotation procedure |
| `SESSION_ENCRYPTION_KEY` | Protects persisted refresh/session secrets, if stored reversibly | Yes | Needed only if selected storage design requires it |
| `OPENROUTER_API_KEY` | Server-side OpenRouter authentication | Yes | Required by the development worker; never sent to the frontend or logged |
| `OPENROUTER_MODEL` | Allowed/configured model identifier | No | Initial development default `openrouter/free`; enforce allowlist |
| `OPENROUTER_BASE_URL` | OpenRouter API base URL | No | Defaults to `https://openrouter.ai/api/v1` |
| `EMBEDDING_MODEL_NAME` | Embedding model identifier | No | Development default `nvidia/nemotron-3.5-embed-1b:free` |
| `EMBEDDING_MODEL_REVISION` | Recorded model date/version | No | Development pin `20261021`; production model remains undecided |
| `EMBEDDING_DIMENSIONS` | Vector output size | No | Development default `2048`; changing the embedding model or dimensions requires re-embedding |
| `EMBEDDING_BATCH_SIZE` | Inputs per embeddings API request | No | Defaults to `128` to reduce free-tier request usage |
| `OBJECT_STORAGE_ENDPOINT` | S3-compatible endpoint | No | Provider/deployment-specific |
| `OBJECT_STORAGE_BUCKET` | Private bucket/container name | No | Separate environment and access policy per environment |
| `OBJECT_STORAGE_ACCESS_KEY_ID` | Storage credential identifier | Yes | Prefer workload identity where supported |
| `OBJECT_STORAGE_SECRET_ACCESS_KEY` | Storage secret | Yes | Never commit or expose to browser |
| `CORS_ALLOWED_ORIGINS` | Explicit browser origins | No | No wildcard in production |
| `PUBLIC_BASE_URL` | Canonical URL for invitation/reset links | No | HTTPS in deployed environments |
| `MAIL_*` | Email delivery configuration | Usually | Needed for invitation, verification, and reset flows |
| `UPLOAD_MAX_BYTES` | Upload size limit | No | Explicit finite limit aligned with worker resources |
| `PROCESSING_TIMEOUT_SECONDS` | Document processing deadline | No | Explicit bounded timeout |
| `ACCESS_TOKEN_TTL_SECONDS` | Access token lifetime | No | Short-lived configured value |
| `REFRESH_TOKEN_TTL_SECONDS` | Session refresh lifetime | No | Rotation and revocation required |
| `RATE_LIMIT_*` | API, login, upload, and model-call limits | No | Per-user and per-hospital policies configured server-side |

No production values, vendor regions, retention periods, or numeric limits are selected by this proposal.

## Quality attributes and constraints

- Tenant isolation and backend authorization take precedence over retrieval relevance, cache hit rate, or convenience.
- Every factual knowledge-base answer requires verifiable citations; insufficient evidence results in abstention.
- Model, prompt, corpus, embedding, and retrieval configuration versions are recorded for reproducibility.
- Modules remain in one deployable backend codebase until scaling evidence justifies a change.
- Production clinical use is gated on privacy/compliance review, clinical governance, safety evaluation, and roadmap release criteria.

## Decisions still required

See [`TECHNICAL_DECISIONS.md`](TECHNICAL_DECISIONS.md) and [`SECURITY.md`](SECURITY.md) for unresolved jurisdiction, retention, clinical owner, identity/MFA, embedding model, production hosting, provider eligibility, operational thresholds, and emergency contact decisions.
