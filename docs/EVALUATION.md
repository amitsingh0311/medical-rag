# RAG Evaluation Framework

**Status:** Stage 5 retrieval benchmark extension implemented; full evaluation framework remains planned for Stage 9.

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
