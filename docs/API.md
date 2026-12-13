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
| `DELETE /api/v1/conversations/{conversation_id}` | Delete caller's conversation | Conversation ownership or explicit admin permission |
| `POST /api/v1/chat/{message_id}/feedback` | Submit categorized feedback | Message access; one policy-defined submission per user/message |
| `POST /api/v1/evaluations/run` | Start an evaluation run | Evaluation administration permission |
| `GET /api/v1/evaluations/runs` | List evaluation runs | Evaluation read permission |
| `GET /api/v1/evaluations/runs/{run_id}` | Read run and per-question results | Evaluation read permission and tenant scope |
| `GET /api/v1/evaluations/metrics` | Read aggregate metrics | Evaluation/analytics permission |

Additional endpoints for KB management, invitations, sessions, audit, and admin settings are defined during their implementation stage. Do not add them without a corresponding permission and data contract.

## Chat request and response

The current learning endpoint is stateless: it accepts a question, selected knowledge-base IDs, and locale. It does not accept or persist a conversation ID. KB identifiers are untrusted selectors and are checked against server-side membership and grants before query text is sent to the embedding provider. Patient-specific workflow is out of scope.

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
  "status": "answered",
  "answer": "The retrieved evidence indicates...",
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

`status` is one of `answered`, `abstained`, or `emergency`; citations are resolved server-side from authorized retrieved chunks. The current chat path is restricted to development/test and public or synthetic content because questions and retrieved passages are sent to the configured external model. No raw prompt, hidden reasoning, private storage URL, or provider credential is returned. The current screening rules are not clinically validated.

## Validation and operational behavior

- Pydantic schemas define server-side request/response validation. Frontend validation improves usability but is not trusted.
- Apply request IDs, bounded request sizes, rate limits, timeouts, and idempotency for uploads/jobs and other retryable operations.
- Use safe non-enumerating responses for login/reset and avoid revealing cross-tenant resource existence.
- Streaming is a later chat UX capability; if introduced, preserve authorization, cancellation, structured terminal status, and citation validation before finalization.
- API contracts are versioned and documented; breaking changes require an explicit versioning/migration decision.
