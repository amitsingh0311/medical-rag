# Answer reliability and local QA

[Phase 18 short notice retrieval](NOTICE_RETRIEVAL.md) compares two layouts and three thresholds on the same 36 held-out questions. The original visitor-policy regression now passes all eight cases after reindexing.

## Active workspace

This development workspace uses RAG_ANSWER_MODE=local with local MiniLM embeddings. Uploads and chat questions in this configuration use no OpenRouter inference. There is no automatic remote fallback. The committed example remains set to openrouter for existing deployments. Changing the mode does not change the embedding index. The cache scope includes the mode and prompt.

For a fresh local installation, install backend dependencies, set RAG_ANSWER_MODE=local in the repository .env, retain the local embedding settings and run the following from the repository root.

```powershell
Push-Location backend
python -m scripts.install_minilm
python -m scripts.install_minilm --qa
Pop-Location
docker compose up --build -d backend document-worker
```

The installer pins and verifies the [quantized TinyRoBERTa SQuAD2 model](https://huggingface.co/weakit-v/tinyroberta-squad2-onnx/tree/c41ae84c58896901a6dcf3a4ecbc1f2d91c8bfd1) and its tokenizer. Compose mounts the files read-only. If weights are missing or invalid, generation fails closed. For manual testing upload the [synthetic visitor policy](synthetic-visitor-policy.txt) to a granted library, approve the version with an authorized account and select that library in chat. Use public or synthetic content only.

## Two answer paths

Both paths run after screening, grant checks, retrieval, relevance filtering and context packing. Both use the same quote verifier and citation resolver.

- [Local QA](../backend/app/rag/local_qa.py) finds a span of up to 32 tokens. Its score is the best start plus end logits minus the null start and end logits. A margin of 8 is a conservative development heuristic, not a probability. The server returns the complete containing statement only when one distinct statement qualifies. It abstains for oversized inputs above 512 tokens per question/passage pair, ambiguous matches and unsupported question shapes. This reader targets short English questions beginning with what, when, where, who, how much or how many. It cannot reliably combine multiple facts, interpret complex exceptions or ensure a quote answers the intended question.
- [OpenRouter](../backend/app/rag/generation.py) receives numbered statements instead of database UUIDs. A valid selection looks like `{"status":"answered","selections":[1]}`. The server maps each number back to the exact original quote and chunk. The decoder rejects malformed JSON, invalid schema, truncated completions, duplicate or out-of-range numbers and contradictory status/selection combinations. Diagnostic logs contain a failure category without completion text. A missing finish reason is tolerated for compatibility. A valid structure alone does not prove relevance.

The earlier free-router response passed HTTP transport but failed structured validation. Its precise cause is unknown. A separate Phase 17 probe to a free Liquid endpoint returned HTTP 400 before any answer could be verified. It supplied no confirmed token total. The test reserved capacity under an isolated 5,000-token limit, then stopped without retries. The rejected endpoint was not adopted. Remote generation remains unverified and can consume quota if enabled.

## Offline service evaluation

The test extracted the synthetic visitor policy, chunked it and seeded an approved source and a separate ungranted source in disposable PostgreSQL. It used the service directly with local MiniLM, local QA and no API key. Each answer required the expected fact plus one citation to the authorized source. Each unsupported question required abstention with no citations. This exercises retrieval through response validation, excluding browser sign-in, upload and reviewer actions.

| Question | Expected | Observed |
|---|---|---|
| What are general visiting hours? | 4 PM to 6 PM | Correct with citation |
| Where is the cafeteria? | Third floor | Abstained |
| How many visitors may enter at a time? | Two visitors | Abstained |
| When is the pharmacy open? | Around the clock | Correct with citation |
| What are the parking fees? | Abstain | Abstained |
| How much does a general visiting hours pass cost? | Abstain | Abstained |
| What is the cafeteria menu? | Abstain | Abstained |
| Where is the restricted archive? | Abstain | Abstained |

Task success was (2 + 4) / 8 = 75%. Supported-answer coverage was 2 / 4 = 50%. Correct abstention was 4 / 4. The cafeteria and visitor-count questions scored approximately 0.324 and 0.352 against the combined passage, below the 0.5 cosine floor. The local reader selected an answer when given that passage directly. Evaluate smaller topic-specific chunks on an independent set before changing the relevance gate.

This small development check shares questions with development tests. It cannot establish clinical accuracy or be compared directly with the 60-question room-location benchmark. The [regression tests](../backend/tests/test_local_qa.py) additionally check a denied library selector and unsupported question shapes.
