# Medical RAG — Implementation Status

**Project:** Medical RAG Platform  
**Roadmap:** [MEDICAL_RAG_DEVELOPMENT_ROADMAP.md](MEDICAL_RAG_DEVELOPMENT_ROADMAP.md)  
**Current Phase:** Stage 5 — Core RAG Pipeline (in progress)  
**Overall Status:** Stage 4 In Progress; Stage 5 In Progress

## Project Progress

| Stage | Description | Status |
|---|---|---|
| 0 | Architecture and Planning | Completed |
| 1 | Backend Foundation | Completed |
| 2 | Authentication and RBAC | Completed (owner-reported) |
| 3 | Frontend Foundation and UI/UX | Completed (owner-confirmed) |
| 4 | Document Management and Ingestion | In Progress (owner gates deferred) |
| 5 | Core RAG Pipeline | In Progress |
| 6 | Redis Cost Optimization | Not Started |
| 7 | Guardrails and Medical Safety | Not Started |
| 8 | OpenRouter Integration (LLM) | Not Started |
| 9 | Evaluation Framework | Not Started |
| 10 | Feedback and Improvement | Not Started |
| 11 | Audit and Monitoring | Not Started |
| 12 | Security and Deployment | Not Started |

## Stage 1 — Backend Foundation (Completed)

FastAPI application factory, environment-backed settings, async PostgreSQL and Redis lifecycle, Alembic baseline migration, structured request logging, safe API errors, request IDs, CORS, health/readiness endpoints, and local Docker configuration are implemented. The owner previously verified the isolated Compose readiness stack.

## Stage 2 — Authentication and RBAC (Completed)

Completion was initially owner-reported after applying the Stage 2 migration and passing **28 tests**. The current Compose suite has since been rerun in this workspace and passes **30 tests**, including PostgreSQL RLS integration, with one non-blocking Starlette/httpx deprecation warning.

Implemented backend capabilities include invite-only registration, login/logout, Argon2id password hashing, cookie-based access/refresh sessions, CSRF validation, token rotation and revocation, password reset, hospital memberships and permissions, hospital user/invitation administration, platform hospital operations, audit events, and tenant RLS. MFA remains deferred by owner decision (D-017).

## Stage 3 — Frontend Foundation and UI/UX (Completed)

### Implemented

- Strict TypeScript React app using Vite, Tailwind, React Router, TanStack Query, Zustand, React Hook Form, Zod, and Lucide.
- Responsive login, forgot-password, invitation acceptance, and password-reset pages using the existing cookie/CSRF model. No auth tokens are written to browser storage.
- Hospital workspace shell with membership permission-based navigation and validated `X-Hospital-ID` selection.
- Profile and session management, hospital user and invitation administration, and platform hospital listing/create/status operations connected to existing endpoints.
- Dashboard, chat, history, knowledge base, documents, hospital settings, analytics, and evaluation UI. Features without implemented backend services show explicit empty/unavailable states without fabricated clinical or analytics content or feature-data requests.
- Frontend component tests and Playwright desktop/tablet auth-screen checks.

### Acceptance

- [x] Install frontend dependencies and generate `frontend/package-lock.json`.
- [x] Pass `npm run build` (strict TypeScript and production build), `npm run lint`, and `npm test` (9 Stage 3 tests passed at that acceptance point).
- [x] Pass Playwright auth and responsive browser checks at desktop and tablet sizes (8 tests using installed Microsoft Edge).
- [x] Verify login and platform hospital creation against the running Compose API (owner confirmed login and hospital operations work after the CSRF cookie path fix).
- [x] Owner confirmed the Stage 3 UI and live checks are working, including the previously pending authentication and hospital workflows.

The desktop/tablet Playwright checks pass using the installed Microsoft Edge executable. Downloading Playwright's managed Chromium binary was unavailable in this workspace (default install location returned `EPERM`; browser download returned `EACCES`). Browser checks use mocked API responses; owner confirmed the live UI workflows work.

## Stage 4 — Document Management and Ingestion (In Progress)

### Implemented

- Added tenant-scoped knowledge base/grant/document/version/job/chunk models, migration `0004_documents`, hospital RLS, search index, and runtime permissions. Migration `0004_documents` applies on a fresh isolated PostgreSQL instance.
- Added permission-gated knowledge base creation/list/grants and document catalog, upload, immutable version, reprocessing, approval/rejection, approved source download, archive, archived listing, and two-step purge APIs. Access requires active membership, endpoint permission, and explicit KB grant; backend authorization remains authoritative.
- Added PDF/DOCX/TXT/Markdown signature and size checks, SHA-256 metadata, opaque private object keys, local filesystem storage, and S3-compatible storage with server-side encryption. Local learning mode can explicitly skip malware scanning for trusted public/synthetic files; the bypass is restricted to development/test and uploads are capped at 50 MiB.
- Added a durable database-queued worker with bounded extraction, page/heading metadata, structure-aware overlapping chunks, OpenRouter embedding adapter, index count/order checks, retry limits, stale-lease recovery, processing timeout, and safe error codes. Successful processing moves content to review; it never auto-approves.
- Configured development embeddings through OpenRouter `nvidia/nemotron-3.5-embed-1b:free`, pinned to model date `20261021` and 2,048 dimensions. Passage requests use `input_type=passage`; benchmark queries use `input_type=query`. The API key is backend-only, redacted, and omitted from logs.
- Restricted the free OpenRouter embedding provider to development/test. Its provider prohibits confidential or personal inputs and may log data for service improvement; it is for public/synthetic test inputs only. Production embeddings remain unconfigured pending privacy review.
- Removed local sentence-transformer, torch, and Hugging Face model-cache requirements from the document-worker image. The worker now makes paced batched embedding requests and does not download model weights.
- Added the responsive document workspace with library creation, filtering, governance metadata, multipart uploads, processing status/retry, version history/upload, separate approval permission, archive, and confirmed permanent purge. No mock clinical data is used.
- Added automated upload, approval, version/reprocess/archive/purge, scanner-response, benchmark metric, worker, and PostgreSQL tenant-isolation coverage.
- Added explicit local learning mode that skips ClamAV only when `ALLOW_UNSCANNED_UPLOADS=true` in development/test. Compose now bind-mounts uploads to ignored `var/private-objects`; maximum document size is 50 MiB. Production/staging reject the bypass setting.
- Purge now deletes source objects before committing database removal. Storage failures return HTTP 503 and roll back the database transaction; retry is safe after partial object deletion because the configured local and S3 delete operations are idempotent. A regression test covers failure after an object has already been deleted and successful retry.

### Automated verification

- [x] Apply migration `0004_documents` to an isolated PostgreSQL database and verify the runtime role and tenant RLS behavior.
- [x] Backend full suite against isolated PostgreSQL: **50 passed**, including auth RLS, document isolation, worker chunk persistence, scanner protocol, and S3 adapter checks.
- [x] Current workspace backend suite: **46 passed, 4 PostgreSQL integration tests skipped** because `MEDICAL_RAG_TEST_DATABASE_URL` is not configured. This run includes the purge failure/rollback/retry regression; it did not connect to the default database.
- [x] Ruff check and format pass; frontend strict production build and lint pass; frontend **11 component tests pass**; Compose configuration validates.
- [x] Learning scanner policy, upload limit, configuration, and API factory checks: **37 focused tests passed**; Ruff check/format and Compose configuration pass.
- [x] Playwright desktop/tablet auth and responsive checks completed (8 Stage 3 checks); Stage 4 document upload and tablet-responsive flow adds 2 checks (10 total).
- [x] Removed local embedding weights and PyTorch/CUDA dependencies from the document-worker image; embeddings now use the paced OpenRouter API for public/synthetic development content. Refreshed image built and smoke-checked; `torch` and `sentence_transformers` are absent while `fitz`, `docx`, and `httpx` are present.
- [x] Evaluated OpenRouter embeddings against the public BEIR SciFact test split: 300 claims, 5,183 candidate papers, 339 qrels; one live smoke request plus batched run (45 requests total). `nvidia/nemotron-3.5-embed-1b:free` returned 2,048-dimensional vectors. MRR **0.727894**, Recall@1 **0.611611**, Recall@3 **0.767389**; keyword baseline MRR **0.445323**, Recall@1 **0.352500**, Recall@3 **0.470278**. Aggregate report and corpus are stored under `D:\medical-rag-cache\scifact`; no query or document text is committed.

### Remaining Stage 4 release gates

- [x] Run the selected OpenRouter development embedding model and keyword baseline against public SciFact test data with expert-annotated relevance judgments. This is a general scientific retrieval check, not a hospital-guideline or clinical relevance evaluation.
- [x] Pin development model identifier/date/dimensions to `nvidia/nemotron-3.5-embed-1b:free` / `20261021` / `2048`. A production model remains unselected pending privacy review and an owner-approved hospital-domain evaluation.
- [ ] **Deferred by owner while learning Stage 5:** verify local/private storage, external-provider data handling, request/resource limits, and hospital permissions in the intended environment. Do not send confidential or personal data to the free endpoint.
- [ ] **Deferred by owner:** ClamAV deployment verification. Keep the service opt-in. The local learning-only scanner bypass is restricted to development/test and should be used only with trusted public/synthetic documents.

These Stage 4 checks remain deployment/release gates and are not represented as passed. The owner explicitly deferred them and authorized Stage 5 learning development to proceed.

## Stage 5 — Core RAG Pipeline (In Progress)

- Implemented dense pgvector and PostgreSQL full-text retrieval with reciprocal rank fusion. Candidate queries filter by hospital, explicit membership-to-KB grant, active KB, ready document, current approved version, and effective/expiry dates.
- Added preflight KB authorization before sending the query embedding to OpenRouter, server-side citation resolution against only the retrieved chunk set, bounded context assembly, and weak-evidence abstention.
- Added a stateless authenticated `POST /api/v1/chat` and a permission-gated frontend chat page. No conversation history or answer cache is created.
- Added a development/test-only OpenRouter structured generation adapter. This learning path is for public/synthetic material only; do not send confidential or personal data to the free provider.
- Added heuristic emergency, patient-specific, and prompt-injection screening. Emergency and patient-specific requests bypass query embedding and generation; this ruleset is a development guard, not a clinically validated safety classifier.
- Added a PostgreSQL integration test for actual pgvector + full-text fusion and exclusion of approved chunks from an ungranted KB.
- Extended the SciFact benchmark to report an RRF hybrid approximation alongside dense and lexical baselines. The lexical ranker is keyword overlap, not PostgreSQL full-text scoring; the benchmark labels that limitation.
- Current workspace checks after these additions: **80 backend tests passed; 5 PostgreSQL integration tests skipped** because `MEDICAL_RAG_TEST_DATABASE_URL` is not configured in this shell. Ruff check and format pass. The owner previously reported 70/70 against isolated PostgreSQL before these latest additions.
- The new PostgreSQL retrieval test still needs to run with the owner's isolated test database. The updated SciFact benchmark was attempted but OpenRouter returned a rate-limit error before producing a report; retry it after provider quota resets. Independently validate safety/output checks. Conversation history, caching, reranking, and streaming are not implemented.

## Test Summary

| Suite | Result |
|---|---|
| Backend local | 28 tests passed; 2 PostgreSQL-only tests skipped without a configured test database |
| Backend Compose | 30 tests passed, including PostgreSQL RLS integration; one non-blocking Starlette/httpx deprecation warning |
| Current workspace backend | 46 passed, 4 PostgreSQL integration tests skipped; Ruff check and format passed; included the purge failure/rollback/retry regression |
| Stage 4 follow-up | Backend **57 passed, 4 PostgreSQL integration tests skipped** without a configured isolated test database; Ruff check and format pass; Compose config validates; refreshed worker image builds without Torch/CUDA and smoke-check passes; SciFact OpenRouter benchmark completed (45 requests). |
| Stage 5 current workspace | **80 passed, 5 PostgreSQL-only skipped** without `MEDICAL_RAG_TEST_DATABASE_URL`; Ruff check and format pass. Updated SciFact hybrid benchmark attempt was rate-limited by OpenRouter and produced no report. |
| Stage 3 frontend | Strict build/lint passed; 9 Stage 3 component tests and 8 desktop/tablet Playwright checks passed; owner confirms live workflows are working |
| Stage 4 document management | Backend 50 passed against isolated PostgreSQL; Ruff check/format passed; frontend 11 tests and 10 Playwright checks, lint and strict build passed; Compose configuration passed. OpenRouter development benchmark/model pinning is complete; owner environment verification remains pending |

## Known Issues and Technical Debt

| Item | Severity | Status |
|---|---|---|
| Starlette/httpx deprecation warning in Stage 2 test run | Low | Non-blocking; recorded for maintenance |
| Anonymous auth audit inserts used `RETURNING occurred_at`, hidden by the intentional audit SELECT policy | Medium | Fixed by supplying the UTC timestamp explicitly; PostgreSQL RLS regression tests pass |
| Session creation could insert a refresh token before its parent session | High | Fixed by flushing the session row first; regression test and Compose suite pass |
| CSRF cookie path prevented frontend pages from reading the token for protected mutations | High | Fixed by moving the CSRF cookie to `/` and migrating existing sessions on `/auth/me`; regression test and owner live verification pass |
| Playwright managed Chromium download returns `EACCES` (default install path also returns `EPERM`) | Low | Browser checks pass using installed Edge with `PLAYWRIGHT_CHROMIUM_EXECUTABLE`; live API check remains |

## Next Steps

Continue Stage 5 by running the added database-backed retrieval test against the isolated migrated database, retrying the public SciFact hybrid benchmark after the OpenRouter quota resets, and independently validating heuristic safety/output controls. Stage 4 remains in progress; owner-directed deployment/storage/provider/permissions checks and ClamAV verification are deferred, not passed.
