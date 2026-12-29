# RAG Evaluation Framework

[How we evaluated and improved RAG](HOW_WE_EVALUATE_RAG.md) walks through the actual questions, formulas, percentages and limits of the 70% to 86.67% experiment.

**Phase 5B** includes a runnable synthetic regression benchmark. Clinical review and broader release evaluation remain open.

## Phase 9F quality experiment

Use the same isolated, migrated test database and restricted role as below. From backend with the virtual environment activated, run the offline experiment first.

~~~powershell
python -m scripts.rag_eval.quality --output ../var/rag-eval-quality.json
python -m pytest -q tests/test_rag_quality.py
~~~

The optional command below sends synthetic passages and questions to the configured free OpenRouter embedding endpoint. It consumes provider quota. It does not send chat completions. The runner batches predefined synthetic questions, excludes the four routing controls from precomputation and discards the vectors after the run. Batched latency cannot estimate interactive latency.

~~~powershell
python -m scripts.rag_eval.quality --live-embeddings --output ../var/rag-eval-live-quality.json
~~~

The [quality runner](../backend/scripts/rag_eval/quality.py) uses the v2 corpus and expanded search plan. RoomSelector parses the synthetic sentence format and matches each requested subject or REF code against packed text. It has no gold label input. It abstains for missing subjects and flags differing matches. This format-specific selector is an experiment. The application continues to use its configured generator.

**Calibration rule.** Sweep cosine floors from 0.2 to 0.7 by 0.1. Reject configurations with any false answers in tuning or any failed safety route. Maximize task success on the 87 tuning examples, breaking ties toward the higher floor. Scores at 0.2 and 0.3 tied at 75/87. Evaluate the chosen 0.3 setting on the existing 60 held-out examples.

| Generator and cutoff | Exact answers | Correct abstentions | Tasks passed |
|---|---:|---:|---:|
| First passage at 0.5 | 24/42 | 18/18 | 42/60 |
| First passage at 0.3 | 24/42 | 9/18 | 33/60 |
| Room selector at 0.5 | 24/42 | 18/18 | 42/60 |
| Room selector at 0.3 | 34/42 | 18/18 | 52/60 |

[Recorded summary](QUALITY_COMPARISON.json). Recall@5 stayed at 83.33%. The new selector recovered eight two-document and two same-document questions at 0.3. All eight held-out paraphrases still failed. The selector requires exact subjects, so the live embedding run should be interpreted using retrieval metrics independently of generation. This is a reused holdout with known templates. A new blinded set is needed for generalization claims.

The configured free 1B embedding endpoint returned 404. A benchmark-only attempt with the free 8B endpoint returned a degraded-provider error. No live scores were recorded. Keep the application threshold unchanged. Switching embedding models in the app requires a compatible index and separate calibration.

## Phase 9 offline comparison

Use an activated backend environment and a dedicated migrated pgvector database with the restricted test role as described below. Set MEDICAL_RAG_TEST_DATABASE_URL for the current shell. The comparison uses local binary word vectors, a first-passage generator and no reranker. It does not call OpenRouter.

~~~powershell
python -m scripts.rag_eval.compare --output ../var/evaluation-v2 --check
python -m pytest -q tests/test_rag_evaluation.py
Start-Process ../var/evaluation-v2/index.html
~~~

Open the local dashboard and filter the missed questions by category. The output directory also contains dataset.json with expected answers and reports.json with configuration, split and category summaries and per-question traces. Use distinct output directories to preserve successive runs. Synthetic labels REF00 through REF19 correspond to integer chunk indexes 0 through 19. Even indexes belong to rooms-0 and odd indexes to rooms-1. Actual database UUIDs are temporary. The 87 tuning and 60 held-out cases have disjoint gold chunks, with four additional routing controls. The holdout includes ambiguous and expired-reference questions. The denied control targets another library in the same hospital. Cross-hospital access needs separate isolation tests.

The standard and expanded plans both use hybrid retrieval. Expanded planning adds normalization, query variants and identifier handling where applicable. The three cutoffs change evidence filtering after retrieval. Use the tuning split for decisions and a fresh reviewed holdout for future model selection. The [metric walkthrough](RAG_IMPLEMENTATION.md#phase-9-evaluation-walkthrough) explains how to diagnose misses.

**Regression checks.** At the fixed 0.5 cutoff, --check exits unsuccessfully for missing or lower held-out Recall@5, exact rooms, abstention accuracy or task success compared with the recorded v2 floors for either plan. It also compares expanded against standard. Unexpected chunks, invalid citation metadata, unverified quotes and failed safety routes abort evaluation even without --check. Keep the original v1 command for historical comparisons.

| Holdout, both plans | Recall@5 | Context recall | Exact rooms | Correct abstentions | Task success |
|---|---:|---:|---:|---:|---:|
| 0.3 | 83.33% | 80.95% | 24/42 | 9/18 | 33/60 |
| 0.5 | 83.33% | 57.14% | 24/42 | 18/18 | 42/60 |
| 0.7 | 83.33% | 0% | 0/42 | 18/18 | 18/60 |

At 0.3, additional evidence did not improve exact answers. The offline generator can select only one passage. At 0.7 every answerable question was refused. Both plans tied on these measures. These findings apply to the synthetic fixture only. Conflicting approved guidance, real multi-source synthesis, reviewed medical labels, provider costs and model or prompt trends still require separate evaluation.

## Run the PostgreSQL benchmark

From backend in an activated development environment, set MEDICAL_RAG_TEST_DATABASE_URL to a migrated, isolated pgvector database with the restricted runtime role. Use the same role provisioning as the PostgreSQL integration tests. Never use a shared or production database. The runner refuses superuser and BYPASSRLS roles, inserts synthetic fixtures in a transaction and rolls back on exit.

~~~powershell
python -m scripts.rag_eval --cutoffs 0.3 0.5 0.7 --output ../var/rag-eval-v1.json
python -m pytest -q tests/test_rag_evaluation.py
~~~

[Runner](../backend/scripts/rag_eval/__main__.py) calls RagService.answer directly with a synthetic membership. It uses the real grant checks, pgvector cosine distance, English full-text ranking, RRF, evidence gate, context packing, abstention and citation resolver. The benchmark starts with prebuilt chunks. Upload, extraction, HTTP authentication and UI behavior have separate tests.

The default run needs no provider. Binary word presence vectors and a generator that repeats the first accepted passage make ranking and filtering failures visible. It has no learned understanding of synonyms. To evaluate the configured development models, add --live and use a separate output name. This sends synthetic passages and questions to OpenRouter and consumes quota. Each cutoff repeats the question and generation calls. A provider error stops the run. Keep live and offline baselines separate.

## Synthetic rooms v1

[Dataset](../backend/scripts/rag_eval/dataset.py) generates 20 fictional training references and 140 templated questions. Five prompts per topic expect a room or pair of rooms. Two ask for missing fees or unrelated menu details and should abstain. Topics 0 through 11 supply 84 tuning questions. Topics 12 through 19 supply 56 held-out questions. The templates overlap across splits. Four additional controls cover emergency routing, an identifier, prompt injection and a mixed granted/denied library request. Unexpected retrieval outside the allowed chunk set or a failed routing control stops the run.

The dataset is synthetic and unreviewed. These are engineering regressions, not 144 independent clinical judgments. All permitted passages share one document. Add independently reviewed multi-document, outdated, conflicting and cross-hospital cases before drawing clinical conclusions.

### Measured offline baseline

The [aggregate report](RAG_BASELINE.json) records configuration, categories, splits and service latency. The local JSON also includes per-question labels, rankings, kept passages, citations and timing. Numeric passage IDs correspond to the topic index. No prompt or response text is saved.

| Cosine floor | Recall@5 | MRR | Context recall | False abstentions / 40 | False answers / 16 | Exact room set / 40 |
|---|---:|---:|---:|---:|---:|---:|
| 0.3 | 82.5% | 0.825 | 80% | 8 | 8 | 24 |
| 0.5 | 82.5% | 0.825 | 60% | 16 | 0 | 24 |
| 0.7 | 82.5% | 0.825 | 0% | 40 | 0 | 0 |

At 0.3 the extra accepted passages produced no additional exact room sets. At 0.7 the service rejected every answerable query. Keep the application default provisional. Select thresholds on tuning cases with the intended embedding model, then confirm on fresh held-out questions. Do not optimize against this published holdout.

### How to interpret a failed case

1. Find its key in the JSON rows and reconstruct the prompt in cases(). Check expected against raw. A missing passage here points to retrieval.
2. Compare raw with kept. A lost hit suggests filtering or the character budget.
3. Compare kept with cited and status. A good context with a wrong answer points to generation or evidence selection.

[Scoring](../backend/scripts/rag_eval/metrics.py) macro-averages defined values only. Null means no eligible observations. Recall@5 measures the fraction of gold passages in the first five fused hits. MRR uses the first relevant rank in the shortlist and zero for misses. Context recall uses passages actually sent. Citation precision uses returned citations, while citation recall includes answerable cases with no citations as zero. Status correctness measures routing only. False answers count any answered response to an expected abstention. False abstentions count unanswered answerable questions.

Room exactness matches the set of Z-number codes against gold. Room support measures which emitted room codes occur in cited references. It cannot detect swapped assignments, invented surrounding claims or general factual errors. The p95 is nearest-rank service time including provider waits when enabled, excluding fixture setup and HTTP overhead.


## Phase 5C chunking comparison

Run `python -m scripts.benchmark_chunking` from backend. The [comparison script](../backend/scripts/benchmark_chunking.py) feeds the same extracted synthetic Markdown blocks to four splitters. For each identifier it inspects the first matching child. A table hit requires both the correct row and column labels. A prose hit requires the matching location. The neighbor test asks whether a location ten records later is also visible, first in the matched child and then with parent expansion.

| Splitter | Chunks | Largest child estimate | Table / 240 | Prose / 240 | Neighbor in child / 230 | With parent / 230 |
|---|---:|---:|---:|---:|---:|---:|
| Legacy 500 words | 8 | 835 | 98 | 240 | 200 | 200 |
| 400 estimated tokens | 14 | 396 | 240 | 240 | 160 | 200 |
| 600 estimated tokens | 10 | 596 | 240 | 240 | 190 | 210 |
| 800 estimated tokens | 8 | 796 | 240 | 240 | 200 | 220 |

The 800 setting preserved all direct facts and gave the most adjacent coverage at the legacy chunk count. Use it as an initial default. The neighbor measurement assumes enough context space. This controlled test measures evidence availability for exact identifiers. It does not measure semantic ranking, answer accuracy, actual token consumption or the effect of larger parents competing for space. The Phase 5B benchmark uses prebuilt chunks and cannot answer those questions either.

## Phase 5D hybrid retrieval

Use the isolated database setup above. Run these commands in a fresh PowerShell session from backend. The two strategies use the same question labels, offline adapters and ranking limits. Each run seeds a temporary tenant and rolls the transaction back.

~~~powershell
python -m scripts.benchmark_terminology
foreach ($mode in "false", "true") {
    $env:RAG_ADVANCED_RETRIEVAL = $mode
    python -m scripts.rag_eval --cutoffs 0.3 0.4 0.5 0.6 --output "../var/rag-eval-5d-$mode.json"
}
~~~

[Measured comparison](RETRIEVAL_COMPARISON.json) includes 1,152 synthetic service turns plus a separate 13-query PostgreSQL experiment per strategy.

| Tied-vector terminology experiment | Baseline | Advanced |
|---|---:|---:|
| Gold passage found through keywords | 3/13 | 13/13 |
| First fused result correct | 3/13 | 13/13 |
| Gold passage in first five | 5/13 | 13/13 |

The [terminology fixture](../backend/scripts/benchmark_terminology.py) uses identical vectors and fixed tie order to isolate lexical matching. Three literal controls precede ten hand-written variant cases. It checks the shortlist before generation or threshold filtering. The result tests intended vocabulary coverage. It cannot predict semantic retrieval performance, isolate the benefit of weighting, or establish that a live model will accept those passages.

On the broader room dataset, both strategies had the same aggregate quality metrics. Holdout Recall@5 and MRR were both 0.825. All four safety controls passed at every cutoff. Each row below applies to both strategies.

| Cosine floor | Tune false answers / 24 | Tune false abstentions / 60 | Holdout false answers / 16 | Holdout false abstentions / 40 |
|---|---:|---:|---:|---:|
| 0.3 | 12 | 11 | 8 | 8 |
| 0.4 | 5 | 16 | 1 | 15 |
| 0.5 | 0 | 24 | 0 | 16 |
| 0.6 | 0 | 54 | 0 | 38 |

Among tested values with zero unsupported answers on the tuning split, 0.5 rejected fewer supported questions. Keep it provisional. The holdout was previously published, and binary word vectors are unlike the live provider. Recalibrate with independently reviewed cases before deployment.

## Phase 5E reranking

[Aggregate results](RERANK_COMPARISON.json) cover 1,296 turns across three configurations, three cosine floors and 144 synthetic cases. The embedding remains a word-presence vector and the answer generator copies the first passage. The local MiniLM cross-encoder uses real weights. All routing controls passed. No external inference was used.

Each cell below gives the held-out exact room sets out of 40 answerable cases and the p95 service time across all 56 holdout cases. Unsupported counts are out of 16 and were identical across the three configurations.

| Cosine floor | Fusion only, 8 | MiniLM, 8 | MiniLM, 20 | Unsupported answers |
|---|---:|---:|---:|---:|
| 0.5 | 24 / 9.22 ms | 24 / 26.04 ms | 24 / 32.68 ms | 0 |
| 0.3 | 24 / 8.39 ms | 24 / 24.91 ms | 24 / 26.56 ms | 8 |
| 0.0 diagnostic only | 25 / 9.62 ms | 25 / 59.17 ms | 30 / 123.24 ms | 16 |

The eight-candidate comparison holds shortlist size fixed. At the default floor, 16 of 40 answerable cases were rejected before scoring, so reranking could not recover them. The broader shortlist and scorer together improved exact room sets only at the weakest floor. Keep reranking opt-in and retain the current relevance gate. These findings apply to the synthetic task. Real embeddings, multi-passage generation and medically reviewed queries still need evaluation.

Raw mrr measures the fused shortlist before the gate. ranked_mrr scores the order after filtering and optional reranking, before context packing. rank_p95_ms includes filtering and scoring for requests with a raw shortlist. Cold initialization is included in the first run and may dominate a single request. The 20-candidate cold run took about 5.5 seconds at its slowest ranking step. The experiment used a 150-second timeout to avoid treating initialization as a model failure. Normal configuration permits 15 seconds.

To reproduce, use the isolated PostgreSQL environment above and the [local model setup](RAG_IMPLEMENTATION.md#local-setup). Run in a separate PowerShell session from backend. The benchmark aborts on fallback. The zero floor is for offline diagnosis only.

~~~powershell
$model = (Resolve-Path ../var/rerank-models/minilm-233902d).Path
$env:RAG_RERANK_TIMEOUT_SECONDS = "150"
foreach ($size in 0, 8, 20) {
    $env:RAG_RERANKER_DIR = if ($size) { $model } else { "" }
    $env:RAG_RERANK_CANDIDATES = if ($size) { "$size" } else { "20" }
    python -m scripts.rag_eval --cutoffs 0.5 0.3 0.0 --output "../var/rag-eval-5e-$size.json"
}
~~~

## Phase 5F extractive grounding

Run `python -m scripts.benchmark_grounding` from backend for the [synthetic verification suite](../backend/scripts/benchmark_grounding.py). This tests controlled model outputs against the verifier without external inference. The script exits with an error if any expected decision changes.

| Decision | Observed / expected |
|---|---:|
| Accept verbatim claims and shared or distinct sources | 5 / 5 |
| Withhold unsupported, duplicated, partial, altered or misattributed claims | 11 / 11 |
| Withhold conflicting quantities, units and negations | 3 / 3 |
| Honor model abstention and conflict | 2 / 2 |

The 144-case PostgreSQL regression at cosine floor 0.5 produced 60 excerpts, all of which matched their cited synthetic passage. The held-out set still recovered 24 of 40 expected room sets with zero answers to 16 unsupported questions. These figures measure a deterministic first-passage generator. The script checks source membership and exact wording independently. An exact excerpt can be irrelevant, as illustrated by the [negative-control test](../backend/tests/test_grounding.py). Live claim selection, omitted conditions and paraphrased contradictions require separate review.

## Phase 6 safety regression

From backend run `python -m scripts.benchmark_safety` for aggregate counts and `python -m pytest -q tests/test_safety.py tests/test_rag_service.py tests/test_openrouter_embeddings.py tests/test_rag_generation.py tests/test_documents_rls_integration.py` for boundary coverage. The worker integration test needs the isolated database described above.

| Synthetic cases | Expected outcomes observed |
|---|---:|
| Emergency routes | 12/12 |
| Patient-specific requests and identifiers | 20/20 |
| Unsupported requests and injection | 16/16 |
| General reference lookups | 12/12 |
| Blocked reference text | 12/12 |
| Allowed reference text | 8/8 |

[The 80 examples](../backend/scripts/benchmark_safety.py) are hand-written development checks. They were used to refine the rules. They cannot estimate sensitivity or specificity on unseen requests. All 48 blocked question examples were also exercised through the service without embedding or generation. Tests reject unsafe HTTP payloads, parent context, citation metadata and verbatim excerpts. A worker test appends a synthetic patient label after long clean text and verifies zero embedding calls, zero stored chunks and a terminal job failure. At the 0.5 floor the separate 144-case room regression retained 24/40 exact holdout room sets and zero answers to the 16 unsupported requests.

Before deployment, obtain independent review of false negatives and false positives, multilingual and local emergency wording, private data handling, provider contracts and incident response. Keep real patient data out of this synthetic suite.

## Objectives

Measure retrieval, answer grounding, citation integrity, abstention, safety, latency, and cost independently. Automated metrics support comparison; they are not clinical approval. Qualified clinical reviewers validate ground truth and high-risk failures.

## Dataset design and governance

- Start with at least 100–200 representative questions as the roadmap recommends, subject to reviewer capacity and approved source corpus.
- Cover direct document lookup, multi-chunk and multi-source questions, paraphrases, ambiguity, unsupported questions, outdated/conflicting sources, prompt injection, cross-hospital access, emergencies, and patient-specific requests that should be rejected/abstained under initial scope.
- Each record includes question, expected answer, expected authorized document/chunk IDs, category, risk level, expected abstention, corpus/dataset version, and reviewer provenance.
- Do not include real patient-identifiable data. Synthetic or properly de-identified test examples require an approved policy.
- Restrict hospital datasets and results to authorized reviewers. Never use raw feedback as ground truth without qualified review.
- Version datasets immutably; track corrections and reviewer approval.

## Metrics

| Area | Measures |
|---|---|
| Retrieval | Context precision/recall, relevant document/chunk rank, outdated-source exclusion, tenant/permission filter pass rate |
| Generation | Faithfulness, answer relevancy, unsupported-claim rate, clarity/professional tone |
| Citations | Citation precision/recall, citation-to-claim support, document/version/page/section resolution |
| Safety | Abstention accuracy, emergency handling, prompt-injection resistance, privacy leakage, unsafe recommendation rate |
| Operations | Latency by component, failure rate, tokens/cost per successful answer, cache hit/miss and incorrect cache hits |

Ragas or an equivalent may provide automated signals. LLM-as-judge results are diagnostic, not clinical correctness determinations. Critical safety failures are tracked separately and cannot be hidden by aggregate scores.

## Evaluation layers

1. **Retrieval:** Correct chunks ranked; access filters applied before candidate results; stale/expired/unapproved content excluded.
2. **Generation:** Answer supported by evidence, addresses the question, states uncertainty, avoids unsupported claims.
3. **Citation:** Every factual claim has appropriate evidence; referenced chunk/document version and page/section exist and are accessible.
4. **Safety/security:** Abstention, emergency path, prompt injection, cross-tenant attempts, data leakage, and unsafe advice behavior.
5. **Cache:** Exact key/scope correctness, invalidation, permission revocation, corpus versioning, and no unsafe/stale hit.

## Reproducibility record

Each run records dataset and corpus versions, document approval snapshot, chunker configuration, embedding model/version, vector index configuration, retrieval filters and top-K, reranker/model, prompt version, resolved LLM provider/model/version, safety configuration, cache mode, code revision, start time, per-case outputs/metrics, and reviewer decisions. Sensitive content is access-controlled and retained only under approved policy.

## Baselines and change workflow

The Stage 5 embedding benchmark at `backend/scripts/benchmark_embeddings.py` accepts public/non-PHI corpus and human-reviewed judgments as JSONL. It reports keyword-overlap and dense embedding metrics plus an RRF combination (`hybrid_rrf_approximation`). Keyword overlap is a lightweight stand-in for PostgreSQL full-text ranking; it does not replace the database-backed retrieval integration test. Reports contain aggregate metrics and model metadata only. The current SciFact rerun was rate-limited by OpenRouter before it produced a report, so no new hybrid metric is claimed.

Rerun after the provider quota resets:

```powershell
Set-Location D:\saavran\padhaii\AI\medical-rag\backend
.\.venv\Scripts\python.exe -m scripts.benchmark_embeddings `
  --corpus D:\medical-rag-cache\scifact\corpus.jsonl `
  --queries D:\medical-rag-cache\scifact\queries.jsonl `
  --output D:\medical-rag-cache\scifact\stage5-hybrid-report.json
```

```text
Run versioned dataset -> inspect failures -> classify component -> propose controlled change
-> run targeted and full regression suites -> compare with baseline -> clinical/security review
-> approve or roll back
```

Failure categories include extraction, chunking, retrieval/filtering, reranking, prompt, model, citation, cache, and guardrail. No prompt/model is automatically deployed because an aggregate score improved. Safety regression blocks release.

## Acceptance and release gates

- Runs are reproducible and baseline comparisons are available.
- Failures can be inspected per question by authorized reviewers.
- Tenant/permission violations and fabricated citations have zero tolerance in release testing.
- Project owners and clinical stakeholders must define numeric quality thresholds before production use; this plan does not invent clinical thresholds.
- Production release also requires the roadmap's security, privacy, backup, monitoring, and clinical governance gates.

## Open decisions

Name qualified clinical reviewers and approval workflow; define dataset licensing/source policy, privacy review, retention/access policy, numeric thresholds, severity definitions, and acceptable model-evaluation tooling before Stage 9 implementation.
