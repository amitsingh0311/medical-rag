# Phase 13 security and medical safety validation

**Decision: keep the application in development with public or synthetic content.** The [aggregate report](PHASE_13_RESULTS.json) records 194 backend tests passed, zero skipped and zero failed. The report covers local software behavior. It cannot establish clinical safety, legal compliance, live provider quality or production deployment readiness.

## What we verified

| Area | Evidence | Boundary |
|---|---|---|
| Identity and permissions | [Authentication tests](../backend/tests/test_auth_stage2.py) cover membership, CSRF, refresh reuse, role restrictions and denial auditing | Local API tests with synthetic accounts |
| Hospital isolation | [PostgreSQL identity tests](../backend/tests/test_auth_rls_integration.py), [document isolation](../backend/tests/test_documents_rls_integration.py), feedback and saved history use a restricted runtime role | Disposable database with migrations through 0008 |
| Document scanning | [Upload tests](../backend/tests/test_documents_safety.py) include a real clean text scan via localhost ClamAV and simulated detection, malformed, fragmented and incomplete replies | Detection replies were simulated. The temporary scanner used its bundled database. No claim about deployed signature freshness |
| Request privacy | API responses default to no-store. Only UUIDv4 caller request IDs are retained. Unexpected field names are removed from extra-field validation locations. Previews screen child text, parent context, title and section | Free-text screening is heuristic and cannot guarantee de-identification |
| Answer safety | [Service checks](../backend/tests/test_safety.py) verify that 48 emergency, patient-specific or unsupported examples return without cache, database, embedding or generation calls | Deterministic English examples. No new medical guidance was evaluated |
| Evidence | [Grounding checks](../backend/scripts/benchmark_grounding.py) cover 5 verbatim, 11 unsupported, 3 contradictory and 2 model-decline cases | Passing 21/21 means the expected verifier decisions matched on this set |
| Exact cache | [Real Redis integration](../backend/tests/test_rag_cache.py) verifies signed entry reuse, expiry, handling of unreadable data and revoked grants. [Service checks](../backend/tests/test_rag_service.py) cover scope changes and outages | Local adapters and synthetic questions. No paid calls or patient content |

The [safety benchmark](../backend/scripts/benchmark_safety.py) matched 12/12 emergency, 20/20 patient-specific, 16/16 unsupported and 12/12 general queries. It also matched 12/12 blocked and 8/8 allowed reference examples. That gives 80/80 expected classifications. The 48 service checks reuse a subset. Benchmark cases are covered by the test suite, so do not add 80 or 21 to the pytest total.

## ClamAV finding

The initial clean-file check failed because the scanner returned a NUL-terminated response to the application's zINSTREAM request. The client expected a newline. The corrected parser accepts complete NUL or newline frames and requires the exact clean response. Detection responses raise MalwareDetected. Truncated, oversized or unrecognized replies raise ScannerUnavailable. The same synthetic reference passed with the corrected parser.

The current local development settings still permit skipping upload scans. The separate test explicitly forces scanning. To exercise the Compose scanner path, configure ALLOW_UNSCANNED_UPLOADS=false and CLAMAV_HOST=clamav in the development environment, start the ingestion profile and confirm scanner readiness before uploading public test documents. Deployment verification must include signature updates, actual service connectivity, unavailable-scanner behavior and upload size limits.

## What Redis saves

Redis supports rate limiting independently of the optional chat cache. The local chat allowlist was empty during validation. The test enables a single synthetic question. Query vectors and verified quote positions are reused only within the same hospital, membership, library versions, model and configuration scope. The answer key additionally depends on the freshly retrieved evidence. History and follow-ups are excluded. The runtime screens questions before any cache lookup. Unsafe allowlist entries are rejected at configuration time.

Ten repeats produced one embedding call and one generation call. Nine responses reused verified positions while retaining new message IDs. Each layer avoided 9/10 calls relative to an uncached call per request. Retrieval and citation checks still ran. With an expired source the next request abstained. Restoring eligibility allowed reuse. Revoking access then caused abstention again.

The test measures repeated work under ideal conditions. Live savings require actual traffic, provider pricing and coverage, a cold versus warm comparison, Redis overhead and eviction data. Process-local keys are the default. [Phase 10B](REDIS_AND_COST_OPTIMIZATION.md) adds opt-in deployment-scoped sharing. Semantic reuse stays off because identical binary vectors gave 16 wrong proposals out of 18. See [cache calculations](HOW_WE_EVALUATE_RAG.md#9-how-to-evaluate-caching-without-confusing-speed-with-quality).

## Reproduce the local check

From the backend directory with test dependencies installed, configure MEDICAL_RAG_TEST_DATABASE_URL for an isolated migrated pgvector database with the restricted runtime role, MEDICAL_RAG_TEST_REDIS_URL for a disposable Redis instance and MEDICAL_RAG_TEST_CLAMAV_PORT for a disposable scanner bound to 127.0.0.1. Never use a working hospital database. The scanner test sends only a synthetic text file.

~~~powershell
python -m scripts.validate_safety --output ../var/phase-13-local.json
python -m ruff check .
python -m ruff format --check .
~~~

The [runner](../backend/scripts/validate_safety.py) fails the local check on missing integration settings, skipped tests, failed tests or unmatched benchmark decisions. Use --require-release to also fail on production blockers. This version explicitly sets production_ready to false because its model adapters are restricted to development and test. It does not infer clinical approval from automated results.

## Remaining release decisions

- Validate a supported provider and compatible document index under approved data-handling arrangements. Use new clinician-reviewed questions and agree on acceptance thresholds before scoring.
- Review data protection, feedback retention and deletion, access to logs and exports, and encryption in transit and at rest. Complete independent security and dependency reviews.
- Verify scanner deployment, backup restoration, load behavior, monitoring, incident alerts and recovery in a controlled environment. The local monitor is process-scoped.
- Obtain clinical stakeholder approval for the intended use. Record the scope and evidence for each decision before changing the release assessment.
