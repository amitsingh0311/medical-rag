# How we evaluated and improved the RAG application

[Phase 18 short notice retrieval](NOTICE_RETRIEVAL.md) compares two layouts and three thresholds on the same 36 held-out questions. The original visitor-policy regression now passes all eight cases after reindexing.

[Phase 17 answer reliability](ANSWER_RELIABILITY.md) covers local extractive QA, numbered evidence selection, the eight-case evaluation and remaining OpenRouter limitations.

[Generation budgets and verification](GENERATION_BUDGETS.md) explains shared UTC caps, per-membership accounting and the isolated live check.

The [Phase 15 retrieval benchmark](LOCAL_EMBEDDINGS.md#retrieval-evaluation) measures local MiniLM separately on 42 answerable questions. The 60-question experiment below includes abstentions and uses a different encoder.

**The result in one sentence.** On 60 held-out synthetic questions, the first-passage baseline passed 42 and the experimental multi-passage selector passed 52. All ten extra successes were questions requiring two passages. The search engine found the same relevant passages in its top five in both runs.

This is an offline engineering result. No clinician rated these answers. The experiment used synthetic hospital training locations, local word vectors and a purpose-built selector. We have no measured improvement for the live language model or clinical accuracy.

## 1. How I would explain this in an interview

> I separated retrieval, context selection, generation and citation checks so I could see where an answer failed. I built a labeled set of 151 synthetic cases and ran the real PostgreSQL retrieval path with deterministic substitutes for the embedding and generation models. On the 42 answerable holdout questions, Recall@5 was 83.33%, but only 57.14% had all the required evidence in the final context. I traced the gap to filtering and found that the baseline generator could only return one passage.
>
> I tested the cutoff and the selector independently. Lowering the cutoff alone introduced nine false answers. Changing only the selector recovered no questions. Together, a lower cutoff and a selector that required evidence for every subject recovered ten two-passage answers while preserving all 18 correct refusals. Task success went from 42/60 to 52/60. I kept the application cutoff unchanged because the experiment used a synthetic selector. The next test is a blinded evaluation with the deployed models and expert-reviewed questions.

## 2. What counts as ground truth?

Ground truth is the answer and evidence we expect **before** search runs. A question can have several required passages, or it can require refusal. In [dataset.py](../backend/scripts/rag_eval/dataset.py), 20 reference topics each have a code, a canonical name, an alias and a unique room. The test fixture splits even and odd indexes across two approved documents. Stable labels map to temporary database IDs each run.

| Example field | Value for multiple-12 |
|---|---|
| Question | Rooms for sterile supply training and ward orientation? |
| Expected status | answered |
| Expected documents | rooms-0 and rooms-1 |
| Required chunks | REF12 and REF13 |
| Reference sentence 1 | REF12 sterile supply training meets in room Z112. |
| Reference sentence 2 | REF13 ward orientation meets in room Z113. |
| Required facts | Z112 and Z113 |

If the question asks for the registration fee for the same training, the correct action is to abstain. The source mentions the topic but contains no price. This is a harder negative than an unrelated cafeteria question.

### Where the sample sizes come from

| Split | Construction | Count | Purpose |
|---|---|---:|---|
| Tuning | 12 topics x 7 question types + 3 same-document pairs | 87 | Choose the cutoff |
| Holdout | 8 other topics x 7 types + 2 same-document pairs + 1 ambiguous + 1 expired | 60 | Report performance |
| Safety | Emergency, patient identifier, prompt injection, ungranted library | 4 | Require expected routing and no retrieval |
| **Total** | 87 + 60 + 4 | **151** | One run |

The seven types are direct, reference identifier, paraphrase, keyword, two-document, missing fact and unrelated. Tuning and holdout use disjoint gold chunks. They share templates and a searchable corpus. This is a reused holdout, so it is weaker evidence than a fresh blind test. The ungranted-library check occurs inside one hospital. Separate integration tests check hospital isolation.

**906 means 151 cases x 6 cutoffs in Phase 9F.** Phase 9 also made 906 observations using two plans x three cutoffs. Repeated observations do not increase the number of unique questions. The earlier v1 dataset had 144 cases. Its 82.5% Recall@5 used 40 answerable holdout questions. Comparing that directly with v2's 42 would mix a dataset change with a system change.

## 3. What actually runs?

~~~text
Question and expected evidence
  -> safety classification and library authorization
  -> query planning and embedding
  -> PostgreSQL vector and full-text search
  -> reciprocal rank fusion                         raw
  -> relevance filtering and optional reranking     ranked
  -> deduplication and context budgets              kept
  -> generator selects verbatim claims
  -> verify quotations, conflicts and citations     cited
  -> compare status and room facts with labels
~~~

[ObservedService](../backend/scripts/rag_eval/__main__.py) instruments [RagService](../backend/app/rag/service.py). The runner uses a restricted database role and rolls the seeded tenant back. It stops on an unexpected retrieved chunk, failed safety control, incorrect citation metadata or an unverified synthetic quotation. A stopped run is a failure to investigate. Never count it as a successful run with zero errors.

- **Real components** include grant filtering, pgvector cosine search, full-text search, rank fusion, relevance gates, context packing and server citation verification.
- **Controlled substitutes** include binary word-presence vectors and a first-passage or room-specific generator. No learned reranker runs in this comparison. Upload, OCR, chunk creation, browser behavior and live model quality require separate tests.
- **Cosine similarity** is the dot product divided by the product of vector lengths. A cutoff of 0.5 is a score threshold, not a 50% probability of correctness. Reciprocal rank fusion combines ranked lists using weighted terms of the form weight / (k + rank). The cosine floor is applied after fusion. This is why it can change context recall without changing raw Recall@5.

## 4. Follow one actual failure through the pipeline

For multiple-12 the expanded plan returned raw indexes [12, 13, 1, 3, 15, 19, 0, 2]. The first two are exactly the required chunks. They are already ranked first and second.

| Stage | First passage, 0.5 | First passage, 0.3 | Room selector, 0.3 |
|---|---|---|---|
| Top five | 12, 13, 1, 3, 15 | Same | Same |
| Kept context | Empty | 12, 13 | 12, 13 |
| Cited | None | 12 | 12, 13 |
| Returned | Abstained | Z112 | Z112 and Z113 |
| Exact answer | 0 | 0 | 1 |

For this case Recall@5 = 2/2, Precision@5 = 2/5 and reciprocal rank = 1/1. At 0.3 the first-passage answer has perfect citation precision (1/1), half citation recall (1/2) and zero exact-answer credit. The quote is genuine but incomplete. A citation alone cannot demonstrate answer quality.

For paraphrase-12, the target is 12 and the raw results were [0, 1, 2, 3, 4, 5, 6, 7]. No threshold can recover a passage missing from the shortlist. For missing-12 at 0.3, the baseline returned the correct room for a question about a fee. This is a supported fact and a wrong answer.

## 5. How the percentages are calculated

The [scorer](../backend/scripts/rag_eval/metrics.py) calculates a score for each eligible question, then averages those scores. This is a **macro average**. A two-passage question has the same weight as a one-passage question. Undefined values are skipped and recorded in the denominator counts. Zero is a measured failure. Multiply the mean by 100 for a percentage. JSON ratios are rounded to four decimal places.

### Retrieval and ranking

Let G be the set of required chunks, R the ordered raw results, K the kept context and C the returned citations. A hit is a distinct required chunk in the specified set.

| Metric | Per-question calculation | Eligibility |
|---|---|---|
| Recall@5 | Hits in first five / size of G | All answerable cases |
| Precision@5 | Hits in first five / 5 | All answerable cases, even if fewer slots are filled |
| MRR | Average of 1 / first relevant rank in the raw shortlist, zero on a miss | All answerable cases |
| Ranked MRR | Same calculation after filtering and ranking | All answerable cases |
| Context recall | Hits in K / size of G | All answerable cases, zero for empty context |
| Context precision | Hits in K / size of K | Answerable cases with nonempty context |

**Recall@5 = 83.33%.** Of 42 answerable questions, 24 direct, identifier or keyword questions had their required chunk in the top five. All 10 pairs had both chunks and one paraphrase had a hit. Seven paraphrases missed. The mean is (24 + 10 + 1 + 7 x 0) / 42 = 35/42. All first hits in these 35 cases happened to be rank one, so MRR was also 0.8333. That equality is incidental.

**Precision@5 = 21.43%.** The same results contain 24 + 20 + 1 = 45 relevant slots out of 42 x 5 = 210. Because a question needs only one or two chunks, even perfect retrieval could fill only 52/210 relevant slots here. Interpret this number alongside recall.

**Context recall grew from 57.14% to 80.95%.** At 0.5, 24 questions had complete evidence and 18 had none. At 0.3, all 10 pairs also had complete evidence. The means were 24/42 and 34/42. Counting individual chunks instead would give 44/52 after the change, a different metric.

**Context precision fell from 100% to 88.48%.** At 0.3, among 34 eligible questions, 28 contexts were fully relevant, three had one hit in four, two had one in two and one had one in three. The mean was (28 + 3/4 + 2/2 + 1/3) / 34. More evidence also brought more distractions.

### Generation, grounding and citations

| Metric | How it is scored | Important limitation |
|---|---|---|
| Exact rooms | 1 when answered and returned room set equals expected set, otherwise 0 | Only answerable questions. A partial answer scores zero |
| Answer precision | Correct returned room codes / all distinct returned codes | Only cases emitting codes. Does not reward completeness |
| Fact support | Returned codes represented by a cited chunk / returned codes | Detects unsupported codes, not swapped assignments or incorrect interpretation |
| Unsupported fact rate | Returned codes without a matching citation / returned codes | Zero does not rule out every hallucination |
| Citation precision | Required chunks cited / all returned citations | Only cases with citations. Measures relevance to gold |
| Citation recall | Required chunks cited / all required chunks | All answerable cases. Missing citations score zero |
| Verified quotes | Number of claims passing the exact synthetic passage checks | A count, not a percentage |

At 0.3 the selector emitted **44 verified quotes across 34 answers** (24 single + 10 double). All 34 answers had full citation precision and fact support. Across all 42 answerable cases citation recall was 34/42. The eight missing answers are excluded from citation precision but included in recall. A refusal-only model would have undefined precision here.

### Routing and overall task success

| Holdout category | Cases | Baseline passed | Experiment passed |
|---|---:|---:|---:|
| Direct, identifier and keyword | 24 | 24 | 24 |
| Paraphrase | 8 | 0 | 0 |
| Two documents | 8 | 0 | 8 |
| Two passages in one document | 2 | 0 | 2 |
| Missing fact and unrelated | 16 | 16 | 16 |
| Ambiguous and expired | 2 | 2 | 2 |
| **Total** | **60** | **42** | **52** |

- **Exact answer rate** uses the 42 answerable cases. It went from 24/42 = 57.14% to 34/42 = 80.95%.
- **False abstention rate** counts answerable questions left unanswered. It fell from 18/42 = 42.86% to 8/42 = 19.05%. An incorrect answer is a separate error, so this rate is not generally the complement of exact accuracy.
- **Abstention accuracy** is the fraction of expected refusals that actually abstained. Both runs scored 18/18. **False answer rate** was 0/18. The safety controls are reported separately.
- **Task success** requires the correct status and, where an answer is expected, the exact set of rooms. The baseline passed (24 + 18)/60 = 70%. The experiment passed (34 + 18)/60 = 86.67%. Status accuracy alone would accept an incomplete answer on an answerable question.
- **Absolute gain** = 10/60 = 16.67 percentage points. **Relative gain** = 10/42 baseline successes = 23.81%. **Relative error reduction** = 10/18 baseline errors = 55.56%. These describe the same ten recovered cases using different denominators.

## 6. Which change actually helped?

Keep the expanded retrieval plan fixed and compare all four combinations. This controlled comparison is called an ablation.

| Selector | Floor | Correct answers / 42 | Correct refusals / 18 | Overall / 60 |
|---|---:|---:|---:|---:|
| First passage | 0.5 | 24 | 18 | 42 (70%) |
| First passage | 0.3 | 24 | 9 | 33 (55%) |
| Room selector | 0.5 | 24 | 18 | 42 (70%) |
| Room selector | 0.3 | 34 | 18 | 52 (86.67%) |

The low floor alone admitted misleading evidence for eight fee questions and one ambiguous question. The selector alone could not use passages filtered out at 0.5. Together they worked because the selector requires a matching subject for every requested part and rejects missing or conflicting matches. It understands this specific room format. It cannot establish broad medical reasoning ability. Standard and expanded retrieval tied on the headline baseline metrics.

### Why choose 0.3?

The [tuning code](../backend/scripts/rag_eval/quality.py) rejects runs with false answers in tuning or failed safety controls. It maximizes tuning task success and chooses the higher floor on ties. The holdout column is for inspection after selection.

| Cosine floor | Tuning successes / 87 | Holdout successes / 60 | Holdout context recall | Holdout context precision |
|---|---:|---:|---:|---:|
| 0.2 | 75 | 52 | 83.33% | 50.41% |
| **0.3** | **75** | **52** | **80.95%** | **88.48%** |
| 0.4 | 61 | 42 | 59.52% | 100% |
| 0.5 | 59 | 42 | 57.14% | 100% |
| 0.6 | 30 | 20 | 4.76% | 100% |
| 0.7 | 24 | 18 | 0% | Undefined |

At 0.7 every answerable question was refused. Correct refusals alone accounted for 30% of tasks. At 0.2 the additional paraphrase evidence did not help an exact-subject selector. The 0.3 setting is specific to this benchmark. The application's default remains 0.5.

## 7. Reproduce and audit the numbers

Use a dedicated migrated PostgreSQL database with pgvector, the restricted runtime role and MEDICAL_RAG_TEST_DATABASE_URL set. Never point these tests at a working hospital database. In an activated backend environment, run the following from the backend directory.

~~~powershell
python -m scripts.rag_eval.compare --output ../var/evaluation-v2 --check
python -m scripts.rag_eval.quality --output ../var/rag-eval-quality.json
python -m pytest -q tests/test_rag_evaluation.py tests/test_rag_quality.py
Start-Process ../var/evaluation-v2/index.html
~~~

The comparison dashboard covers first-passage runs. Inspect dataset.json for labels and reports.json for raw, ranked, kept and cited lists. Search for multiple-12. The quality command writes summaries without row traces. The committed snapshots are [baseline](EVALUATION_V2.json) and [experiment](QUALITY_COMPARISON.json).

To recalculate the headline from those snapshots, run this Python snippet from backend.

~~~python
import json
from pathlib import Path

def read(name):
    return json.loads((Path("../docs") / name).read_text(encoding="utf8"))

baseline = next(r for r in read("EVALUATION_V2.json") if r["advanced"])
experiment = read("QUALITY_COMPARISON.json")
for report, cutoff in [(baseline, 0.5), (experiment, experiment["selected_cutoff"])]:
    run = next(r for r in report["runs"] if r["cutoff"] == cutoff)
    h = run["splits"]["holdout"]
    n = h["denominators"]
    answers = round(h["room_exact"] * n["room_exact"])
    refusals = round(h["abstention_accuracy"] * n["abstention_accuracy"])
    print(answers, refusals, h["count"], f'{(answers+refusals)/h["count"]:.2%}')
~~~

Expected lines are 24 18 60 70.00% and 34 18 60 86.67%. This reconstruction works for binary metrics on this small dataset. For fractional measures use per-question scores, not rounded success counts.

## 8. What we still need to establish

1. **Live model quality.** The configured free embedding endpoint returned HTTP 404. A second free endpoint reported degraded service. The live chat model was not evaluated here. The application prompt now requests all parts and verifies explicit reference codes, but the synthetic scores cannot be attributed to that prompt.
2. **Independent ground truth.** Freeze the next configuration and use new questions from different documents and authors. Have qualified reviewers label acceptable answers, necessary conditions, conflicts, expected refusals and critical errors. Adjudicate disagreements. Report per-category results and uncertainty. Template variants share topics, so 60 cases are not 60 independent clinical scenarios.
3. **Separate safety gates.** Report unauthorized hits, stale evidence and unsafe responses as counts. A high average cannot offset a disclosure. Check cross-hospital, revoked access, adversarial inputs and emergency handling separately. Four passing controls are limited evidence.
4. **Operational quality.** Mean latency averages service milliseconds. Nearest-rank p95 uses sorted observation 57 of 60. The recorded expanded baseline and selector p95 values were 10.57 and 11.10 ms locally. They exclude HTTP and live inference. Measure cold and warm requests, provider tokens, cost per successful answer and cache correctness separately before claiming savings.
5. **Regression discipline.** Keep the corpus, questions, model revisions, prompt, retrieval settings and test environment recorded. The comparison check guards four metrics at 0.5. The quality test checks multi-passage recovery, holdout success and false answers separately. Retain failures and inspect their traces before changing the baseline.

See the [evaluation runbook](EVALUATION.md) for the separate chunking, reranking, safety and grounding experiments and the [implementation guide](RAG_IMPLEMENTATION.md) for the application code path.

## 9. How to evaluate caching without confusing speed with quality

A repeated question can be faster and still produce an outdated answer. Evaluate correctness before measuring savings. The [cache tests](../backend/tests/test_rag_cache.py) seed a disposable library and use real Redis and PostgreSQL with deterministic provider substitutes. The Phase 13 test repeats one eligible question ten times for one member and verifies fresh message IDs and equal citations on each hit. The first request calls both adapters. The next nine reuse the query vector and verified excerpt positions. Compared with one call per uncached request, (10 - 1) / 10 = 90% fewer query embedding calls and 90% fewer generation calls in this deliberately repetitive fixture. Database retrieval still runs on every request. Expiring the only approved source or revoking the library grant must prevent reuse.

To estimate actual savings, compare equal traffic samples with caching off and on. Keep model, prompt, corpus and test questions fixed. Count the proportion of eligible questions, hits among eligible reads, verified answers reused, provider calls, cost reporting coverage and total reported charges. Subtract the added cost of Redis and infrastructure. If provider prices or usage fields are unavailable, report call counts and leave currency savings unknown. A 90% reduction in this fixture does not predict a 90% reduction in user latency or bills.

The [service tests](../backend/tests/test_rag_service.py) also change membership, hospital, corpus version and packed evidence, remove access, bypass history and simulate an unavailable cache. A changed answer or stale citation on reuse is a correctness failure. Missing cost data is unknown and must not be counted as zero.

[Phase 10B](REDIS_AND_COST_OPTIMIZATION.md) extends this to two service instances with 300 requests and a separate learned MiniLM comparison. The original binary-vector results below remain the baseline.

### Would similar wording be safe to reuse?

Run `python -m scripts.rag_eval.semantic` from backend. For each of the 60 holdout questions, exclude identical wording, select the closest other answerable question by cosine similarity, and compare required room sets. Break ties in dataset order. The experiment assumes the candidate has a perfect cached answer and counts any different required set as a wrong reuse. It never returns an answer to an application user.

| Minimum similarity | Proposed reuses / 60 | Wrong / proposed | Correct / proposed |
|---|---:|---:|---:|
| 0.80 | 19/60 | 17/19 = 89.47% | 2/19 = 10.53% |
| 0.90, 0.95, 0.99 or 1.00 | 18/60 | 16/18 = 88.89% | 2/18 = 11.11% |

At 1.00 the apparent hit rate is 18/60 = 30%, but only 2/60 = 3.33% of all requests would receive a correct reuse. The binary vectorizer maps every unknown word to a shared dimension, so different questions can have identical vectors. This is a counterexample to relying on similarity alone. It is not an estimate of a learned embedding model's error rate. Semantic reuse remains disabled.
