# Medical RAG Implementation Checklist

This sequence follows the roadmap. Stage 0 and Stage 1 are complete. Live migration and combined PostgreSQL/Redis readiness have been verified against the isolated Compose stack. Do not begin Stage 2 without project owner approval.

## Stage 0 â€” Architecture and Planning

- [x] Read roadmap, implementation status, agent instructions, and README.
- [x] Inspect current repository; confirm application code is not present.
- [x] Document modular architecture, data boundaries, proposed stack, and configuration categories.
- [x] Document database entities, tenant constraints, and ER diagram.
- [x] Document roles, authentication, privacy, threat controls, and open security requirements.
- [x] Document ingestion/RAG/caching/model abstraction/safety design.
- [x] Document API routes, contracts, and error conventions.
- [x] Document evaluation design and acceptance gates.
- [x] Record technical decisions, risks, and owner decisions still needed.
- [x] Define initial local embedding baseline and biomedical comparison candidate; leave production selection gated on corpus evaluation.
- [x] Project owner approved proceeding to Stage 1; Stage 0 design package is accepted for implementation.
- [x] Stage 0 accepted; record Stage 0 as complete in implementation status.

## Stage 1 â€” Backend Foundation

- [x] Create typed FastAPI modular application and Pydantic Settings configuration.
- [x] Configure async SQLAlchemy, PostgreSQL URL settings, Alembic, and the pgvector baseline migration.
- [x] Run the baseline pgvector migration against the isolated Compose PostgreSQL.
- [ ] Add tenant ownership constraints and RLS in the Stage 2/4 migrations alongside their first tenant-owned tables.
- [x] Configure Redis lifecycle, structured safe errors, request IDs, and validation.
- [x] Verify Redis connectivity against the available live Redis service.
- [x] Add `/api/v1`, health/readiness endpoints, restrictive CORS, and development Docker support.
- [x] Add and run focused backend unit/API contract tests.
- [x] Verify live PostgreSQL/Redis migration and readiness against the isolated Compose stack (manual smoke check).
- [x] Update README/status with verified behavior only.

## Stage 2 â€” Authentication and RBAC

- [ ] Implement invitation, email verification, Argon2id password handling, login/logout, refresh rotation/revocation, reset, suspension, and session management.
- [ ] Implement server-side role/permission checks for all protected endpoints and hospital membership scoping.
- [ ] Add audit events and security tests for anonymous access, role misuse, cross-tenant IDs, suspended sessions, and refresh-token reuse.
- [ ] Decide/implement MFA and identity provider policy before production.

## Stage 3 â€” Frontend Foundation and UI/UX

- [x] Build responsive app shell, routing, typed API services, design tokens, and accessible reusable components.
- [x] Implement roadmap pages with loading, error, empty, and permission-aware states.
- [ ] Add chat citation/safety rendering with Stage 5 RAG integration.
- [x] Verify desktop/tablet layouts and keyboard/accessibility behavior; owner confirmed live Stage 3 flows.

## Roadmap Phase â€” User and Hospital Management

This roadmap execution phase follows the frontend foundation and precedes document management.

- [x] Implement hospital and membership administration with scoped permissions in the Stage 3 frontend and Stage 2 APIs.

## Stage 4 â€” Document Management and Ingestion

- [x] Add initial KB/document permissions, upload validation, local private object storage, fail-closed malware scanner adapter, and governance/version/job schema.
- [x] Add governance/version lifecycle APIs for version uploads, reprocessing, approval/rejection, authorized download, archive, and confirmed permanent purge.
- [x] Add asynchronous PDF/DOCX/TXT/Markdown extraction, structure-aware chunking, development-only OpenRouter embedding adapter, index validation, retry/status, timeouts, and safe errors.
- [x] Benchmark the owner-selected OpenRouter development embedding model against the keyword baseline on public BEIR SciFact test data; record its model ID and vector dimensions. Production provider/model selection and hospital-domain evaluation remain pending privacy review.
- [x] Verify cross-hospital row/chunk isolation and blocked cross-tenant chunk writes using the runtime PostgreSQL role.
- [ ] **Deferred by owner:** verify storage/provider/resource/permission choices in the intended environment and ClamAV deployment; keep these as Stage 4 deployment acceptance gates.

## Stage 5 â€” Core RAG Pipeline

- [x] Begin Stage 5 with authorized dense/full-text retrieval, metadata eligibility filters, reciprocal rank fusion, and server-resolved citation primitives.
- [x] Add authenticated one-turn chat API and frontend with explicit KB selectors and no persisted conversation history.
- [x] Add pre-embedding KB grant validation, bounded context, structured generation, citation resolution, and weak-evidence abstention.
- [x] Add development-only screening for emergency, patient-specific, and prompt-injection patterns; test that these paths avoid external adapters.
- [ ] Run the added PostgreSQL hybrid retrieval integration test and current integration suite against the isolated migrated database.
- [ ] Run the updated SciFact RRF benchmark after OpenRouter quota resets; the report labels keyword overlap as a full-text approximation.
- [ ] Independently validate safety/output controls; the current heuristic screening is not clinically validated.

## Stage 6 â€” Redis Exact Caching

- [ ] Implement canonical versioned cache keys and exact cache service after authz.
- [ ] Implement document/permission/config/model invalidation; retain safe fallback when Redis is unavailable.
- [ ] Prove cross-user/hospital isolation and stale answer prevention; measure effectiveness.
- [ ] Consider semantic cache only after exact cache quality review and explicit approval.

## Stage 7 â€” Guardrails and Medical Safety

- [ ] Implement independent input/output guardrail services, emergency path, unsupported/patient-specific abstention, and privacy checks.
- [ ] Validate citations and evidence sufficiency; test emergency, harmful request, injection, and unsafe output scenarios.
- [ ] Configure emergency contact data only after local verification and clinical review.

## Stage 8 â€” OpenRouter Integration and Cost Controls

- [ ] Implement provider-independent LLM contract and OpenRouter adapter with model allowlist, timeout, bounded retries, structured parsing, usage and cost tracking.
- [ ] Keep key server-side; define per-user/hospital budgets and graceful provider failure behavior.
- [ ] Complete provider/model privacy review before sensitive production context is sent externally.

## Stage 9 â€” Evaluation Framework

- [ ] Build a clinically reviewed, versioned 100â€“200 question baseline dataset without patient-identifiable data.
- [ ] Evaluate retrieval, generation, citations, safety, abstention, cache, latency, and cost independently.
- [ ] Record complete run versions; support per-case failure inspection and baseline comparison.
- [ ] Agree numeric release thresholds with qualified clinical/product owners; prevent safety regression release.

## Stage 10 â€” Feedback and Continuous Improvement

- [ ] Capture categorized feedback with model/prompt/retrieval provenance and permission scope.
- [ ] Add reviewer queue; convert reviewed failures into regression cases.
- [ ] Do not treat unreviewed feedback as ground truth or auto-train/deploy from feedback.

## Stage 11 â€” Audit, Monitoring, and Observability

- [ ] Instrument app, worker, database, Redis, RAG, cache, model, cost, and abstention metrics.
- [ ] Protect audit access, minimize clinical content, define retention, and alert on security/safety events.
- [ ] Verify backup, restore, incident response, and data deletion workflows.

## Stage 12 â€” Security Testing and Controlled Deployment

- [ ] Run roadmap security, tenant isolation, file safety, cache, API abuse, and dependency checks.
- [ ] Run performance/failure testing for concurrent usage, uploads, provider/Redis/database failures, and worker recovery.
- [ ] Establish separate environments, private storage, HTTPS, secrets, CI/CD, migrations, monitoring, disaster recovery, and incident response.
- [ ] Release only after privacy, clinical, citation, evaluation, security, backup, and monitoring gates are approved.

