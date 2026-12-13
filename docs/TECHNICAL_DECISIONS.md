# Technical Decisions and Open Questions

**Status:** Stage 0 architecture accepted. Stage 2 security choices below were selected by the project owner where indicated; other deployment decisions remain open.

## Recorded decisions

| ID | Decision | Basis / consequence |
|---|---|---|
| D-001 | Modular monolith initially; scale workers as separate processes from the same backend codebase. | Roadmap architecture; avoid premature service boundaries. |
| D-002 | React + TypeScript frontend; Python + FastAPI backend. | Roadmap stack and development rules. |
| D-003 | PostgreSQL + pgvector as the initial relational/vector store. | Roadmap recommendation; retrieval remains abstract enough for a future vector store. |
| D-004 | Redis for sessions/coordination and exact caching first; semantic caching is deferred. | Roadmap safety/cost ordering. |
| D-005 | OpenRouter behind a provider-independent LLM interface. | Roadmap; model switching must not require chat business-logic changes. |
| D-006 | `openrouter/free` is the requested initial model configuration. | User-selected; development configuration only until provider/model privacy review and evaluation. Resolved model identity must be recorded for reproducibility. |
| D-007 | Cloud-neutral deployment design; provider selection will be made later. | User-selected; use containers and S3-compatible object storage abstraction. |
| D-008 | Initial data scope is approved knowledge documents only; patient records and identifying details are excluded. | User-selected; real-world clinical workflows require a separate governance/privacy decision. |
| D-009 | REST JSON API under `/api/v1`. | Roadmap. |
| D-010 | Backend derives hospital context; tenant filters are enforced in services/repositories and reinforced with RLS. | Roadmap security requirements. |
| D-011 | Initial formats are PDF, DOCX, TXT, and Markdown; scanned PDF OCR and other formats are future scope. | Roadmap. |
| D-012 | Use `nvidia/nemotron-3.5-embed-1b:free` through OpenRouter for development with public or synthetic content only; pin the development revision to `20261021` and native vector size to 2,048. | Owner-selected development provider/model. The free endpoint prohibits confidential/personal input and may log inputs for service improvement; do not use it with real hospital documents. Production embedding provider remains undecided pending privacy review and corpus evaluation. |
| D-013 | One normalized global account may hold multiple explicit hospital memberships; requests select a hospital with `X-Hospital-ID` when more than one active membership exists. | Project owner selected multiple memberships. Server verifies the selected membership before setting transaction-local tenant context. |
| D-014 | Use the approved baseline role matrix: hospital admins manage only their hospital and do not receive clinical permissions by default; doctors receive chat/knowledge permissions; staff receive no clinical access unless explicitly granted; platform administrators have platform-scope operations only. | Project owner approved the matrix for Stage 2. Platform roles are stored separately from hospital roles. |
| D-015 | Deliver invitation/reset mail through a small SMTP adapter; use Mailpit locally and authenticated STARTTLS SMTP outside development/test. | Project owner approved this delivery setup. One-time tokens are never returned in API responses or written to logs; only token hashes are stored. |
| D-016 | Use Argon2id password hashes, 10-minute signed access tokens in HttpOnly cookies, 14-day rotating opaque refresh tokens, strict SameSite cookies, and double-submit CSRF checks. Revoke server-side sessions immediately on logout, reset, account suspension, or refresh-token reuse. | Stage 2 implementation decision consistent with the roadmap's cookie, password, rotation, and revocation requirements. Production enforces a non-placeholder signing secret, HTTPS frontend URL, secure cookies, and authenticated STARTTLS SMTP. |
| D-017 | Defer MFA in Stage 2. | Project owner selected deferral. Select an institutional identity provider/MFA policy before production release. |
| D-018 | Use a separate non-superuser runtime database role for API queries; reserve the database owner connection for role provisioning and migrations. | Stage 2 RLS integration exposed that PostgreSQL superusers bypass row-level security, even when policies are enabled and forced. The runtime role must have `NOSUPERUSER`, `NOBYPASSRLS`, and only table-specific Stage 2 DML privileges. |

## Open decisions and owners

| Decision needed | Required before | Suggested owner |
|---|---|---|
| Applicable jurisdiction, privacy framework, data residency, retention/deletion, and breach obligations | Any real deployment/data | Project owner with privacy/legal lead |
| Clinical intended-use statement, clinical owner, reviewer qualifications, source approval, and release thresholds | Clinical evaluation and production | Clinical governance lead |
| OpenRouter/model privacy terms, retention/training, processing location, contract, and production allowlist | External processing beyond synthetic/development data | Privacy/security lead |
| Production cloud/region, managed services, private storage, key/secrets service, backup and disaster recovery | Stage 12 deployment design | Platform owner |
| Embedding model, dimensions, licensing, benchmark corpus, and migration/re-embedding policy | Stage 4 ingestion/index design | RAG lead |
| Celery vs ARQ (or equivalent), broker, retry/dead-letter operation | Stage 1/4 worker implementation | Backend/platform lead |
| Institutional identity-provider integration and production MFA policy | Production release | Security/project owner |
| Department model and KB/document grant semantics | Stage 4 document access design | Product/security owner |
| Verified emergency contacts by intended deployment region | Stage 7 safety implementation | Clinical operations lead |
| SLOs, budgets, rate limits, alert thresholds, audit retention, and incident owner | Stage 1/11 operationalization | Platform/security owner |
| Numeric RAG, citation, abstention, and safety evaluation thresholds | Before Stage 9 release gates | Clinical and product owners |

No unresolved item is permission to send sensitive data to a provider or expand initial scope to patient-specific use.
