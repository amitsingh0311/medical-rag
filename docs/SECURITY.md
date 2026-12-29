# Security and Privacy Architecture

See the [Phase 13 validation report](SECURITY_AND_MEDICAL_SAFETY.md) for tested controls and remaining deployment work.

**Status:** Stage 0 architecture accepted; Stage 2 authentication controls implemented, with production privacy and identity-provider choices still pending.  
**Initial data scope:** Approved medical knowledge documents only; no patient records or patient-identifying data.

## Security objectives

- Authenticate every user and authorize every protected operation on the backend.
- Isolate hospital data across relational queries, vector retrieval, background jobs, object storage, caches, logs, and exports.
- Keep provider credentials and other secrets out of source control, browser bundles, API responses, and logs.
- Prevent unsupported or fabricated medical claims; validate evidence and support abstention.
- Minimize data sent to external providers and block sensitive patient data in the initial product scope.
- Record security-relevant events without routinely recording clinical content.

## Data classification

| Class | Examples | Initial handling |
|---|---|---|
| Public | Publicly published references approved by the hospital | Store source metadata and approval status; access still follows KB rules. |
| Hospital clinical reference | Approved internal protocols and guidelines | Hospital-scoped, encrypted at rest/in transit, permission controlled by membership, KB, and document grants. |
| Restricted operational | Invitations, account/session metadata, audit and usage records | Least-privilege access, defined retention, pseudonymous operational identifiers where possible. |
| Secrets | Password hashes, token hashes, provider/storage credentials, signing/encryption keys | Hash or secret-manage as appropriate; never expose to frontend or logs. |
| Patient-identifiable or patient-specific data | Direct identifiers or clinical facts linked to a patient | Out of scope and must not be uploaded or sent to an external model initially. Detection should flag/block where feasible; it is not a substitute for scope restriction. |

## Roles and authorization

| Role | Baseline scope |
|---|---|
| Platform Super Admin | Platform operations and hospital lifecycle. Any access into hospital content requires a specific audited, time-bounded, authorized hospital-scoped operation. |
| Hospital Admin | Manage that hospital's users, invitations, documents, KBs, and settings as granted. Hospital administration does not imply clinical access. |
| Doctor | Use chat and approved knowledge bases/documents granted to the membership; no administrative permissions by default. |
| Hospital Staff | Access only explicitly permitted knowledge bases/documents and features. No assumed clinical permissions. |

Roles map to backend permission codes. Membership, role, account status, resource hospital, KB/document grants, and action are checked on every request. Frontend route guards improve UX only. The project owner approved the baseline matrix below for Stage 2; hospital-specific changes require review.

| Permission area | Platform Super Admin | Hospital Admin | Doctor | Hospital Staff |
|---|---|---|---|---|
| Create/suspend hospitals and platform configuration | Yes, platform scope; audited | No | No | No |
| Manage hospital users, invitations, and membership status | Only through explicit audited hospital-scoped operation | Yes, own hospital | No by default | No |
| Manage KBs and hospital settings | Only through explicit audited hospital-scoped operation | Yes, own hospital | No by default | No |
| Upload, archive, or reprocess documents | Only through explicit audited hospital-scoped operation | Yes, own hospital | No by default | No by default |
| Approve/revoke clinical reference documents | Not implied by platform role | Not implied by hospital admin role | Only if separately assigned as an authorized reviewer | Only if separately assigned as an authorized reviewer |
| Read/search approved references | No standing content access; explicit audited scope required | Only if separately granted | Yes, only permitted KB/documents | Yes, only explicitly permitted KB/documents |
| Use medical chat and conversations | No standing clinical access | Only if separately granted | Yes, within permitted KB/document scope | Only if explicitly granted |
| View evaluation and usage analytics | Platform aggregates only as authorized | Own-hospital scope if separately permitted | No by default | No by default |

Implement these as permission codes (for example, `hospital.manage`, `membership.invite`, `knowledge_base.manage`, `document.upload`, `document.approve`, `document.read`, `chat.use`, `evaluation.read`, and `usage.read`) plus resource grants. The project owner approved this baseline for Stage 2. Hospital-specific or department-specific variations still require review.

## Authentication and sessions

- No unrestricted public registration. Hospital-issued invitations are expiring, single-use, and stored as token hashes.
- Verify email and account activation before protected access.
- Hash passwords with Argon2id and use short-lived access tokens.
- Prefer Secure, HttpOnly, SameSite cookies for browser sessions where deployment allows; protect state-changing requests against CSRF.
- Rotate refresh tokens, revoke on logout/account suspension, detect refresh-token reuse, and support current/all-session logout.
- Implement password reset with single-use expiring tokens and audit security events.
- MFA (TOTP or institutional identity provider) is a Stage 2 enhancement/decision; production policy must be approved before release.

Stage 2 implementation uses Argon2id, invite acceptance as email verification, short-lived signed access cookies, hashed rotating refresh-token rows, server-side session checks on protected requests, strict SameSite cookies, and double-submit CSRF checks for cookie-authenticated writes. Refresh-token replay revokes its session family. Password reset, account suspension, and logout revoke relevant sessions. Reset email is queued after the neutral response to reduce account-enumeration timing signals; one-time links carry their token in the URL fragment. Runtime API connections use a non-superuser, non-`BYPASSRLS` role; a separate migration-owner connection provisions that role and applies migrations, then is removed from the API process environment. Development mail is captured by local Mailpit; non-development settings require a signing secret, secure cookies, HTTPS frontend URL, and authenticated STARTTLS SMTP. MFA remains deferred by project-owner choice and must be resolved before production.

## Tenant isolation controls

- Derive tenant ID only from authenticated membership context.
- Tenant-scope database rows and repositories; use composite tenant foreign keys and PostgreSQL RLS as defense in depth.
- Include hospital, KB, permission scope, and corpus/configuration versions in cache identity; authorize before cache access.
- Require worker jobs to carry immutable hospital and resource IDs and reauthorize current document state before processing or publishing results.
- Use private object storage with opaque keys, scoped service credentials, and tenant ownership checks on every access.
- Validate citation chunks against the authorized retrieved set before returning a response.
- Log and alert on cross-tenant access denials and repeated enumeration attempts without logging clinical payloads.

## External model and provider controls

- `OPENROUTER_API_KEY` remains backend-only, sourced from environment/secret manager, rotated, and redacted from logs.
- Use an explicit model allowlist, bounded timeouts/retries, token limits, and per-user/per-hospital budgets.
- Treat `openrouter/free` as the requested development configuration; do not approve it for production merely because it is configured.
- Before sensitive data is sent externally, review the selected provider/model's privacy, retention, training, processing location, contractual protections, and organizational compliance requirements. Initial scope prohibits patient-identifiable content regardless.
- Send only minimum authorized retrieved context; do not send unrelated conversation history or private document metadata.
- Do not log raw prompts/answers by default. Record pseudonymous request IDs, model/version, usage, latency, safety outcomes, and authorized citation IDs where justified.

## Document and prompt-injection safety

- Allow only PDF, DOCX, TXT, and Markdown initially; validate actual content type, size, and structure, and limit processing time/resources.
- Malware/file-safety scanning and decompression-bomb protections are required before processing.
- Treat document content as untrusted reference text. Detect suspicious embedded instructions, but rely on isolation and prompt design rather than detection alone.
- Never execute macros, links, scripts, or instructions from uploaded content.
- Apply approval, effective/expiry, superseded, access classification, and document-level grants before retrieval.
- On version update, revocation, or deletion, invalidate derived vectors, retrieval caches, exact answer cache entries, and citation availability according to the approved retention policy.

## Logging, audit, retention, and response

- Audit login success/failure, password reset, invitation, role/membership changes, document upload/deletion/approval, denied access, configuration changes, and sensitive administrative access.
- Restrict audit access and protect records from routine modification; define retention and deletion rules before production.
- Encrypt traffic with HTTPS in deployments and encrypt databases, backups, and object storage at rest.
- Define backup restoration, incident response, breach notification, key rotation, and user data deletion/export workflows before production.
- Avoid raw patient content, passwords, access tokens, API keys, and full prompts in logs, traces, analytics, and error reports.

## Threats and controls

| Threat | Primary controls |
|---|---|
| Cross-hospital IDOR or retrieval leakage | Trusted membership context, scoped repositories, composite FKs, RLS, negative tenant tests. |
| Permission changes ignored by cache | Authorize before cache read; include permission/corpus/configuration scope; invalidate on permission changes. |
| Prompt injection from documents or users | Input/output guardrail services, untrusted context boundaries, no tool execution, authorization independent of LLM. |
| Malicious upload/resource exhaustion | Content validation, scanning, size/decompression limits, isolated async processing, bounded retries/timeouts. |
| Credential/session theft | Argon2id, HttpOnly/Secure/SameSite cookies, refresh rotation/revocation, CSRF controls, rate limits, MFA decision. |
| Sensitive data sent to model provider | Initial patient-data exclusion, minimization, provider/model review gate, secret controls, no raw payload logging. |
| Stale or unapproved medical guidance | Approval/effective/expiry filters, versioned corpus, cache invalidation, citation display, clinical review. |
| Fabricated citations or unsupported advice | Validate citations against retrieved chunks; evidence sufficiency and abstention; safety evaluation. |
| Privileged operator misuse | Least privilege, just-in-time hospital scope, audit trail, protected admin operations. |

## Release gates and open decisions

Production release requires roadmap gates: tenant/auth tests, citation validation, no unresolved critical safety failures, agreed evaluation thresholds, data-protection review, backup restoration, monitoring/alerts, and clinical stakeholder approval.

## Security and privacy checklist

Items below are implementation/release checks, not claims that application controls already exist.

- [ ] Invite-only accounts, verified identity, secure password/session lifecycle, refresh rotation/revocation, and approved MFA/identity policy.
- [ ] Backend authorization on every protected operation; role and document/KB permissions are never trusted from the frontend.
- [ ] Tenant scope is server-derived and enforced in repositories, composite database constraints, RLS, workers, object access, caches, and citations.
- [ ] No real patient-identifiable data in the initial product scope; external provider privacy review completed before any sensitive processing.
- [ ] Secrets are backend-only, managed outside source control, redacted from logs, and rotatable.
- [ ] Uploads validate actual file type and size, undergo file-safety checks, and run with bounded processing resources.
- [ ] Logs, traces, audit records, backups, and exports have access controls, encryption, minimization, and approved retention/deletion rules.
- [ ] Retrieved content is untrusted; evidence, output, and citations are validated; abstention and emergency handling are tested.
- [ ] Security tests cover auth bypass, IDOR, cross-tenant access, uploads, prompt injection, data leakage, cache scope, rate limits, sessions, and dependencies.
- [ ] Incident response, restore, monitoring/alerts, clinical review, and privacy release gates are approved before production.

Open requirements: jurisdiction and applicable standards; data residency; retention/deletion periods; clinical owner and reviewer roles; provider/model eligibility; identity provider/MFA policy; security incident ownership; verified emergency contacts; and operational security alert thresholds. See [`TECHNICAL_DECISIONS.md`](TECHNICAL_DECISIONS.md).
