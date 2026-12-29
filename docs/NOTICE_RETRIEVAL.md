# Phase 18 — Short notice retrieval

## Decision

For short operational notices, embed complete lines separately and keep the full notice as shared reading context. This workspace enables RAG_NOTICE_FLOOR=0.35 with local MiniLM and local TinyRoBERTa. The usual 0.50 minimum remains in effect for other chunks and the OpenRouter path. The repository example leaves this option off. No provider credits were needed for this experiment.

The [chunker](../backend/app/documents/chunking.py) groups within a page, section and table boundary. The new path accepts non-table groups with up to 16 blocks, 3 to 16 nonempty lines, at most 3,000 characters of block text and at most 320 estimated tokens before the section prefix. A short introductory heading may stay in the parent only. Each remaining line needs at least three words and terminal punctuation. This is a layout heuristic. It does not infer semantic topic boundaries from arbitrary prose.

The [service](../backend/app/rag/service.py) recognizes an exact line within a qualifying parent. It keeps the full parent once per version in the reading context, or skips that hit if the parent cannot fit. The model still has to find a supported statement. Membership, library, version, expiry and citation checks remain in place. The new layout can increase vector count and storage. It created 12 children instead of three in each benchmark split.

## Method

[Dataset](../backend/scripts/rag_eval/notices.py) · [Runner](../backend/scripts/rag_eval/notices_eval.py) · [Raw counts](NOTICE_EVALUATION.json)

Each split contains 12 distinct synthetic facts arranged as three pages of four facts. Each fact has a direct question, a paraphrase and a related question about information the notice omits. The 36 tuning and 36 held-out questions use different facts. One held-out paraphrase was screened as patient-specific before embedding. It stays in the denominator as a miss. The evaluator was corrected to handle that screening outcome, and the question and selection rule were retained.

The tuning grid has 2 layouts × 3 cosine floors × 3 keyword weights × 2 reranker settings = 36 configurations. Retrieval used PostgreSQL full-text search, pgvector, MiniLM embeddings and reciprocal rank fusion with k=60. Keyword weights 0.5, 1 and 2 and the local MiniLM cross-encoder produced the same aggregate first-hit and top-eight counts within each layout/floor pair. This small corpus cannot establish whether reranking helps larger collections. Keep the default weight for ordinary questions and reranking off. Identifier-specific weighting was not tested.

| Tuning layout | Cosine floor | Expected passage in top 8 / 24 | Unsupported queries with any hit / 12 | Difference |
|---|---:|---:|---:|---:|
| Packed | 0.50 | 9 | 6 | 3 |
| Packed | 0.35 | 19 | 10 | 9 |
| Packed | 0.60 | 2 | 2 | 0 |
| Line | 0.50 | 18 | 10 | 8 |
| Line | 0.35 | 21 | 12 | 9 |
| Line | 0.60 | 13 | 8 | 5 |

The tuning score subtracts the number of unsupported queries that passed retrieval from the number of answerable queries with the expected fact in the top eight. It penalizes unnecessary reader work. Ties favor more correct first hits, then the higher floor. At 0.35 both layouts scored 9. Line retrieval won the tie with 21 versus 19 correct first hits. This scoring choice gives each question equal weight. It is not a clinical risk model.

## Held-out service results

| Measure | Packed at 0.50 | Line at 0.35 |
|---|---:|---:|
| Expected fact retrieved in top eight | 8/24 (33.33%) | 19/24 (79.17%) |
| Exact cited answers to direct questions | 6/12 | 12/12 |
| Exact cited answers to paraphrases | 2/12 | 6/12 |
| Supported answer coverage | 8/24 (33.33%) | 18/24 (75.00%) |
| Unsupported questions reaching reader | 5/12 | 12/12 |
| Correct abstentions on unsupported questions | 12/12 | 12/12 |
| Incorrect answers returned | 0 | 0 |
| Overall task success | 20/36 (55.56%) | 30/36 (83.33%) |

Each answer must exactly match the expected sentence with one citation whose indexed content contains it. Correct abstentions require abstained status and no citations. The improvement is (30 − 20) / 36 × 100 = **27.78 percentage points** using unrounded counts. All six remaining misses were paraphrases. The lower floor sent seven more unsupported questions to the local reader. Although all were rejected, the sample is too small to estimate real-world false answer risk. The earlier room-location and visitor-policy experiments use different questions and cannot serve as the baseline for this result.

## Reproduce and deploy

Use a migrated, disposable PostgreSQL database with the application role in MEDICAL_RAG_TEST_DATABASE_URL. Install both pinned local models as described in [answer reliability](ANSWER_RELIABILITY.md) and provide the existing cross-encoder at var/rerank-models/minilm-233902d. Run from backend with the project environment active.

```powershell
$env:HF_HUB_OFFLINE='1'
$env:OMP_NUM_THREADS='2'
python -m scripts.rag_eval.notices_eval
```

The runner creates synthetic, explicitly granted fixtures in an uncommitted transaction, uses no OpenRouter key and rewrites the aggregate JSON report. Tuning evaluates retrieval. Only the baseline and selected configuration run answer verification on the holdout. The application workspace itself receives no benchmark documents.

To use the new layout set RAG_ANSWER_MODE=local and RAG_NOTICE_FLOOR=0.35 in the root .env and rebuild the API and worker together. New uploads use it automatically when eligible. Existing versions keep their original vectors. Upload and approve a new version to apply the layout to an existing notice. Clearing RAG_NOTICE_FLOOR restores the ordinary gate and chunking for future ingestions. It does not rewrite previous versions.
