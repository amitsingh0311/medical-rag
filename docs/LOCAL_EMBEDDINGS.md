# Local embeddings and worker reliability

[Phase 17 answer reliability](ANSWER_RELIABILITY.md) covers local extractive QA, numbered evidence selection, the eight-case evaluation and remaining OpenRouter limitations.

The default development configuration runs the quantized CPU version of all-MiniLM-L6-v2. OpenRouter remains configured for answer generation. A chat request can transmit the question and retrieved passages and consume quota. Use synthetic or public material only. There is no automatic fallback to paid embeddings.

## First setup

From the repository root, with Python and Docker available, run the following once before starting the stack.

```powershell
Push-Location backend
python -m scripts.install_minilm
Pop-Location
docker compose up -d --build
docker compose ps
```

The installer verifies the SHA-256 hashes in [the manifest](../backend/app/core/minilm.py) and downloads missing files from the pinned [MiniLM repository](https://huggingface.co/sentence-transformers/all-MiniLM-L6-v2/tree/1110a243fdf4706b3f48f1d95db1a4f5529b4d41). Compose mounts the ignored .local-models/minilm directory read-only. For existing installations copy just EMBEDDING_MODEL_NAME, EMBEDDING_MODEL_REVISION and EMBEDDING_DIMENSIONS from .env.example into .env. Preserve secrets and database settings. Restart both services together.

## Retrieval behavior

The worker and API share a tokenizer and CPU encoder configuration. The encoder splits input into windows of at most 256 tokens, sums the token representations across windows and L2 normalizes the result. Each chunk produces one 384-dimensional vector. Long passages can dilute short evidence. Test retrieval on representative questions before drawing conclusions about quality.

Dense ranking checks model, revision and vector dimensions. Cache keys include these settings. Existing vectors stay in the database. A model change requires reprocessing old content for dense retrieval. Creating a new document version requires another review. No background migration or automatic approval occurs. Older OpenRouter benchmark results do not measure this model.

## Verify without using OpenRouter

1. Sign in with a permitted account and open [Documents](http://localhost:5173/app/documents).
2. Select a library with an explicit access grant. Upload [the synthetic policy](synthetic-visitor-policy.txt) as a new document.
3. Check that processing reaches review. An authorized reviewer can approve the version. Stop here to avoid generation calls.
4. For a separate live generation check, open [Chat](http://localhost:5173/app/chat) and select the authorized library. Ask "What are general visiting hours?" Inspect the cited text for 4 PM to 6 PM. An unsupported question about parking fees should abstain. Each chat may use provider tokens.

The worker health probe checks a deadline refreshed by successful queue polls and bounded by the processing timeout during jobs. A healthy worker can still report an individual job failure. API readiness covers PostgreSQL and Redis. Neither probe calls OpenRouter or validates generation.

For offline tests, run `python -m pytest tests/test_local_encoder.py -q` from backend with the project dependencies installed. The ranking test uses three questions and repeats them with the relevant text beyond the first window. These are six regression checks on three intents. They do not estimate clinical accuracy.

## Retrieval evaluation

The [offline report](LOCAL_EMBEDDING_RESULTS.json) uses all 20 passages from scripts/rag_eval/dataset.py and the 42 answerable holdout questions returned by cases(extended=True). Each passage ID is its numeric topic index as a string. Relevant IDs come from case.expected. The other 18 holdout questions require abstention and have no target passage, so they are excluded from this ranking benchmark.

| Method | Recall@1 | Recall@3 | MRR |
|---|---:|---:|---:|
| Keyword overlap | 71.43% | 83.33% | 0.8544 |
| Local MiniLM | 64.29% | 83.33% | 0.8277 |
| Reciprocal rank fusion | 61.90% | 85.71% | 0.8232 |

For each query, divide the count of relevant passages in the first three by the count of all expected passages. Average those fractions over 42 queries. The hybrid result is 36 / 42 in summed fractional credit. It gains 2.38 percentage points over the individual rankings at three passages but loses 9.52 points against keyword overlap at one passage. MRR averages the reciprocal rank of the first relevant passage. The keyword implementation approximates full-text search. These numbers measure offline retrieval only and cannot be compared directly to the earlier 60-case task success score.
