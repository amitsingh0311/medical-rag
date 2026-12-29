# Redis and cost optimization

[Generation budgets and verification](GENERATION_BUDGETS.md) explains shared UTC caps, per-membership accounting and the isolated live check.

## What changed and what we measured

The API can reuse query embeddings and verified excerpt positions for an explicit list of generic, public questions. It supports independent worker keys or a shared deployment secret. The benchmark used two service instances, real PostgreSQL with pgvector, real Redis and deterministic provider substitutes. It did not use external models or measure an actual bill.

**Main finding.** Across 50 requests for five distinct eligible questions, sharing reduced generation calls from 50 to five and embedding calls from 50 to five. With simulated provider delay, mean service time fell from 76.16 to 21.96 ms. Without delay, it rose from 14.86 to 20.18 ms. Redis is useful when the work it avoids costs more than the checks it adds.

## 1. Request lifecycle

~~~text
Authenticate, resolve hospital and active membership
  -> classify question, enforce requested library grants
  -> check exact allowlist and exclude saved or contextual turns
  -> build scope using current library versions
  -> reuse query vector or call embedding provider
  -> retrieve authorized, current evidence from PostgreSQL
  -> screen, rank, deduplicate and pack context
  -> match exact ordered evidence or call generator
  -> reconstruct excerpts, verify claims and resolve citations
  -> return response with a fresh message ID
~~~

The [cache implementation](../backend/app/cache/rag_cache.py) derives a keyed digest of the environment, hospital, membership, library IDs and corpus versions, exact question, locale, provider URL, model names, embedding revision and dimensions, retrieval settings, generation budget and system prompt. The answer key additionally depends on the ordered evidence, including chunk IDs and text. A TTL bounds storage lifetime. It does not replace authorization.

The signed payload holds either a vector or positions identifying the selected evidence and sentence, the model label for answers, and available numeric usage metadata. Raw questions and document text are not written to the cache. Treat vectors as sensitive. Signing detects modification but does not encrypt stored data. Use private Redis networking and access controls.

If a document expires or a grant is removed, the previous cached answer cannot replace the authorization and retrieval checks. A new corpus version, prompt or token limit produces a new scope. The [integration test](../backend/tests/test_rag_cache.py) exercises a second cache instance, key rotation, corrupted data, document expiry and grant revocation. A failed RAG cache read falls back to computation. Redis-based authentication controls remain separate.

## 2. Controlled activation

The checked-in default and the inspected local allowlist are empty. The experiment activates caching only inside its isolated test configuration. For an approved synthetic library, the following is an example configuration.

~~~dotenv
RAG_CACHE_QUESTIONS=["Where is the training room?"]
RAG_CACHE_TTL_SECONDS=300
RAG_GENERATION_MAX_TOKENS=1200
~~~

- Use the exact reviewed wording. Do not include real patient details. Startup validation rejects questions flagged by the existing classifier. Only eligible independent questions use the cache. Whitespace at the ends of submitted questions is stripped by request validation.
- Leave RAG_CACHE_SHARED_SECRET unset for random per-process keys. Restarts then make older entries unreachable until expiry. For sharing, provision a separate high-entropy random secret of at least 32 characters through your secret manager, identical only across workers serving the same deployment. Do not reuse the authentication secret or provider key. Rotate it across all replicas together.
- Recreate the API workers after changing configuration. Verify the first request misses and that the next eligible request reports metadata.cache_hit=true with the same claims and citations. That field indicates verified answer reuse. An embedding hit alone does not set it.
- To stop RAG reuse, return the allowlist to [] and restart the workers. Existing entries age out naturally. Do not flush a shared Redis service because it also contains rate-limit counters.

## 3. Benchmark and latency calculations

[Recorded measurements](REDIS_BENCHMARK.json) come from [benchmark_cache.py](../backend/scripts/benchmark_cache.py). Each of two delay settings runs three modes with the same five questions repeated ten times, alternating between two service instances in one process. There are 300 sequential requests in total. The runner stops on any claim or citation mismatch. It measures service time including scoped retrieval and verification, excluding HTTP transport, authentication middleware and setup.

| Added delay per adapter | Mode | Answer hits / 50 | Embedding calls | Generation calls | Mean ms | All-request p95 ms |
|---|---|---:|---:|---:|---:|---:|
| 0 ms | Disabled | 0 | 50 | 50 | 14.86 | 20.81 |
| 0 ms | Independent | 40 | 10 | 10 | 22.00 | 47.97 |
| 0 ms | Shared | 45 | 5 | 5 | 20.18 | 25.36 |
| 25 ms | Disabled | 0 | 50 | 50 | 76.16 | 79.10 |
| 25 ms | Independent | 40 | 10 | 10 | 27.07 | 78.71 |
| 25 ms | Shared | 45 | 5 | 5 | 21.96 | 78.11 |

**Why five misses?** Each distinct question must first populate both layers. Independent workers each populate five entries per layer. Shared workers can reuse the first instance's entries. Shared answer hit rate is 45/50 = 90%. Compared with disabled caching, 90 of 100 adapter calls were avoided. Compared with independent keys, sharing saved 10 of the remaining 20 calls.

**Why did p95 stay high?** With 50 requests, nearest-rank p95 is sorted position 48. Five cold requests can occupy positions 46 through 50. The delayed shared run's hit-only p95 was 19.19 ms while all-request p95 was 78.11 ms. The mean reduction was (76.16 - 21.96) / 76.16 = 71.17%. Local scheduling affects the samples. The fixed order, small corpus and simulated delays make this a functional comparison rather than a production capacity estimate.

## 4. Measuring provider savings

Under **Administration > Usage analytics**, the reported provider cost is the sum of actual numeric cost fields in the current process window. The exact cache panel estimates avoided work using the usage returned when each entry was first populated. It counts an embedding after a valid vector is reused and a generation after the restored claims and citations are verified.

- Avoided call share = avoided adapter calls / (actual adapter calls + avoided adapter calls).
- Estimated gross cost avoided = sum of known original call costs for reused entries. Each reuse counts once. The dashboard displays how many avoided calls supplied a cost.
- Estimated tokens saved = sum of known original total token counts for reused entries.
- Estimated net savings = gross cost avoided minus incremental Redis, network and operations expenses. This requires infrastructure accounting outside the API.

For example, if a vector originally cost $0.0001 and generation cost $0.002, nine complete reuses imply 9 x ($0.0001 + $0.002) = $0.0189 estimated gross avoidance. These prices are illustrative. A missing cost is unknown and a reported zero is zero. Price changes, variable output length, provider discounts and dynamic model aliases can make the estimate differ from a bill. The operational window is per API process even when workers share Redis entries.

## 5. Memory, eviction and reliability

Run `python -m scripts.redis_health` from the activated backend environment using an authorized operator connection. The command reads Redis INFO memory and stats, returning used and peak bytes, configured maximum, percentage used, evictions and expired keys. A missing maximum is reported as null. Counters are server-wide, so they are kept out of hospital dashboards. Compare snapshots over the same period and check for restarts before interpreting deltas. Expiration follows TTL. Evictions indicate Redis removed entries under memory pressure. The disposable benchmark recorded zero evictions in both runs. Memory deltas include allocator changes and are not per-entry sizes.

The chat adapter accepts an output ceiling between 128 and 1200 tokens. The default remains 1200. Evaluate any lower ceiling with multi-source questions because incomplete structured output can cause failures. A generation HTTP 429 starts an adapter-local cooldown using numeric Retry-After seconds bounded to 1 through 300, with five seconds as the fallback. Further generation attempts fail fast during this interval. There is no automatic switch to a paid provider or replay of a completed request. Existing connection establishment retries remain limited to one.

## 6. Why semantic answer reuse stays disabled

The [semantic experiment](../backend/scripts/rag_eval/semantic.py) runs 60 held-out synthetic questions against other answerable questions. It selects the closest candidate by cosine similarity, excludes identical wording and compares expected room sets. MiniLM ran locally with mean pooling over non-padding tokens. [Raw results and model revision](SEMANTIC_CACHE_RESULTS.json) contain aggregate measurements only.

| Cosine floor | Binary wrong / proposed | MiniLM wrong / proposed |
|---|---:|---:|
| 0.80 | 17/19 | 18/23 |
| 0.90 | 16/18 | 9/11 |
| 0.95 | 16/18 | 0/2 |
| 0.99 | 16/18 | 0/2 |
| 1.00 | 16/18 | No proposals |

Two successful proposals out of 60 queries are too little evidence for a release decision. On separate contrast pairs, changing before noon to after noon scored 0.99169, adding negation scored 0.97338 and changing Monday to Tuesday scored 0.96482. Such questions can require different answers despite close embeddings. No semantic result is served to users.

## 7. Reproduce the experiments

From backend with its virtual environment activated, set MEDICAL_RAG_TEST_DATABASE_URL to a disposable migrated pgvector database with the restricted role and MEDICAL_RAG_TEST_REDIS_URL to a disposable Redis instance. Never run these fixtures on working hospital services.

~~~powershell
python -m scripts.benchmark_cache --output ../var/redis-local.json
python -m pytest -q tests/test_rag_cache.py tests/test_rag_service.py tests/test_rag_generation.py
python -m scripts.rag_eval.semantic --minilm ../var/embedding-models/minilm --output ../var/semantic-local.json
~~~

The optional learned comparison requires torch, transformers and a local sentence-transformers/all-MiniLM-L6-v2 directory containing model.safetensors, the tokenizer and config files and a revision.txt containing the pinned revision from the results. The downloaded model files are ignored by Git. Omit --minilm to run the word-vector baseline alone. These experiments do not change the application embedding model, active Redis settings or document index.

## Interview summary

> I compared disabled, per-worker and shared exact caching on identical repeated queries. I checked answer and citation equality first, measured hit and miss latency separately, and reported adapter calls independently from currency savings. The shared configuration avoided 90% of calls in a high-repeat test but barely changed p95 because cold requests still occupied the tail. I kept semantic answer reuse disabled because even a 0.99 similarity score could join questions with different meanings.
