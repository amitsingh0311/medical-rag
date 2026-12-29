# Medical RAG — Implementation Status

**Project:** Medical RAG Platform  
**Roadmap:** [MEDICAL_RAG_DEVELOPMENT_ROADMAP.md](MEDICAL_RAG_DEVELOPMENT_ROADMAP.md)  
**Current implementation phase** - Phase 18, local short notice retrieval enabled in this workspace.

- [Method and results](docs/NOTICE_RETRIEVAL.md) and [raw counts](docs/NOTICE_EVALUATION.json). The selected line indexing and scoped 0.35 floor improved synthetic task success from 20/36 to 30/36. All 12 unsupported cases reached the reader, which abstained on each. Six paraphrases remain unresolved.
- Original visitor policy regression improved from 6/8 to 8/8 with freshly generated vectors. Old documents were not reindexed. The API and worker both use local QA mode and retain 0.50 for ordinary retrieval.
- 222 backend tests passed with disposable PostgreSQL and Redis. One isolated ClamAV test skipped. Ruff checks passed. All five Compose services healthy. No OpenRouter inference.

## Local credential hardening

- Fresh installs use the [environment initializer](backend/scripts/init_local_env.py) and blank template fields. Compose rejects missing credentials. Existing installations need matching credentials for both PostgreSQL roles. See [setup](README.md#run-the-backend).
- Verified both role rotations, invalidation of the old signing key, and session revocation on the development stack. The offline backend suite passed 225 tests with the isolated scanner check skipped.

## Phase 17, local QA enabled in this workspace. OpenRouter generation remains unverified.

- [Answer reliability](docs/ANSWER_RELIABILITY.md) documents server-side statement mapping, safe diagnostics and the optional local extractive reader. The free endpoint returned HTTP 400 without confirmed usage. Live requests stopped after one attempt.
- Local service checks passed 6 of 8 synthetic questions. Two relevant passages fell below the cosine gate. No threshold changes. The backend suite passed 214 tests with one isolated ClamAV test skipped. Docker verified local inference and healthy services.

## Phase 16, generation budgets active and live answer validation incomplete

- [Generation budgets](docs/GENERATION_BUDGETS.md) use migration 0009, shared UTC daily and monthly admission checks and hospital-scoped usage per membership. The operational dashboard requires hospital settings permission.
- One synthetic completion on the free route reported 503 tokens and failed structured validation. No retry. The isolated test ledger was discarded. Live citation success remains open.
- 203 backend tests passed on isolated PostgreSQL and Redis, one ClamAV test skipped. The mocked provider test covered local retrieval, citation verification, accounting for unusable completions and blocking before HTTP. Frontend build, 12 unit tests and two dashboard browser checks passed.

## Phase 15, local embedding and worker reliability

- [Local MiniLM](docs/LOCAL_EMBEDDINGS.md) provides 384-dimensional embeddings in the worker and API. The previous free 1B model was absent from the catalog. One free 8B probe returned HTTP 400. No live generation test or bulk reindex was performed.
- The worker health check tracks polling and job deadlines separately from API readiness. No existing document was approved or automatically retried.
- [Local benchmark](docs/LOCAL_EMBEDDING_RESULTS.json) on 42 answerable synthetic holdout questions measured Recall@3 of 83.33% for MiniLM, 83.33% for keyword overlap and 85.71% for approximate hybrid fusion. Generation and clinical validation remain open.

**Overall status** - Development and synthetic testing. Live calibration, clinical review and deployment checks remain open.

- Verified 200 backend tests on disposable PostgreSQL and Redis, including real local encoding and persistence of four chunks for review. One isolated ClamAV test skipped. Ruff lint and formatting passed.

## Project Progress

| Stage | Description | Status |
|---|---|---|
| 0 | Architecture and Planning | Completed |
| 1 | Backend Foundation | Completed |
| 2 | Authentication and RBAC | Completed (owner-reported) |
| 3 | Frontend Foundation and UI/UX | Completed (owner-confirmed) |
| 4 | Document Management and Ingestion | In Progress (owner gates deferred) |
| 5 | Core RAG Pipeline | In Progress |
| 6 | Redis Cost Optimization | Optional shared exact reuse, cost estimates and benchmarks implemented. Semantic reuse disabled |
| 7 | Guardrails and Medical Safety | Development safeguards implemented, independent validation pending |
| 8 | OpenRouter Integration (LLM) | Development adapters implemented, provider availability pending |
| 9 | Evaluation Framework | Offline benchmark implemented, live validation pending |
| 10 | Feedback and Improvement | Implemented and tested on synthetic fixtures |
| 11 | Audit and Monitoring | Local hospital dashboard and tracing implemented, centralized monitoring pending |
| 12 | Security and Deployment | Local regression checks passed. Independent review and deployment gates remain open |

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
- Fixed document upload ordering: initial and subsequent document versions are flushed before their processing jobs are inserted, avoiding PostgreSQL foreign-key failures. The upload regression test now verifies queued jobs link to persisted versions in both paths.

### Automated verification

- [x] Apply migration `0004_documents` to an isolated PostgreSQL database and verify the runtime role and tenant RLS behavior.
- [x] Backend full suite against isolated PostgreSQL: **50 passed**, including auth RLS, document isolation, worker chunk persistence, scanner protocol, and S3 adapter checks.
- [x] Current workspace backend suite: **46 passed, 4 PostgreSQL integration tests skipped** because `MEDICAL_RAG_TEST_DATABASE_URL` is not configured. This run includes the purge failure/rollback/retry regression; it did not connect to the default database.
- [x] Upload foreign-key regression: focused API workflow test passed; current backend suite **80 passed, 5 PostgreSQL integration tests skipped** without `MEDICAL_RAG_TEST_DATABASE_URL`.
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

## Phase 5A - RAG correctness

- Added per-passage cosine and RRF checks, model/revision/dimension filtering, whole-chunk packing and explicit generator abstention. The public chat schema is unchanged.
- Preserved DOCX top-level table order and empty column positions. Extended development screening for identifiers, Unicode apostrophes and a narrow reference-query case.
- [Implementation and concepts](docs/RAG_IMPLEMENTATION.md) covers configuration, data flow, limitations and evaluation.
- Full suite on disposable PostgreSQL 17 with pgvector and migrations through 0005 passed all 96 tests, including five database tests. One pytest cache write warning. Ruff lint, format and Compose configuration passed. No live provider evaluation or new migration in Phase 5A.
- The 0.5 cosine floor is provisional. Screening remains heuristic and citations verify provenance only.

## Phase 5B - Synthetic evaluation baseline

- [Evaluation guide](docs/EVALUATION.md) and [aggregate results](docs/RAG_BASELINE.json) cover 144 synthetic cases across three cutoffs, with PostgreSQL ranking and deterministic offline adapters. Dense ties now use chunk ID. No schema changes.
- At 0.5, held-out Recall@5 was 82.5%, context recall 60%, false answers 0/16 and false abstentions 16/40. All four routing controls passed per cutoff. The offline scores cannot calibrate OpenRouter.
- 101 backend tests passed against fresh PostgreSQL 17 with pgvector, including the benchmark regression. Ruff lint and format passed. Live adapter path and clinician-reviewed data remain unverified.

## Phase 5C - Structured document processing

- Implemented section paths, sentence-aware estimated token budgets, DOCX and Markdown row packing, paired parent context, version-local embedding reuse and per-child character integrity diagnostics. The HTTP contract is unchanged.
- [Migration 0006](backend/migrations/versions/0006_chunk_context.py) adds nullable parent_content, token_count and text_quality to document_chunks. Upgrade, downgrade and re-upgrade passed on disposable PostgreSQL 17 with pgvector. No working database was migrated or reindexed.
- [Chunking comparison](docs/EVALUATION.md#phase-5c-chunking-comparison) selected 800 estimated tokens with up to 80 overlap. Complete table hits increased from 98 to 240 of 240 on synthetic exact matching. No live model evaluation.
- Full backend suite passed all 107 tests, including worker persistence, duplicate embedding reuse, hybrid retrieval and RLS. Ruff checks and formatting passed.

## Phase 5D - Advanced hybrid retrieval

- Added a configurable query planner, bounded PostgreSQL keyword alternatives, abbreviation and reference-specific synonyms, weighted identifier fusion and adaptive candidate limits. The original strategy remains available via RAG_ADVANCED_RETRIEVAL=false. No API or database migration changes.
- [Comparison](docs/EVALUATION.md#phase-5d-hybrid-retrieval) covered 1,152 offline turns and 13 tied-vector terminology queries per strategy. Top-1 terminology matches rose from 3 to 13. The broader synthetic aggregate quality scores were unchanged. The 0.5 floor remains provisional. No live provider or clinical validation.
- 111 backend tests passed on fresh PostgreSQL 17 with pgvector. Ruff lint, format and Compose configuration passed.

## Phase 5E - Optional reranking and context budgets

- Added a bounded local CPU cross-encoder, optional minimum logit, original-shortlist fallback, whitespace-aware version-scoped deduplication and an estimated passage token limit. No public schema or database changes.
- [Measured comparison](docs/EVALUATION.md#phase-5e-reranking) ran 1,296 synthetic turns with PostgreSQL and real local MiniLM scoring. At 0.5, all configurations recovered 24/40 exact room sets with zero unsupported answers. Reranking added latency and remains disabled by default.
- 119 backend tests passed on a disposable pgvector database. Ruff lint and format, default and optional Compose configuration validated. Optional Docker image was not built. The weights are local and Git-ignored. No live OpenRouter or clinical validation.

## Phase 5F - Extractive grounding

- Added structured claim selection, exact statement matching, numeric and unit integrity checks, limited conflict heuristics, whole-answer abstention and numbered links to source cards. The public chat response adds claims. No database changes.
- [Verification](docs/EVALUATION.md#phase-5f-extractive-grounding) passed 21 synthetic grounding cases and 144 offline PostgreSQL regression turns. All 60 returned quotes matched the cited synthetic passages. The check does not prove relevance, completeness or clinical correctness.
- Backend 130 passed on disposable PostgreSQL. Frontend lint, strict build, 11 unit/component tests and two focused desktop/tablet browser checks passed. OpenRouter schema compatibility and live answer quality remain unverified.

## Phase 6 - Medical safety (roadmap Stage 7)

- Added local privacy, emergency, injection and direct-advice checks across question routing, ingestion, provider adapters, retrieval and output. Tightened locale validation and added a prominent frontend emergency alert. No schema migration. Caching remains deferred.
- [Safety evaluation](docs/EVALUATION.md#phase-6-safety-regression) matched all 80 synthetic cases. The worker rejected a flagged source without embedding. All 157 backend tests passed on temporary PostgreSQL with pgvector. Frontend 12 tests, strict build, lint and backend Ruff checks passed. Vite emitted nonblocking dependency annotation warnings.
- Public or synthetic development use only. Pattern matching can miss personal data, unsafe advice and emergencies. Live provider and independent clinical verification remain pending.

## Phase 7 - Conversational RAG

- Added [opt-in saved conversations](docs/RAG_IMPLEMENTATION.md#6-conversational-retrieval), owner and hospital RLS, fresh source checks, follow-up expansion, history and deletion. Screened questions and excerpt locations are stored only for answered turns. The default retention is seven days from creation with owner-triggered cleanup. No scheduled physical purge for inactive accounts.
- Migration 0007 and role provisioning are required. Upgrade, downgrade and re-upgrade passed on a disposable PostgreSQL 17 pgvector instance. No working database was changed.
- All 160 backend tests passed, including actor and hospital isolation, expiry, grant revocation, no-store, deletion and CSRF. Frontend 12 tests and four focused mocked desktop/tablet checks passed. Strict build, lint, Ruff formatting and Compose config passed with nonblocking Vite dependency warnings.
- Follow-ups use bounded English rules. No live model or clinical validation. Prior questions can reach the external provider when continuing a thread.

## Phase 8 - Chat and source inspection

- Added expandable evidence, copy with references, saved question search, retrieval progress and [source previews](docs/RAG_IMPLEMENTATION.md#inspecting-the-evidence). Original downloads now require a current eligible version. No schema changes.
- 160 backend tests passed on disposable PostgreSQL with pgvector, including expiry and grant revocation. Ruff checks passed. All 12 frontend tests and four desktop/tablet browser checks passed. Browser tests used mocked HTTP and a real synthetic PDF.
- Search scans owned threads and revalidates matches individually. Measure latency before increasing retention. PDF highlighting depends on extractable text. No live provider or clinical validation.

## Phase 9 - Offline evaluation framework

- [Evaluation guide](docs/EVALUATION.md#phase-9-offline-comparison) and [split results](docs/EVALUATION_V2.json) cover 151 synthetic questions across two retrieval plans and three cosine cutoffs. Added expected document and passage labels, support and relevance measures, citation checks, a filterable local HTML dashboard and an optional regression exit code.
- At 0.5 both plans scored 42/60 held-out tasks, including 24/42 exact room answers and 18/18 correct abstentions. Recall@5 was 83.33%. All four routing controls passed per run. No production retrieval settings changed.
- 164 backend tests passed with disposable PostgreSQL 17 and pgvector. All six runs passed comparison checks. Ruff lint and format passed. Verified dashboard tables, category filtering, empty results and reset in Edge.
- Remaining work includes clinical review, conflicting evidence, live model and prompt comparisons, costs and a permission-controlled in-app dashboard with historical trends. The current dashboard is a generated local file.

## Phase 9F - Multi-source coverage and quality calibration

- Updated the generation prompt and added explicit multi-code coverage verification for current and saved answers. Extended matching-template conflict detection to alphanumeric location codes.
- [Offline experiment](docs/EVALUATION.md#phase-9f-quality-experiment) ran 906 synthetic questions across six cutoffs. The room-specific selector at 0.3 passed 52/60 held-out tasks versus 42/60 with first-passage extraction at 0.5. The application still uses its original model and threshold. All eight held-out paraphrases remain unresolved.
- The free 1B endpoint returned 404 and the free 8B provider reported degraded service. Live embedding and model validation remain open. No application index or working database changes.
- 171 backend tests passed on disposable PostgreSQL 17 with pgvector. Ruff lint and format passed.

## Phase 10 - Exact caching and cost visibility

- Added [detailed evaluation walkthrough](docs/HOW_WE_EVALUATE_RAG.md) with the measured baseline, tuning sweep, raw examples, denominators and reproducible calculations. Verified the example against both saved JSON reports.
- Added opt-in [Redis caching](docs/RAG_IMPLEMENTATION.md#8-phase-10-exact-cache-and-provider-usage) for reviewed generic questions. Hospital and membership scoped, process-local signing keys, fresh retrieval and verification, bounded TTL, history excluded. Provider usage and cache events use numeric metadata. Connection retries are limited to one.
- Semantic reuse remains disabled. At cosine 1.0, 16/18 proposed reuses were wrong with the binary fixture vectors. Live billing, eviction monitoring and production latency remain unmeasured.
- 175 tests passed using disposable Redis and pgvector. Ruff checks, Compose config and dashboard calculation snippet passed. No application database changes.

## Phase 11 - Feedback and continuous improvement (roadmap Stage 10)

- [Feedback guide](docs/FEEDBACK_AND_CONTINUOUS_IMPROVEMENT.md) covers signed submissions, optional comments, weekly metrics, reviewer decisions, approved synthetic cases and the offline response scorer. Ratings do not automatically become ground truth.
- Migration 0008 adds feedback.review for hospital administrators and hospital-scoped database policies. Upgrade, downgrade and re-upgrade passed on a disposable database. Apply the migration and refresh runtime grants on deployment. No working database changes.
- 179 backend tests passed against disposable PostgreSQL and Redis. All 12 frontend tests and six focused desktop/tablet checks with mocked HTTP passed. TypeScript build, lint, Ruff checks and formatting passed. Vite emitted nonblocking dependency warnings.
- Feedback persists separately from chat. No automated feedback purge. Repeated complaints measure recurring categories, not verified repeated failures. No live clinical or provider evaluation was performed.

## Phase 12 - Monitoring and observability (roadmap Stage 11)

- [Operations guide](docs/MONITORING_AND_OBSERVABILITY.md) covers the admin-only Usage analytics page, trace IDs, RAG stage and cache metrics, provider failures, token and cost reporting coverage, dependency probes, job timing and hospital audit aggregates.
- Measurements are local to each API process for up to one hour and 10,000 samples. No schema change. Centralized retention, alerting, live billing reconciliation and production validation remain outstanding.
- 182 backend tests passed with disposable PostgreSQL and Redis. After expanding the cache trace assertions, 39 focused tests passed. All 12 frontend tests, 18 desktop/tablet mocked browser tests, frontend build, lint and Ruff checks passed. Nonblocking Vite dependency warnings remain.

## Phase 13 - Local security and medical safety validation

- [Validation guide](docs/SECURITY_AND_MEDICAL_SAFETY.md) and [aggregate results](docs/PHASE_13_RESULTS.json) record 194 backend tests passed with zero skips on disposable PostgreSQL, Redis and ClamAV. Ruff lint and format passed. All 80 synthetic screening decisions and 21 grounding decisions matched expectations.
- Corrected ClamAV reply framing and verified a real clean scan. Strengthened privacy headers, request ID handling, preview screening and cache allowlist validation. The local development scan bypass remains enabled. The temporary scanner was removed.
- In the real Redis fixture ten repeats used one call per adapter. Expired evidence and revoked access caused refusal. The local chat cache allowlist is empty. No live cost or clinical claims.
- Production remains blocked on supported models, independent review, privacy, deployment controls and clinical sign-off. No working database or local environment settings were changed.

## Phase 10B - Advanced Redis and cost optimization

- [Guide](docs/REDIS_AND_COST_OPTIMIZATION.md), [cache timings](docs/REDIS_BENCHMARK.json) and [semantic comparison](docs/SEMANTIC_CACHE_RESULTS.json). Exact reuse can span workers using a dedicated secret. Added historical usage estimates to the hospital dashboard, operator-only Redis memory and eviction counters, output limits and generation throttling after HTTP 429.
- Controlled test only. Two service instances, 300 synthetic requests and equal claims and citations. Shared reuse avoided 90% of calls in this high-repeat fixture. With 25 ms simulated delay per adapter, mean time fell from 76.16 to 21.96 ms. Without delay it increased from 14.86 to 20.18 ms. No live financial savings claimed.
- MiniLM proposed nine wrong matches out of eleven at 0.90. Semantic answer reuse stays off. The local allowlist remains empty. No working data, provider configuration or index changed.
- 197 backend tests passed with disposable PostgreSQL, Redis and ClamAV. 12 frontend tests and 18 mocked browser checks passed. Strict build, lint, Ruff checks and Compose validation passed with nonblocking dependency warnings. Production release gates remain open.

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

Follow up with model-specific calibration on reviewed cases, retrying the public SciFact hybrid benchmark after the OpenRouter quota resets, and independently validating heuristic safety/output controls. Stage 4 remains in progress; owner-directed deployment/storage/provider/permissions checks and ClamAV verification are deferred, not passed.
