# Database Design

**Status:** Stage 0 proposal; pending approval  
**Database:** PostgreSQL with pgvector; SQLAlchemy 2.x and Alembic are planned.

## Design principles

- UUID primary keys, UTC timestamps, explicit statuses, foreign keys, and indexes.
- Every hospital-owned row has a non-null `hospital_id`, including chunks, messages, audit events, and usage records.
- Tenant references use composite uniqueness and foreign keys such as `(hospital_id, document_id)` so a child cannot reference another hospital's parent.
- Tenant scope is applied by application repositories and reinforced with PostgreSQL RLS. The runtime database role must not be a superuser or have `BYPASSRLS`.
- Soft deletion is used where auditability or restoration is required. Hard deletion follows an approved retention/deletion policy and removes derived chunks, embeddings, and cache entries.
- Medical reference content is the only content in the initial scope; patient records and patient-identifying data are excluded.

## ER diagram

```mermaid
erDiagram
  HOSPITALS ||--o{ HOSPITAL_MEMBERSHIPS : has
  USERS ||--o{ HOSPITAL_MEMBERSHIPS : joins
  HOSPITAL_MEMBERSHIPS ||--o{ MEMBERSHIP_ROLES : receives
  ROLES ||--o{ MEMBERSHIP_ROLES : assigned
  ROLES ||--o{ ROLE_PERMISSIONS : grants
  PERMISSIONS ||--o{ ROLE_PERMISSIONS : included
  HOSPITALS ||--o{ INVITATIONS : issues
  HOSPITALS ||--o{ KNOWLEDGE_BASES : owns
  HOSPITALS ||--o{ DOCUMENTS : owns
  KNOWLEDGE_BASES ||--o{ DOCUMENTS : contains
  DOCUMENTS ||--o{ DOCUMENT_VERSIONS : versions
  DOCUMENT_VERSIONS ||--o{ DOCUMENT_CHUNKS : splits_into
  KNOWLEDGE_BASES ||--o{ KNOWLEDGE_BASE_GRANTS : controls
  HOSPITAL_MEMBERSHIPS ||--o{ KNOWLEDGE_BASE_GRANTS : receives
  USERS ||--o{ USER_SESSIONS : has
  HOSPITALS ||--o{ CONVERSATIONS : owns
  USERS ||--o{ CONVERSATIONS : starts
  CONVERSATIONS ||--o{ MESSAGES : contains
  MESSAGES ||--o{ MESSAGE_CITATIONS : cites
  DOCUMENT_CHUNKS ||--o{ MESSAGE_CITATIONS : supports
  MESSAGES ||--o{ MESSAGE_FEEDBACK : receives
  HOSPITALS ||--o{ DOCUMENT_PROCESSING_JOBS : schedules
  HOSPITALS ||--o{ AUDIT_LOGS : records
  HOSPITALS ||--o{ USAGE_RECORDS : accounts
  HOSPITALS ||--o{ EVALUATION_DATASETS : owns
  EVALUATION_DATASETS ||--o{ EVALUATION_QUESTIONS : contains
  EVALUATION_DATASETS ||--o{ EVALUATION_RUNS : evaluated_in
  EVALUATION_RUNS ||--o{ EVALUATION_RESULTS : produces
  HOSPITALS ||--o{ MODEL_CONFIGURATIONS : configures

  HOSPITALS {
    uuid id PK
    string name
    string status
    datetime created_at
    datetime updated_at
  }
  USERS {
    uuid id PK
    string email UK
    string password_hash
    string status
    datetime email_verified_at
    datetime created_at
  }
  HOSPITAL_MEMBERSHIPS {
    uuid id PK
    uuid hospital_id FK
    uuid user_id FK
    string status
    datetime created_at
  }
  ROLES {
    uuid id PK
    string name UK
    string scope
  }
  PERMISSIONS {
    uuid id PK
    string code UK
    string description
  }
  KNOWLEDGE_BASES {
    uuid id PK
    uuid hospital_id FK
    string name
    string status
    bigint corpus_version
  }
  DOCUMENTS {
    uuid id PK
    uuid hospital_id FK
    uuid knowledge_base_id FK
    string title
    string status
    string access_classification
  }
  DOCUMENT_VERSIONS {
    uuid id PK
    uuid hospital_id FK
    uuid document_id FK
    int version_number
    string approval_status
    date effective_date
    date review_date
    date expiry_date
    string storage_key
  }
  DOCUMENT_CHUNKS {
    uuid id PK
    uuid hospital_id FK
    uuid document_version_id FK
    int chunk_index
    int page_number
    string section_title
    string embedding_model_version
    vector embedding
  }
  CONVERSATIONS {
    uuid id PK
    uuid hospital_id FK
    uuid user_id FK
    string status
  }
  MESSAGES {
    uuid id PK
    uuid hospital_id FK
    uuid conversation_id FK
    string role
    string status
    string prompt_version
    string model_version
  }
  AUDIT_LOGS {
    uuid id PK
    uuid hospital_id FK
    uuid actor_user_id FK
    string event_type
    datetime occurred_at
  }
```

The diagram is conceptual; migration-level types, indexes, and constraints are finalized before Stage 1 migrations.

## Tables and ownership

| Table | Purpose and important fields |
|---|---|
| `hospitals` | Tenant root; status and lifecycle timestamps. |
| `users` | Global login identity; unique normalized email, password hash, account status, verification timestamps. A person may have memberships in multiple hospitals only when explicitly invited to each. |
| `hospital_memberships` | `(hospital_id, user_id)` membership, status, activation/suspension metadata; unique pair. |
| `roles`, `permissions`, `role_permissions` | Server-defined role and permission catalog. Platform roles and hospital roles have distinct scope. |
| `membership_roles` | Role assignments to a hospital membership; prevents client-supplied role trust. |
| `invitations` | Hospital-scoped, single-use, expiring invitation token hash, inviter, intended email/role, status. |
| `user_sessions` / `refresh_tokens` | Hashed refresh token, session/device metadata, expiry, rotation lineage, revocation and reuse detection. Store no bearer token in plaintext. |
| `knowledge_bases` | Hospital-owned corpus container, active state, access classification, corpus version. |
| `knowledge_base_grants` | Membership/role/department grants to KBs. Scope is explicit; no implicit access for all hospital staff. |
| `documents` | Hospital and KB ownership, title, category, description, current version, processing/governance state, owner. |
| `document_versions` | Immutable version metadata, private object key, content hash, source/issuer, approval, effective/review/expiry dates, superseded state. |
| `document_grants` | Optional document-level membership or role access grants, subordinate to KB and hospital scope. |
| `document_processing_jobs` | Tenant, version, state, attempts, timestamps, safe error code, idempotency key. No sensitive extracted text in error logs. |
| `document_chunks` | Tenant, version, index, text, page, section, document type, source metadata, embedding and model/version. Index by tenant/KB/version and vector/search dimensions. |
| `conversations` | Hospital and user ownership, lifecycle status, timestamps. Access checks both tenant and owner/explicit sharing policy. |
| `messages` | Conversation and hospital ownership, role, content, status, safety classification, model/prompt/retrieval versions. No hidden reasoning storage. |
| `message_citations` | Message, actual retrieved chunk/version, page/section, validated source association. Never accept model-generated URLs as authority. |
| `message_feedback` | Hospital, message, user, category, optional comment, review state, timestamp, model/prompt/retrieval versions. |
| `evaluation_datasets`, `evaluation_questions` | Versioned, permission-scoped questions, expected answer/evidence, category, risk and abstention expectation. No real patient-identifiable examples. |
| `evaluation_runs`, `evaluation_results` | Immutable run configuration and per-question component metrics, outputs and reviewer disposition with restricted access. |
| `audit_logs` | Tenant-scoped actor, action, resource type/ID, outcome, request ID and timestamp; avoid raw medical payloads. Global platform events are separately scoped and protected. |
| `usage_records` | Tenant/user, request, model/provider, token counts, latency, estimated cost, cache result; exclude prompt/answer content. |
| `model_configurations`, `system_configurations` | Versioned, permission-protected configuration. Secrets are references to secret management, never ordinary values. |

## Constraints and indexes

- Normalize email for uniqueness and login; do not use email as a foreign key.
- Add `UNIQUE (hospital_id, id)` to tenant-owned parents and composite FKs for tenant-owned children.
- Add `UNIQUE (hospital_id, document_id, version_number)` and `UNIQUE (hospital_id, document_version_id, chunk_index)`.
- Index membership status, document status/approval/effective dates, KB and tenant IDs, job state/created time, conversation owner, audit event/time, usage dimensions, and evaluation run/dataset versions.
- Add pgvector indexes after selecting embedding dimensions/operator and benchmarking; retrieval still includes relational tenant/access filters.
- Define cascade behavior intentionally. Document deletion/revocation removes or invalidates chunks, embeddings, retrieval results, and relevant cache entries.
- Store originals in private object storage; keep only opaque object keys and hashes in relational tables.

## Tenant context and PostgreSQL RLS

1. Authenticate and resolve an active `hospital_membership` before tenant-owned service work.
2. Open a transaction and set a transaction-local tenant value using trusted backend context, not request payload data.
3. Apply RLS policies to tenant-owned tables and also use explicit `hospital_id = :trusted_hospital_id` repository predicates.
4. Use a non-owner runtime DB role without RLS bypass. Migration credentials are separate and unavailable to application requests.
5. A platform super admin uses an explicit, authorized, audited hospital-scoped operation; global privileges do not silently disable tenant checks.
6. Verify isolation with negative tests in Stage 2 and Stage 12, including direct IDs, vector search, citations, cache, worker jobs, and exports.

## Decisions pending

The Stage 1 baseline migration enables pgvector and establishes Alembic without creating domain tables. Stage 2 adds the identity, membership, permission, invitation, session, token, and audit tables. The owner selected explicit multi-hospital membership and the baseline fixed role matrix. Tenant-scoped membership, role, grant, invitation, session, refresh-token, action-token, and audit rows use transaction-local PostgreSQL RLS policies in addition to service predicates. The runtime sets the actor only from a verified signed access token and sets hospital context only after membership verification. Stage 4 must add ownership constraints and RLS for its document tables before application use. Retention/deletion policy remains an owner decision before production.

