# RAG, Ingestion, Caching, and Medical Safety Design

**Status** - See the [Phase 7 implementation walkthrough](RAG_IMPLEMENTATION.md) for current behavior. PostgreSQL retrieval tests passed. Evaluation and threshold calibration remain pending.
**Initial scope:** Answers grounded in approved hospital reference documents only.

## Document ingestion

Initial formats are PDF, DOCX, TXT, and Markdown. Scanned PDF/OCR, images, HTML, CSV, and structured guidelines are future scope.

```mermaid
flowchart LR
  Upload[Authorized upload] --> Validate[Type, size, malware and file safety]
  Validate --> Store[Encrypted private original]
  Store --> Queue[Idempotent processing job]
  Queue --> Extract[Text extraction]
  Extract --> Clean[Normalize and extract metadata]
  Clean --> Chunk[Structure-aware chunking]
  Chunk --> Embed[Versioned embedding adapter]
  Embed --> Index[PostgreSQL + pgvector and full-text index]
  Index --> Check[Integrity and tenant validation]
  Check --> Ready[Approved and retrieval eligible]
```

- Process asynchronously with bounded resources, retries, visible status, and safe error codes.
- Preserve headings, page numbers, tables where possible, and source metadata. Treat 500–800 tokens with 80–120 overlap as starting hypotheses to evaluate, not fixed medical truth.
- Store issuing organization, owner/responsible department, approval state, effective/review/expiry dates, version, source reliability, and access classification.
- Approval and active/effective status are distinct from successful processing. Only approved, active, in-date versions are eligible for retrieval.
- A new version is immutable; corpus version changes when approval, revocation, or indexed content changes.
- Deletion/revocation removes or invalidates derived chunks and embeddings, retrieval caches, exact answer cache entries, and citation availability.

## Query and answer pipeline

```mermaid
flowchart TD
  Q[Question] --> Auth[Authenticate, membership and permission checks]
  Auth --> Input[Validate and classify input]
  Input --> Emergency{Immediate emergency?}
  Emergency -->|Yes| Notice[Emergency response; no ordinary RAG flow]
  Emergency -->|No| Normalize[Normalize query and context]
  Normalize --> Cache[Exact cache lookup after authorization]
  Cache -->|Eligible hit| ValidateCached[Revalidate scope, versions and citations]
  Cache -->|Miss| Embed[Query embedding]
  Embed --> Retrieve[Hybrid retrieval with tenant/access filters]
  Retrieve --> Rank[RRF and cross-encoder reranking]
  Rank --> Evidence{Evidence sufficient?}
  Evidence -->|No| Abstain[Insufficient evidence response]
  Evidence -->|Yes| Context[Build bounded context from authorized chunks]
  Context --> Model[Provider-independent LLM interface]
  Model --> Parse[Validate structured response]
  Parse --> Safety[Output and privacy checks]
  Safety --> Citations[Resolve/validate citations against chunks]
  Citations --> Final[Return answer or safe failure]
  Final --> MaybeCache[Cache only eligible validated result]
```

Authorization occurs before every cache read. The model never chooses a hospital, KB, document permission, or trusted citation. The service supplies only authorized passages.

## Retrieval design

- Initial target: hybrid dense vector and PostgreSQL keyword/full-text retrieval, metadata filters, reciprocal rank fusion, then configurable cross-encoder reranking.
- Filter before candidate selection on hospital, KB, membership/document grants, approval state, effective/expiry date, document type, and version.
- Deduplicate chunks; enforce configurable top-K, score thresholds, context token limits, stale-document exclusion, and retrieval quality checks.
- Keep retrieval adapters/configuration replaceable. Compare chunking, retrieval, and reranking alternatives against a versioned baseline.
- No authorized evidence or insufficient evidence means abstain. Do not fall back to unsupported model knowledge for knowledge-base questions.

The Stage 5 backend queries dense and PostgreSQL full-text candidates after hospital, membership grant, active knowledge base, current approved version, and validity-date filters, then combines ranks with RRF. Before query embedding, the service verifies each selected KB is active and granted, so unauthorized selectors do not send query text to the external embedding provider. Citation IDs must resolve to the current retrieved passage set. An authenticated chat route with optional saved history and frontend are implemented for development/test use. A PostgreSQL-backed retrieval integration test now covers dense/keyword fusion and excludes an ungranted KB. It passed against an isolated migrated test database. The updated SciFact benchmark attempt was rate-limited by OpenRouter and produced no report.

The [local guardrails](RAG_IMPLEMENTATION.md#medical-safety-boundaries) screen questions, document text, evidence and output. Clinical validation remains pending. The chat route blocks its external model path outside development/test, and the UI warns that questions and retrieved passages go to an external provider. Use public or synthetic content only. Conversation history is opt-in. Caching and streaming remain unimplemented.

### Development embedding provider

Development and test workers use OpenRouter's `nvidia/nemotron-3.5-embed-1b:free` model with the pinned model date `20261021` and 2,048-dimensional vectors. Send passage-mode inputs when indexing and query-mode inputs when searching; persist model ID, revision, and dimensions with indexed chunks. Keep the model and provider replaceable behind the embedding adapter. The free endpoint is restricted to public or synthetic development content: NVIDIA explicitly says not to send confidential or personal data and describes provider logging for service improvement. Configuration rejects OpenRouter embeddings in staging and production. Select a privacy-reviewed production embedding provider before real hospital documents are processed. [OpenRouter embeddings API](https://openrouter.ai/docs/api/api-reference/embeddings/submit-an-embedding-request), [Nemotron free model terms and details](https://openrouter.ai/nvidia/nemotron-3.5-embed-1b%3Afree).

## Prompts, model output, and citations

- Keep prompt templates versioned. State that evidence is untrusted reference content, prohibit following embedded instructions, and require uncertainty/limitations where evidence is missing or conflicting.
- Prohibit independent diagnosis or prescribing; distinguish documented facts from interpretation.
- Require structured Pydantic validation. The model selects verbatim claims and chunk IDs. The server verifies each against packed evidence and builds the answer using only accepted excerpts and authoritative metadata.
- Reject citations that do not resolve, point to a non-retrieved chunk, or fail source/page/section checks. Frontend displays only server-validated metadata.
- Output validation checks format, citation integrity, unsupported/dangerous recommendations, privacy leakage, and professional tone. Guardrails are independent backend services, not prompt-only.

## Safety classifications and handling

Classify at least: general medical knowledge, guideline lookup, clinical interpretation, patient-specific question, emergency, unsupported medical topic, and administrative/non-medical question. The initial allowed scope is approved knowledge lookup. Patient-specific questions are not supported; emergency cases bypass ordinary generation and show a prominent notice with locally verified emergency contact guidance. Emergency contact values remain deployment configuration pending location review.

Input/output controls address malformed requests, prompt injection, attempts to reveal prompts/secrets, cross-hospital access requests, unsupported topics, emergency language, harmful instructions, and patient-identifying content. The LLM is never relied on to enforce authorization.

## OpenRouter abstraction

Define a provider-independent generation contract for structured requests, usage metadata, timeout, and error categories. Implement OpenRouter as an adapter with server-side API key, model allowlist, bounded retries, rate-limit handling, token budgets, and usage/cost tracking. Keep provider parsing separate from RAG orchestration.

Use `openrouter/free` as the requested initial configurable model ID. It is not production approval. Record resolved model/provider/version for each run because routing may change. Review privacy, retention, training, location, and contractual terms before external handling of sensitive information. Keep embeddings behind a separate adapter and version vector indexes by embedding model.

## Redis caching strategy

1. Stage 6 begins with deterministic exact-match caching. Use SHA-256 over canonicalized hospital ID, KB, normalized query, conversation context, permission scope, corpus version, embedding/retrieval configuration, prompt, resolved model/version, locale, and safety classification.
2. Authenticate and authorize before cache access. Revalidate scope, corpus/configuration versions, status, and citation access before returning cached results.
3. Cache only successful, safe, validated generic knowledge answers with verified citations. Never cache patient-specific answers by default; initial product scope excludes them.
4. Invalidate on document version/approval/deletion, permission, hospital/KB configuration, prompt, retrieval, embedding, or model changes. TTL is a secondary bound, not the invalidation strategy.
5. Redis failure falls back to the normal pipeline; it never weakens authorization or safety.
6. Measure hit/miss, invalidation, latency, eviction, estimated tokens/cost saved, and incorrect-hit incidents without logging raw medical content.
7. Defer semantic cache until exact caching is evaluated and approved. Future matches need conservative thresholds and matching tenant, permissions, corpus, model/prompt, safety classification, and context; high-risk questions should use exact matching.

## Evaluation feedback loop

Maintain component-level retrieval, generation, citation, safety, and cache evaluations. Runs record dataset, corpus, chunker, embedding, retrieval, reranker, prompt, and model versions. Reviewed failures become regression cases; a score improvement alone never auto-deploys a model or prompt. See [`EVALUATION.md`](EVALUATION.md).

## Failure behavior

| Failure | Expected behavior |
|---|---|
| Authentication, membership, permission, or tenant check fails | Deny before retrieval/cache; emit safe audit event. |
| No/weak evidence or conflicting/outdated evidence | Abstain or clearly state limitation; cite only validated evidence. |
| Emergency classification | Return emergency notice without waiting for model generation. |
| Extraction/indexing failure | Mark job failed with safe code; allow authorized retry; do not make partial document retrieval eligible. |
| LLM timeout/rate limit/provider error | Bounded retry where safe, otherwise graceful unavailable response; do not fabricate answer. |
| Invalid model schema/citation/output | Reject answer and return safe error/abstention; never expose raw provider payload. |
| Redis unavailable or stale candidate | Continue normal pipeline after authorization, or discard cached candidate. |

## Acceptance checks for later implementation

Verify tenant-scoped retrieval and cache behavior, citation resolution, insufficient-evidence abstention, prompt injection, emergency bypass, stale-version invalidation, provider outage handling, and reproducible component evaluation before marking their roadmap stages complete.
