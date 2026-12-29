# API Conventions and Initial Contract

**Status:** REST API is versioned at `/api/v1`. The document routes below match the implemented Stage 4 contract.

## Common conventions

- HTTPS in deployed environments; JSON request/response bodies except multipart document upload.
- Use UUID resource identifiers, UTC timestamps, explicit pagination for collections, and stable server-defined status values.
- Derive tenant and actor from authenticated server context. Client-supplied hospital IDs never establish access.
- All protected endpoints authenticate the account, check active membership, permission, tenant ownership, and resource-level access.
- Return only metadata the caller is authorized to see. Do not expose prompts, hidden reasoning, provider secrets, raw provider errors, unauthorized resource metadata, or patient-identifiable content.
- Document upload uses multipart form data with server-validated file type, size, and permission. Processing returns a job/status resource; upload success does not mean the document is approved or searchable.

## Error envelope

```json
{
  "error": {
    "code": "RESOURCE_NOT_FOUND",
    "message": "The requested resource was not found.",
    "request_id": "uuid",
    "details": []
  }
}
```

`code` is a stable machine-readable value; `message` is safe for the client; `request_id` supports support/audit correlation; `details` contains only non-sensitive field validation information. Use conventional HTTP status codes: 400 malformed request, 401 unauthenticated, 403 forbidden, 404 unavailable/not found (avoid cross-tenant existence leaks), 409 conflict, 422 schema/semantic validation, 429 rate limited, 500 unexpected internal error, and 503 dependency unavailable. Never return stack traces or provider responses.

## Initial endpoint map

| Method and path | Purpose | Required authorization |
|---|---|---|
| `POST /api/v1/auth/login` | Authenticate and establish session | Public, rate limited |
| `POST /api/v1/auth/logout` | Revoke current session | Authenticated |
| `POST /api/v1/auth/refresh` | Rotate refresh token | Valid refresh session |
| `POST /api/v1/auth/forgot-password` | Start password reset | Public, rate limited, non-enumerating response |
| `POST /api/v1/auth/reset-password` | Complete single-use reset | Valid reset token |
| `GET /api/v1/auth/me` | Current identity and active membership | Authenticated |
| `GET /api/v1/hospitals/current` | Current hospital profile | Active membership and permission |
| `GET /api/v1/users` | List hospital members | Hospital user-management permission |
| `POST /api/v1/users/invite` | Invite a user | Hospital invite permission |
| `GET /api/v1/users/invitations` | List invitation metadata | Hospital user-management permission |
| `PATCH /api/v1/users/{user_id}` | Update membership status, roles, or explicit permissions | Hospital user-management permission |
| `DELETE /api/v1/users/{user_id}` | Revoke one hospital membership | Hospital user-management permission; audited |
| `DELETE /api/v1/users/invitations/{invitation_id}` | Revoke a pending invite | Hospital user-management permission; audited |
| `GET /api/v1/hospitals/current` | Read the selected hospital profile | `hospital.read` and active membership |
| `GET /api/v1/platform/hospitals` | List hospital names/statuses | Platform administrator |
| `POST /api/v1/platform/hospitals` | Create hospital and send first admin invitation | Platform administrator |
| `PATCH /api/v1/platform/hospitals/{hospital_id}` | Suspend or reactivate a hospital | Platform administrator; audited |
| `PATCH /api/v1/platform/users/{user_id}/status` | Suspend/reactivate an account and revoke sessions | Platform administrator; audited |

Cookie-authenticated state changes require the `X-CSRF-Token` header matching the readable `csrf_token` cookie. The browser must send cookies with credentials. When an account has multiple active hospital memberships, select one with `X-Hospital-ID`; the backend verifies membership before setting tenant context. The identifier is only a selector and never grants access by itself.

Invitation acceptance (`POST /api/v1/auth/accept-invitation`) establishes the invited email as verified and activates the membership. Invitation and password-reset secrets are sent only by email; API responses and logs never include them. A local operator creates the first platform administrator using `python -m app.auth.bootstrap <email>` after migrations run.
## Stage 4 document routes

All routes are scoped to the selected active hospital and require explicit knowledge-base grants in addition to the permission shown. State changes require CSRF validation. `POST /documents` and version uploads use multipart form data and an optional `Idempotency-Key` header.

| Method and path | Purpose | Required authorization |
|---|---|---|
| `POST /api/v1/knowledge-bases` | Create a knowledge base and initial grants | `knowledge_base.manage` |
| `GET /api/v1/knowledge-bases` | List granted active knowledge bases | `knowledge_base.read` |
| `POST /api/v1/knowledge-bases/{id}/grants` | Grant active membership access | `knowledge_base.manage` |
| `DELETE /api/v1/knowledge-bases/{id}/grants/{membership_id}` | Revoke membership access | `knowledge_base.manage` |
| `POST /api/v1/documents` | Upload and queue a document | `document.manage` and KB grant |
| `GET /api/v1/documents` | Search/list accessible current document versions | `document.read` and KB grant |
| `POST /api/v1/documents/{id}/versions` | Upload an immutable new version | `document.manage` and KB grant |
| `GET /api/v1/documents/{id}/versions` | List authorized version metadata | `document.read` and KB grant |
| `POST /api/v1/documents/{id}/reprocess` | Queue processing for the latest version | `document.manage` and KB grant |
| `PATCH /api/v1/documents/{id}/versions/{version}/approval` | Approve or reject a processed version | `document.approve` and KB grant |
| `GET /api/v1/documents/{id}/versions/{version}/content` | Download an approved source version | `document.read` and KB grant |
| `DELETE /api/v1/documents/{id}` | Archive; immediately removes derived chunks from eligibility | `document.manage` and KB grant |
| `GET /api/v1/documents/archived` | List archived sources available for purge | `document.manage` and KB grant |
| `DELETE /api/v1/documents/{id}/purge` | Permanently delete archived document metadata and private source objects | `document.manage` and KB grant |
| `POST /api/v1/chat` | Retrieve and generate grounded answer | Chat permission and authorized KB scope |
| `GET /api/v1/conversations` | List caller's authorized conversations | Authenticated; tenant and ownership scope |
| `GET /api/v1/conversations/{conversation_id}` | Read conversation/messages/citations | Conversation access |
| `DELETE /api/v1/conversations/{conversation_id}` | Delete caller's conversation | Owner with chat.use and CSRF |
| `POST /api/v1/chat/{message_id}/feedback` | Submit categorized feedback | Message access; one policy-defined submission per user/message |
| `POST /api/v1/evaluations/run` | Start an evaluation run | Evaluation administration permission |
| `GET /api/v1/evaluations/runs` | List evaluation runs | Evaluation read permission |
| `GET /api/v1/evaluations/runs/{run_id}` | Read run and per-question results | Evaluation read permission and tenant scope |
| `GET /api/v1/evaluations/metrics` | Read aggregate metrics | Evaluation/analytics permission |

Additional endpoints for KB management, invitations, sessions, audit, and admin settings are defined during their implementation stage. Do not add them without a corresponding permission and data contract.

## Chat request and response

Temporary mode is the default. To start a saved conversation include save_history set to true. To continue it, supply the returned conversation_id and the same set of library IDs. Supplying an ID continues saving answered turns. The server ignores history for emergency and blocked requests. KB identifiers are untrusted selectors and are checked against server-side membership and grants before query text is sent to the embedding provider. Patient-specific workflow is out of scope.

```json
{
  "question": "What does the approved guideline say about ...?",
  "knowledge_base_ids": ["uuid"],
  "locale": "en"
}
```

The response preserves the roadmap contract while making abstention explicit:

```json
{
  "message_id": "uuid",
  "conversation_id": null,
  "status": "answered",
  "answer": "The simulation room opens at 08:00 on weekdays.",
  "claims": [
    {"chunk_id": "uuid", "quote": "The simulation room opens at 08:00 on weekdays."}
  ],
  "limitations": [],
  "citations": [
    {
      "document_id": "uuid",
      "document_title": "Approved Medical Guideline",
      "chunk_id": "uuid",
      "version_number": 1,
      "page_number": 10,
      "section_title": "Clinical Recommendations"
    }
  ],
  "safety": {
    "classification": "knowledge_lookup",
    "warnings": [],
    "requires_professional_review": true
  },
  "metadata": {
    "cache_hit": false,
    "retrieved_count": 3,
    "model": "configured-model",
    "latency_ms": 1250
  }
}
```

### Saved conversation endpoints

All calls require an authenticated active membership and hospital context. Reading, listing and chatting require chat.use and knowledge_base.read. Mutations require CSRF. Successful chat and history reads carry Cache-Control no-store.

- POST /api/v1/chat returns a non-null conversation_id only when an answered turn is saved. No thread is created for a blocked, emergency or abstained question. A full thread returns 409. Expanded questions exceeding 4,000 characters return 422.
- POST /api/v1/conversations/search accepts `{"query":"training"}` with CSRF protection. Supply 1 to 120 characters including at least one non-whitespace character. It returns summary rows for owned, unexpired threads with a matching question and accessible evidence.
- GET /api/v1/chat/sources/{chunk_id} requires chat.use, knowledge_base.read and document.read. It returns document_id, version_number, page_number, text and pdf. Unavailable or blocked sources return 404. Both preview and search use no-store.
- GET /api/v1/documents/{document_id}/versions/{version_number}/content serves the original bytes with a separate authorization check. Only the current approved, effective, unexpired version of a ready document in an active granted library is eligible.
- GET /api/v1/conversations returns an array of id, updated_at, expires_at and count, newest first. It excludes questions, answers and titles so a thread whose source grant was revoked can still be located for deletion.
- GET /api/v1/conversations/{id} adds knowledge_base_ids and ordered turns. Each turn contains message_id, question, claims and citations. Source text is reconstructed and verified at read time. The entire conversation is unavailable if any source fails revalidation.
- DELETE /api/v1/conversations/{id} permanently deletes the caller's own thread and returns 204. Deletion does not depend on retaining access to the original libraries.
- Unknown, inaccessible or expired conversation reads and continuation requests return the same 404. The same response applies to a different library selection. No administrator override exists.

Locale accepts a two- or three-letter language with up to two hyphenated alphabetic components of 2 to 8 letters each, such as en-IN. Arbitrary text fails request validation. Detected emergencies use the emergency status and bypass external calls. A safety rejection of already indexed evidence returns abstained after query embedding, before generation. A flagged ingestion job ends with safe_error_code content_safety_blocked.

For answered turns, claims are ordered excerpts from the exact packed passages. Join each claim to citations by chunk_id. Multiple claims can share one source. The answer field contains the same quotes separated by blank lines. Conflict or failed verification returns abstained with a server-generated limitation. Abstained and emergency turns have empty claims and citations.

`status` is one of `answered`, `abstained`, or `emergency`; citations are resolved server-side from authorized retrieved chunks. The current chat path is restricted to development/test and public or synthetic content because questions and retrieved passages are sent to the configured external model. No raw prompt, hidden reasoning, private storage URL, or provider credential is returned. The current screening rules are not clinically validated.

## Validation and operational behavior

- Pydantic schemas define server-side request/response validation. Frontend validation improves usability but is not trusted.
- Apply request IDs, bounded request sizes, rate limits, timeouts, and idempotency for uploads/jobs and other retryable operations.
- Use safe non-enumerating responses for login/reset and avoid revealing cross-tenant resource existence.
- Streaming is a later chat UX capability; if introduced, preserve authorization, cancellation, structured terminal status, and citation validation before finalization.
- API contracts are versioned and documented; breaking changes require an explicit versioning/migration decision.

## Answer feedback

All routes below use /api/v1, the authenticated session, X-Hospital-ID and no-store responses. POST and PATCH require the CSRF header.

- POST /feedback takes token, category and optional comment (500 characters). Use feedback_token from the chat result or saved turn. Categories are helpful, not_helpful, incorrect, missing, citation, outdated, irrelevant and other. Requires chat.use and knowledge_base.read. Returns 204 on success, 404 for invalid receipts or 409 for duplicates.
- GET /feedback?offset=0 returns up to 100 items plus hospital-wide weekly category, outcome and state totals. Requires feedback.review.
- PATCH /feedback/{message_id} takes a resolution and an optional test_case with question, expected_status and expected_quote. Requires feedback.review and a different reviewer. Returns 204 on success or 409 for a conflicting review.
- GET /feedback/cases returns approved reviewer-authored examples only. Requires feedback.review. See the [review guide](FEEDBACK_AND_CONTINUOUS_IMPROVEMENT.md).

## Hospital operations

GET /api/v1/operations requires a current hospital session and hospital.settings.manage. The response uses private, no-store. It returns request and chat counts, latency distributions, stage timings, provider usage with reporting counts, cache results, recent generated trace IDs, database and Redis probe timings and 24-hour job and audit summaries. Unreported usage is null. Successful reads create operations.read audit entries. See the [monitoring guide](MONITORING_AND_OBSERVABILITY.md).

## Response privacy

The API defaults to no-store responses, nosniff content handling and no-referrer. Client-supplied X-Request-ID values must be canonical UUIDv4 strings to be retained. The API generates a replacement for other values before logging or auditing. X-Trace-ID is generated independently by the server. Both headers are exposed to configured CORS origins. Do not place personal information in request identifiers.

The operations response includes savings.calls, savings.tokens, savings.cost, savings.token_reports and savings.cost_reports. These are estimated avoided adapter calls and historical usage totals with coverage counts. Missing prices or token totals are null when no reused call reported them. See [cost accounting](REDIS_AND_COST_OPTIMIZATION.md).
