# Monitoring the medical RAG application

## Where to look

Open **Administration > Usage analytics** at /app/analytics. The [API](../backend/app/api/v1/operations.py) checks the active hospital membership and hospital.settings.manage permission. Each successful read records operations.read. The dashboard fetches a fresh snapshot when opened or refreshed. A failed refresh hides previous results. There is no database migration for this phase.

**Start with the question you want to answer.** If chat feels slow, compare stage timings. If refusals rise, inspect the retrieval and provider counts, then reproduce a synthetic example with the [evaluation framework](HOW_WE_EVALUATE_RAG.md). If users report mistakes, inspect [reviewed feedback](FEEDBACK_AND_CONTINUOUS_IMPROVEMENT.md). Fast, successful HTTP responses can still contain incomplete answers.

## How an individual request is measured

1. [HTTP middleware](../backend/app/main.py) creates a fresh random trace ID and a request-local measurement object. X-Trace-ID appears in the response and the structured HTTP log. The logged route uses the route template instead of substituting document or conversation IDs.
2. The authentication dependency sets a hospital ID only after confirming active membership. The monitor uses that resolved ID. Requests that never resolve a membership, including unauthenticated traffic, are excluded from the hospital dashboard. A permission denial after membership resolution can contribute a 4xx sample.
3. [Chat orchestration](../backend/app/rag/service.py) times embedding, authorized retrieval, optional reranking, context packing, generation and verification. The cache records combined read time. The async context passes into the embedding thread so concurrent users' usage reports stay separate.
4. The [monitor](../backend/app/core/telemetry.py) retains up to 10,000 completed requests across the current API process. Summaries exclude records more than an hour old. Pruning occurs on the next write or read. A restart clears the samples. Multiple workers and replicas each have a different view. Under heavy traffic the oldest records can drop out before one hour.
5. The last ten chat traces show generated IDs, status and durations only. There are no questions, answer bodies, retrieved passages, user IDs, document IDs or provider credentials in these samples. Never place clinical information or secrets in URLs or caller-supplied request IDs.

### Worked latency example

Suppose 20 retrieval calls took 1, 2, 3 and so on through 20 ms. The average is 210/20 = 10.5 ms. Nearest-rank p95 uses position ceil(0.95 x 20) = 19, which gives 19 ms. With only three calls, p95 is the slowest call. Always read the sample count.

A cold chat might spend 70 ms embedding, 30 ms retrieving and 900 ms generating. A verified exact cache hit can skip embedding and generation. Both requests still retrieve current evidence and check citations. Only the first contributes to generation latency. A skipped stage does not add a zero. Do not sum stage percentiles. Different requests can produce each percentile, and the stage list excludes work such as permissions, history and response serialization.

## Reading the metrics

| Measure | Calculation and boundary |
|---|---|
| API requests | Completed requests with resolved hospital scope. Analytics reads are excluded to avoid counting dashboard refreshes |
| Server error rate | HTTP 5xx / recorded API requests. Client errors are separate 4xx counts |
| Response time | Middleware elapsed time to response availability, excluding client transfer and stream completion |
| Abstention rate | Abstained responses / chat handler entries. Emergency routing and failed requests have separate counts |
| Retrieved chunks | Mean raw authorized shortlist size over retrievals that returned, including empty lists |
| Reranking | Timed only when a scorer runs. Fallback counts record when the original shortlist is used after failure |
| Cache hit rate | Signed read hits / read attempts per layer. Excludes ineligible requests. Invalid records and errors count as attempts. A read hit still requires downstream verification |
| Provider failures | Escaping exceptions in embedding or generation calls. One adapter call can include connection retries. The count is independent of HTTP error totals |
| Tokens and cost | Sum of numeric total_tokens and cost fields returned by the chat adapters. Each has a separate reporting count. Ingestion calls are excluded |
| Database and Redis | Current session SELECT 1 and Redis PING round-trip measurements. Redis timeout is one second. These probes are not historical query profiles |
| Jobs | Current status of jobs created in the preceding 24 hours. Wait is started_at minus created_at. Processing is completed_at minus started_at. Timings use up to 1,000 latest started jobs and omit missing or inverted times |
| Audit activity | Event code and outcome counts from the selected hospital in the last 24 hours. Global events with no hospital are excluded. The current read appears in the next snapshot |

**Cost example.** If 10 adapters run and only six report cost totaling $0.018, the dashboard reports $0.018 with coverage 6/10. The four missing costs are unknown. If no calls report cost, it shows Unknown. A reported zero is distinct from missing data. Reconcile billing with provider statements before making budget decisions.

The [exact cache panel](REDIS_AND_COST_OPTIMIZATION.md#4-measuring-provider-savings) reports avoided calls and estimates avoided tokens and charges from signed historical usage. It shows coverage separately for each estimate. Redis memory and eviction counters are operator-only via python -m scripts.redis_health.

## Troubleshooting

| Symptom | First checks |
|---|---|
| Retrieval p95 rises | Compare the database probe and shortlist size. Reproduce with the same corpus and retrieval settings |
| Provider failures rise | Check availability and rate limits, then compare embedding and generation timings. Avoid logging provider payloads |
| Many abstentions with few retrieved chunks | Check grants, document approval and expiry, embedding compatibility and evidence thresholds |
| Slow responses despite cache hits | Inspect retrieval, cache read time and reranker fallback. Authentication and fresh retrieval still run |
| Failed jobs increase | Review authorized job records and worker availability. A retry can affect both wait and processing durations |
| No samples | Check the selected hospital, API process restart, access permissions and the one-hour window |

## Operational limits and verification

This is a local operational dashboard. It provides no centralized collection, long-term performance history, automatic alerting or full distributed traces. The one-hour limit applies only to in-memory measurements. Audit rows, job records and infrastructure logs have independent lifecycles. Before production, define retention and deletion jobs, restrict log access, configure encryption and backups, verify recovery and validate alert thresholds against representative traffic.

[Backend tests](../backend/tests/test_operations.py) exercise concurrent traces, missing versus zero usage, failed calls, tenant separation, bounded capacity and expiry. The [HTTP tests](../backend/tests/test_auth_stage2.py) cover administrator access, denial, trace correlation and audit writes. [Cache tests](../backend/tests/test_rag_service.py) check cold and warm paths. [Browser checks](../frontend/e2e/operations.spec.ts) exercise empty snapshots, partial reports, trace inspection and lost permissions on desktop and tablet using mocked HTTP.

## Interview summary

> I measure system reliability separately from answer quality. I use request-local stage timers to find where latency comes from, record cache and provider outcomes, and show how many calls reported tokens and cost. Hospital authorization determines which samples an administrator can see. When the numbers change, I reproduce the issue with synthetic cases and compare retrieval, grounding and abstention metrics before changing the pipeline.
