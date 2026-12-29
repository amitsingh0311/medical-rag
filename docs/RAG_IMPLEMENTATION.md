# How Medical RAG answers a question

[Phase 18 short notice retrieval](NOTICE_RETRIEVAL.md) compares two layouts and three thresholds on the same 36 held-out questions. The original visitor-policy regression now passes all eight cases after reindexing.

[Phase 17 answer reliability](ANSWER_RELIABILITY.md) covers local extractive QA, numbered evidence selection, the eight-case evaluation and remaining OpenRouter limitations.

[How we evaluated and improved RAG](HOW_WE_EVALUATE_RAG.md) walks through the actual questions, formulas, percentages and limits of the 70% to 86.67% experiment.

**Phase 13 · Developer guide · Public or synthetic material only**

Retrieval-augmented generation (RAG) gives a language model selected passages at question time. Uploading a new policy changes the searchable collection without training the model. Two separate operations make this work. **Indexing** prepares passages ahead of time. **Answering** selects passages for one authorized request and asks a model to answer from them.

This guide describes the running implementation. [Pipeline design](RAG_PIPELINE.md) covers longer-term plans, including caching. [Evaluation](EVALUATION.md) covers the benchmark.

## Follow one synthetic example

Suppose an approved document called *Training Handbook*, version 3, contains the sentence “The simulation room opens at 08:00 on weekdays.” A staff member asks “When does the practice room open on weekdays?”

1. A vector search can connect “practice room” with “simulation room” even though those words differ.
2. A lexical search can find matching terms such as “weekdays”. PostgreSQL requires all retained query terms here, so the paraphrase may miss the lexical list entirely.
3. The service merges the rankings, checks relevance and sends qualifying passages to the generator.
4. The model can answer “The simulation room opens at 08:00 on weekdays.” It returns the passage UUID separately. The server supplies the title, version and available page or section.
5. If the question changes to “When does it close?”, the passage may still rank first. It says nothing about closing. The generator should abstain. A valid passage UUID alone cannot detect a fabricated closing time.

This is an illustrative trace. No live model scores were measured for this example.

## 1. From file to searchable evidence

~~~mermaid
flowchart LR
  A[Authorized upload] --> B[Stored version and job]
  B --> C[Extract text blocks]
  C --> D[Chunk by section and page]
  D --> E[Embed passages]
  E --> F[(PostgreSQL chunks)]
  F --> G[Vector search]
  F --> H[Full-text search]
~~~

| Step | Code | What happens |
|---|---|---|
| Upload | [Documents API](../backend/app/api/v1/documents.py) | Creates the version and queues processing. A successful upload alone does not authorize search. |
| Extraction | [extract_document](../backend/app/documents/processing.py) | Reads text PDFs, DOCX, TXT and Markdown. PDF blocks carry page numbers. DOCX top-level paragraphs and tables follow file order, so rows inherit the preceding heading. Empty cell positions keep separators. |
| Chunking | [structured_chunks](../backend/app/documents/chunking.py) | Builds searchable passages with a budget of 800 estimated tokens including the section path. Prose carries up to 80 estimated tokens across windows. Page, heading path and table boundaries reset overlap. |
| Embedding | [Worker](../backend/app/documents/worker.py) | Batches passages through the development embedding adapter with passage input type. An embedding is a list of numbers representing text for similarity search. The default length is 2,048. |
| Storage | [DocumentChunk](../backend/app/documents/models.py) | Stores content, source location, version reference, vector, model and revision. PostgreSQL also maintains searchable lexical terms. |

Overlap helps retain context around a split but may repeat evidence. DOCX rows are flattened into text. Nested tables, repeated headers across chunks, scanned PDFs and complex layouts still need evaluation. Reprocess older DOCX files through the authorized version workflow to benefit from the ordering fix.

### Inside a searchable child and its parent

Consider a handbook with a top-level heading Training, a subheading Schedule and a long table. The section path becomes Training > Schedule. The worker prefixes the path to each indexed child, so searching for the heading can find a row even when the original heading occurred far above it. The document/version relationship preserves hospital ownership, title, approval, effective dates and expiry. Page and section metadata identify the source location.

1. Markdown hash headings and DOCX heading styles maintain a stack. Sibling headings replace the preceding level. The stored path is limited to the last 500 characters. PDF text has page boundaries but no layout-based heading inference.
2. The local estimator counts word runs in groups of four UTF-8 bytes, rounded up, plus punctuation. Prose prefers sentence endings and falls back to whole whitespace-delimited units for overlong sentences. This estimate does not reproduce a provider tokenizer. Oversized indivisible units stop processing with a safe error.
3. Supported Markdown pipe tables and top-level DOCX tables keep rows intact. Each additional child repeats the first row for context. That row may be data in a headerless table. A row that cannot fit alongside the first row fails processing rather than silently losing columns. PDF table reconstruction and nested DOCX tables remain open.
4. Consecutive children are paired within a single page, section and table boundary. Both rows store the same bounded parent text with repeated overlap or header removed. Unpaired children stand alone. Only child content is embedded and indexed. This trades extra storage for avoiding a second lookup during generation.
5. Exact duplicate child strings share one embedding call per version processing run. Their distinct source rows and citation locations remain intact. No cross-hospital cache is involved.
6. The worker persists token_count and text_quality on each child. Quality is the integer percentage of characters free of replacement characters and unexpected nonprintable controls. It cannot detect missing pages, swapped columns, mistranscription or factual errors. It is diagnostic only.

**Deployment.** Apply [migration 0006](../backend/migrations/versions/0006_chunk_context.py) after 0005 before starting the updated API and worker. The configured migration role can run `alembic upgrade head` from backend. All three columns are nullable. Existing chunks remain searchable with child-only context. New processing uses the structured splitter. Use normal authorized versioning and approval to reprocess older documents. Downgrading discards parent text and diagnostics.

[Chunking evaluation](EVALUATION.md#phase-5c-chunking-comparison) explains the chosen limits.

## 2. Who can ask and what leaves the server?

[Chat endpoint](../backend/app/api/v1/chat.py) checks CSRF, chat.use and knowledge_base.read. Hospital and membership come from the authenticated backend context. The [request schema](../backend/app/rag/schemas.py) accepts a question, one to ten distinct library IDs and an optional locale.

[Screening](../backend/app/rag/safety.py) normalizes text for pattern matching. Detected emergency, patient-specific and unsupported prompts stop before query embedding. Rules cover selected phrases and identifiers. They can miss sensitive content and misclassify intent. They do not anonymize text.

[The service](../backend/app/rag/service.py) verifies every selected library is active and granted before sending the question to the embedding provider. One unavailable library stops the whole request. Both retrieval branches enforce hospital, membership grant, selected library, active status, ready document, current approved version and effective/expiry dates. Database row-level security adds another layer.

**External data boundary.** The default [local encoder](LOCAL_EMBEDDINGS.md) processes document text and search questions on CPU. OpenRouter mode can send the question and numbered statements to OpenRouter. Local mode uses the on-device reader. Explicitly configuring remote embeddings also sends document text before approval and normalized queries to the provider. Use only public or synthetic content. History is opt-in. [Cache reuse](REDIS_AND_COST_OPTIMIZATION.md) is limited to eligible allowlisted questions.

### Medical safety boundaries

This development phase corresponds to roadmap Stage 7. The roadmap reserves Stage 6 for caching. Safety rules are local, deterministic and primarily English. They block the entire operation on a match. They do not redact text, establish consent or grant permission to use patient data.

| Checkpoint | Implementation | On a match |
|---|---|---|
| Extracted text | [Worker](../backend/app/documents/worker.py) scans overlapping windows across all extracted blocks and checks every unique child before the first embedding batch. | The job fails immediately with content_safety_blocked and no automatic retries. No new chunks are written. The private upload remains subject to normal retention and purge. |
| Question | [Classifier](../backend/app/rag/safety.py) normalizes Unicode, whitespace, typographic punctuation and invisible format characters for screening. Emergency routing takes precedence over personal data and unsupported requests. | Emergency notice or abstention before query embedding, search and generation. The frontend announces emergency responses as alerts. |
| Embedding adapter | The [encoder factory](../backend/app/documents/embeddings.py) selects local MiniLM or the configured remote adapter. Both check the full input list. | Blocked content stops before embedding. |
| Retrieved text | [RagService](../backend/app/rag/service.py) checks every shortlisted child, parent, title and section, including older index entries. | One flagged hit withholds the entire answer before reranking and generation. The query embedding request may already have occurred. |
| Generation | [Chat adapter](../backend/app/rag/generation.py) checks question, locale format, evidence keys, ID shape and text again. | Rejects unsafe payloads before HTTP. Authorization remains the service and database responsibility. |
| Output | [Verifier](../backend/app/rag/grounding.py) checks selected quotes individually and together, alongside exact matching and conflict checks. | The server returns a generic abstention with no source text or citations. |

Some emergency phrases are also legitimate reference topics. The exact question "What is the protocol for choking?" can proceed, while additional immediate-distress language prevents that exception. Selected English trigger examples draw on [MedlinePlus emergency guidance](https://medlineplus.gov/ency/article/001927.htm). This is a routing heuristic, not clinical triage. No location-specific telephone number is assumed.

Coverage includes selected name and record labels, email and phone formats, first-person questions, some credential requests, role overrides, cross-hospital requests and direct treatment commands. Unlabeled names, unfamiliar identifiers, indirect instructions, other languages and novel wording may escape detection. Public references can also be blocked. A missed match may reach the external provider. Never submit real patient records or confidential documents to this development workflow. See the [safety regression suite](EVALUATION.md#phase-6-safety-regression).

## 3. How hybrid retrieval works

Read [retrieve_authorized_chunks and reciprocal_rank_fusion](../backend/app/rag/retrieval.py) alongside [RagService.answer](../backend/app/rag/service.py).

**Embedding compatibility.** The query uses query input type. Both searches require the stored model name, revision and vector length to match. The SQL distance calculation is guarded against dimension mismatch. The revision is a stored configuration label. The adapter sends the model name to the provider and cannot independently guarantee provider weights. After model changes, re-embed affected documents before expecting hits.

**Dense retrieval.** pgvector orders eligible chunks by cosine distance. The application computes similarity as 1 − distance. Higher values indicate closer vector directions. A cosine score is model-dependent and is neither a probability nor proof of support.

**Query planning.** After screening and library checks, [plan_search](../backend/app/rag/query.py) normalizes Unicode, common dash and apostrophe variants, and whitespace. The normalized question goes to the embedding adapter once. The generator still receives the original question. Search alternatives stay inside PostgreSQL.

**Lexical retrieval.** PostgreSQL uses English plainto_tsquery, the @@ match operator and ts_rank_cd. Each alternative requires all retained terms. PostgreSQL combines alternatives with OR and puts matches for the original normalized query first in the keyword list. The planner generates up to five distinct alternatives. It removes recognized introductory wording, supports selected abbreviations in both directions and limits broader substitutions such as renal/kidney to queries with reference cues. It avoids expanding parts of hyphenated codes. The English dictionary does not change with locale.

For example, "Where can I find CKD screening?" also searches "CKD screening?" and "chronic kidney disease screening?". A query for "SOP-ICU-023" keeps its identifier intact. The alias list is a small development vocabulary, not a clinical ontology. It leaves MS, MI and DM unresolved and does not reason about negation. Original wording and the evidence gate remain important.

**Adaptive candidate limits.** A recognized code in a question of four words or fewer limits each list to the smaller of the configured maximum and max(10, 2 times top K). With defaults this is 16 instead of 40. Longer requests retain the full candidate limit. The same authorized base query applies to all alternatives.

**Reciprocal rank fusion (RRF).** Each appearance contributes weight / (k + rank), starting at rank 1. Dense weight is 1. Keyword weight is 1 for ordinary queries and defaults to 1.5 for recognized identifiers. For a code ranked first in keyword search the contribution is 1.5 / 61, approximately 0.02459. The example below uses equal weights. Contributions are summed by chunk ID. This combines lists with different score scales. A missing appearance contributes zero.

| Illustrative passage | Dense rank | Lexical rank | RRF with k = 60 | Cosine | Decision |
|---|---:|---:|---:|---:|---|
| A | 1 | — | 0.01639 | 0.78 | Keep |
| B | 2 | 1 | 0.03252 | 0.66 | Keep first |
| C | 3 | 2 | 0.03200 | 0.24 | Reject |

The fused order is B, C, A. The default gate keeps B and A. Even a lone unrelated first result scores 1/61, above the RRF floor of 0.01. This is why the service also checks cosine similarity for **each** passage. A strong exact keyword match can be lost if its cosine is low. Test that tradeoff before tuning.

### Default controls

| Environment variable | Default | Effect |
|---|---:|---|
| RAG_ADVANCED_RETRIEVAL | true | Set false for the original query, equal weights and fixed limits |
| RAG_IDENTIFIER_WEIGHT | 1.5 | Keyword weight for identifier queries, from 1 to 3 |
| RAG_CANDIDATE_LIMIT | 40 | Maximum candidates per search |
| RAG_RRF_K | 60 | Dampens rank differences |
| RAG_TOP_K | 8 | Fused shortlist size before filtering |
| RAG_MIN_RRF_SCORE | 0.01 | Minimum fused score |
| RAG_MIN_COSINE_SIMILARITY | 0.5 | Provisional minimum similarity, applied even to lexical hits |
| RAG_CONTEXT_MAX_CHARS | 16000 | Passage text budget, excluding prompt and serialization overhead |

See [settings](../backend/app/core/config.py) and [Compose](../docker-compose.yml). The [Phase 5D comparison](EVALUATION.md#phase-5d-hybrid-retrieval) retained 0.5 as an engineering starting point. It has no clinical validation. Filtering happens after shortlisting, so rejected hits are not backfilled from lower ranks.

## 4. Optional cross-encoder reranking

The dense retriever embeds the question and passage separately. A cross-encoder reads both together and gives the pair one score. This is useful when several passages use similar words. Scoring every document that way would be expensive, so [RagService](../backend/app/rag/service.py) limits the operation to a short list.

~~~mermaid
flowchart LR
  A[Authorized hybrid retrieval] --> B[Fused shortlist]
  B --> C[Cosine and RRF floors]
  C --> D[Optional local cross-encoder]
  D --> E[Deduplicate and pack]
  E --> F[Generate and check citation IDs]
  D -->|Failure| G[Original top K with floors]
  G --> E
~~~

- With no configured model the shortlist is the original top K. With reranking it is the larger of top K and RAG_RERANK_CANDIDATES. Authorization and version filters apply before either branch returns a row.
- The [local scorer](../backend/app/rag/rerank.py) processes authorized **child** text on CPU in batches of four. It uses up to 512 tokenizer tokens for each combined pair. Long inputs can lose their tails during scoring. Packing still uses intact passages. The model emits a single logit per pair, not a probability. Ties keep fusion order.
- A valid score below RAG_RERANK_MIN_SCORE excludes that passage. When every score fails, the service abstains. A missing model, busy scorer, invalid output or timeout instead logs rag_reranker_fallback and restores the original top K with the usual RRF and cosine floors. A timeout stops waiting but cannot interrupt CPU work already running. One in-flight scorer is allowed per instance.
- The reranker never introduces IDs or changes access scope. Only IDs actually packed can be cited. The evaluation harness treats fallback as an error.

| Setting | Default | Meaning |
|---|---:|---|
| RAG_RERANKER_DIR | empty | Local safetensors model and tokenizer directory. Empty disables the scorer. |
| RAG_RERANK_CANDIDATES | 20 | Fused candidates before relevance checks |
| RAG_RERANK_TIMEOUT_SECONDS | 15 | Includes first load on a cold instance |
| RAG_RERANK_MIN_SCORE | unset | Optional model-specific logit cutoff |
| RAG_CONTEXT_MAX_TOKENS | 4000 | Estimated passage text budget alongside the character ceiling |

### Local setup

The [benchmark](EVALUATION.md#phase-5e-reranking) used cross-encoder/ms-marco-MiniLM-L6-v2 at revision 233902d25c440f23af6f7d6e94d2946bac0bee0a. This workspace has a Git-ignored copy under var/rerank-models/minilm-233902d. A fresh checkout needs the same model.safetensors, config.json, tokenizer.json, tokenizer_config.json, special_tokens_map.json and vocab.txt files from that revision. The measured weights SHA-256 is 821D1AA69520101D6E0737F78A042AE25B19E5CB9160701909D10434F4AEB0AE. The API never downloads these files.

For a local developer process, run from backend with the virtual environment active. Set these process variables before starting the API or evaluation.

~~~powershell
python -m pip install ".[rerank]"
$env:RAG_RERANKER_DIR = (Resolve-Path ../var/rerank-models/minilm-233902d).Path
$env:OMP_NUM_THREADS = "2"
$env:HF_HUB_OFFLINE = "1"
~~~

For Compose, the optional docker-compose.rerank.yml overlay selects the CPU build and mounts the Git-ignored model read-only. Run `docker compose -f docker-compose.yml -f docker-compose.rerank.yml up --build backend` from the repository root. Plain Compose keeps the API and ingestion worker free of the optional reranker dependencies.

## 5. Context, generation and citations

The context builder walks the surviving list in order and stops at top K accepted items. It charges both estimated tokens and characters for passage text, excluding the prompt, serialization and output. It collapses whitespace for duplicate comparisons within a document version while preserving the original text for generation. When a parent fits, the model sees that broader text under the selected child ID. A second hit for the same parent in the same version is skipped. The citation identifies the matching child and shared page/section. A supporting sentence may be in its sibling, so reviewers should inspect the parent when checking support. If the parent is too large, the service tries the intact child. It skips blank or oversized passages and continues. This avoids slicing a passage mid-sentence during packing. An earlier chunking boundary can still split a sentence. If no passage fits, generation is skipped.

The [generator](../backend/app/rag/generation.py) receives evidence as chunk_id and text pairs. In OpenRouter mode the model selects statement numbers. In local mode the reader identifies a text span. The server assembles complete excerpts from the authorized passages. It cannot add free-form answer text, limitations or citation metadata. For example, the internal output for the training handbook could be

~~~json
{
  "status": "answered",
  "claims": [
    {
      "chunk_id": "879cb19c-cd44-49f4-9c20-bdb85cad54a0",
      "quote": "The simulation room opens at 08:00 on weekdays."
    }
  ]
}
~~~

### How verification works

1. [The validator](../backend/app/rag/grounding.py) looks up each claim in the exact text supplied under its chunk ID. If packing included a parent, its sentences are available. If only the child fit, a sentence from an omitted sibling must fail.
2. Each quote must equal a complete extracted statement after trimming boundary whitespace. Prose splits at line breaks or whitespace following a period, question mark or exclamation mark. A pipe-delimited line stays intact. Changing 08:00 to 09:00, changing units or dropping a word causes rejection. No unit conversions, translations or paraphrases are attempted.
3. For each selected statement, compare similarly worded statements across packed evidence. A simple template replaces numbers and a limited list of units, and removes "not" and "never" while tracking polarity. A matching template with different values or polarity triggers abstention. The model can also signal conflict directly.
4. The server rejects the whole set for a failed claim, an empty selection, a repeated quote from the same ID, or an answer over 6,000 characters. It checks selected quotes for some instruction and patient markers. The schema accepts up to eight quotes of 1,500 characters each.
5. The service joins accepted excerpts in order and resolves each distinct ID once. Several statements may cite the same source. The [HTTP contract](API.md) keeps the plain answer and adds claims. A malformed provider response is a service failure.

**Boundaries.** This verifies textual provenance. It does not establish that an excerpt answers the question, that the document is correct, or that a nearby exception or table header was included. A heading, abbreviation or chunk boundary can confuse sentence detection. The conflict heuristic can miss reworded disagreements and flag numbers that concern different groups. Review source context before relying on an excerpt.

| Condition | Result |
|---|---|
| Emergency pattern detected | emergency, no provider calls |
| Other blocked intent or unavailable library | abstained, no provider calls |
| Empty shortlist, insufficient scores or no fitting context | abstained, no generation |
| Model explicitly declines | abstained even if it supplied a valid ID |
| Missing evidence, repeated claim, altered quote or conflict | abstained with no excerpts |
| All quotes and selected IDs pass verification | answered with server-resolved source metadata |
| Provider unavailable or malformed provider response | Service failure, normally HTTP 503 |

[Chat UI](../frontend/src/ChatPage.tsx) shows the answer, limitations, warnings and source locations. Numbered links beside each quote focus the corresponding server-resolved source card. Expand a citation to inspect its quote or open the source preview with document read permission. See [grounding checks](EVALUATION.md#phase-5f-extractive-grounding).

## 6. Conversational retrieval

Turn on **Save answered turns for follow-up questions** before asking the first question. Open History to resume or delete a thread. New conversation resets the selected libraries and returns to temporary mode. The frontend groups history by account and hospital. The backend obtains the owner from the authenticated membership, never from client-provided ownership fields.

### Worked example

1. Ask "Where is the simulation workshop"" with saving enabled. A verified answer creates a thread. The server stores the screened question and source references.
2. Ask "What about children"" in that thread. The server first checks the question independently and verifies that the prior citations still resolve. The prepared question becomes "Where is the simulation workshop" What about children"".
3. Ask "Which document mentions that"" The prepared question includes the topic, the most recent follow-up and this request. The provider may receive those earlier question texts. Prior answers are never inserted into the prompt. The generator still needs newly retrieved evidence. Source names come from the resulting citation cards.
4. An independent prompt such as "Where is the library"" starts a new topic in the same conversation. Starting a new conversation is the way to change libraries.

[The contextualizer](../backend/app/rag/conversations.py) recognizes a limited set of English prefixes including what about, and, does it and which document. It uses at most two earlier questions. This deterministic method may miss indirect follow-ups or carry an incorrect topic. If the combined question exceeds 4,000 characters, the caller is asked to restate it. Normal screening, authorization, retrieval, verification and abstention run again on every turn.

### Storage and revalidation

[Migration 0007](../backend/migrations/versions/0007_conversations.py) creates a conversation row scoped to hospital and membership. PostgreSQL forces row-level security for the authenticated actor and hospital. Each row contains up to 20 answered turns in order. A row lock serializes continuations. The stored fields include library IDs, plaintext screened questions, message IDs, chunk IDs, character offsets, quote fingerprints and timestamps. A fingerprint checks whether the located text still matches. It is not encryption. No second copy of the generated answer or source passage is stored.

Before reopening or continuing, the service checks active library grants, the current approved document version and its dates, then reconstructs and verifies the exact claims. Missing chunks, changed text, expired evidence or revoked access withhold the whole thread. The timestamp-only list allows the owner to delete unavailable threads. No other membership can read or delete them.

### Retention and deployment

CONVERSATION_RETENTION_DAYS defaults to 7 and accepts 1 through 90. Expiry is fixed at creation. Additional questions do not extend it. Expired threads are excluded from reads and continuation. Physical cleanup is opportunistic on the owner's next list or new saved thread, so inactive accounts may retain expired database rows longer. A scheduled cleanup job and backup retention policy remain deployment work. Manual deletion removes the row immediately.

Deploy the updated API after applying Alembic migration 0007 and refreshing the runtime role using `python -m app.db.provision_app_role grant` with the configured migration credentials. The backend Compose startup performs both steps. Downgrading 0007 drops saved conversations. See the [API examples](API.md#saved-conversation-endpoints) and [integration coverage](../backend/tests/test_conversations.py).

### Inspecting the evidence

Suppose the answer shows "Training begins at noon. [1]". The number is local to that answer. [Evidence.tsx](../frontend/src/Evidence.tsx) matches the claim's chunk ID to a server citation and links to its card. Copy answer includes the quotations, numbered references, available locations and a learning-use reminder. The clipboard is outside the application's retention controls.

1. **Preview source** requests the chunk again. The [API](../backend/app/api/v1/chat.py) checks the current membership, grant and document eligibility using the retrieval authorization query. It screens the stored parent passage or falls back to the child when no parent exists.
2. The browser verifies the document ID, version, page and quoted text before showing context. If the checks fail, ask the question again. A new search may find a different approved edition.
3. For a PDF, [PdfSource.tsx](../frontend/src/PdfSource.tsx) fetches the authorized original separately and renders it locally with PDF.js. The viewer opens on the cited page or page one when unspecified. It maps a unique whitespace-stripped match back to the text layer. Repeated or missing matches leave the extracted passage available for manual review. Other formats show extracted text only.
4. An exact quote establishes that the words occur in the evidence. Review the surrounding conditions and exceptions before interpreting the quote. A match alone cannot establish that it answers the question.

**History search** scans the current owner's unexpired saved questions using case-insensitive substring matching. For example, searching for "training" finds a question containing "Training" even when the answer only names a time. Each matching thread must pass source revalidation. Clearing the search restores the deletion list. Search does not call an embedding service or change retrieval ranking.

## 7. Verify and improve

### Phase 9 evaluation walkthrough

[Run the comparison](EVALUATION.md#phase-9-offline-comparison) to trace a failure across four stages. The [dataset](../backend/scripts/rag_eval/dataset.py) supplies the question, expected excerpts, source labels, routing status and split. The [runner](../backend/scripts/rag_eval/__main__.py) observes the real service. It records raw fused results, ranked candidates, packed context and citations separately. The [scorer](../backend/scripts/rag_eval/metrics.py) compares each stage against the same reference.

Suppose a question requires chunks 1 and 2. Search returns [0, 2, 3, 4, 5, 1]. The context contains [2, 3] and the answer correctly quotes only chunk 2.

| Measure | Calculation | Example |
|---|---|---|
| Recall@5 | Distinct required chunks in the first five / all required chunks | 1/2 |
| Precision@5 | Distinct required chunks in the first five / five slots | 1/5 |
| Reciprocal rank | 1 / position of first relevant result, zero for a miss | 1/2 |
| Context recall | Required chunks kept / required chunks | 1/2 |
| Context precision | Required chunks kept / all kept chunks | 1/2 |
| Citation precision | Required chunks cited / citations | 1/1 |
| Citation recall | Required chunks cited / required chunks | 1/2 |
| Fact support | Returned room codes supported by a citation / returned room codes | 1/1 |
| Answer precision | Correct returned room codes / returned room codes | 1/1 |
| Exact rooms | Answered with exactly the required set of room codes | 0 |

This answer is supported and incomplete. Inspect the rank and filtering of chunk 1 before changing the generator. If both passages reach the context but the answer gives one room, inspect generation. If a quote is real but answers a different question, support can still be perfect while answer precision is zero.

**Aggregation.** MRR is mean reciprocal rank. Scores are averaged across eligible questions. The dashboard shows each denominator. Empty contexts have undefined precision and zero recall on answerable questions. Abstention accuracy counts correct refusals among questions requiring abstention. False abstention counts unanswered cases among answerable questions. Task success requires the expected route and, for answerable questions, exactly the expected rooms. The unsupported fact rate is the fraction of returned room codes lacking citation support. It cannot detect unsupported meaning outside those codes.

### Phase 9F multi-source answers and conflicting evidence

The [generation prompt](../backend/app/rag/generation.py) asks for one or more verbatim claims covering every part of a question. Each claim retains its own chunk ID. The server builds the displayed answer from verified quotations in sequence. This is extractive synthesis.

For example, when comparing SOP-42 and SOP-43, quoting SOP-42 alone leaves the second part unsupported. [Verification](../backend/app/rag/grounding.py) checks that all distinct reference codes recognized by the search pattern appear across the quotes when at least two codes were requested. The same rule applies when reopening a saved answer. Codes appearing only in document titles can cause a conservative refusal. This test does not prove complete coverage of natural-language questions.

When one passage says "Training meets in room Z100." and another says "Training meets in room A100.", matching sentence templates with different location codes trigger a conflict even if the model picks one. The verifier sees only supplied evidence. Differently worded contradictions, missing sources and conflicting clinical recommendations still require review.

The [calibration experiment](EVALUATION.md#phase-9f-quality-experiment) demonstrates why the evidence cutoff and generator must be evaluated together. A lower floor admitted additional useful passages and distractors. Only the specialized selector could use the additional evidence without increasing false answers in this fixture.

### Run the existing component tests

From the backend directory in an activated development environment, run the focused tests and then the full suite.

~~~powershell
python -m pytest -q tests/test_rag_service.py tests/test_rag_retrieval.py tests/test_rag_generation.py tests/test_docx_order.py
python -m pytest -q -rs
~~~

Set MEDICAL_RAG_TEST_DATABASE_URL to an isolated, migrated pgvector database using the restricted runtime role for the database tests. Never target a working hospital database. [PostgreSQL retrieval test](../backend/tests/test_rag_retrieval_postgres.py) checks both ranking branches, ungranted evidence exclusion and incompatible vectors. Fake generators exercise control flow without measuring a real model.

The [Phase 5B benchmark](EVALUATION.md) runs synthetic cases through this service. For clinical evaluation, label expected passages and deliberately unanswerable questions. Run the actual PostgreSQL path, record hits before and after filtering, sweep the cosine cutoff on a tuning split and verify on held-out questions. Track Recall@5, reciprocal rank, false answers on unsupported questions, false abstentions on answerable questions and citation support. Require zero unauthorized hits. Report exact identifiers and paraphrases separately. The existing SciFact benchmark uses a lexical approximation and cannot calibrate this end-to-end path on its own.

## 8. Phase 10 exact cache and provider usage

The existing Redis client also serves authentication rate limits. RAG caching is independently **off by default**. Set RAG_CACHE_QUESTIONS to a JSON list of individually reviewed, generic public questions and RAG_CACHE_TTL_SECONDS to 1 through 3600 seconds (default 300). Recreate the API after changing configuration. An example for a synthetic library is `RAG_CACHE_QUESTIONS=["Where is the training room?"]`. Never include patient details. Do not enable this for private content.

1. Chat permissions, classification and current library grants are checked first. Saved turns, follow-ups and questions outside the exact allowlist bypass both cache layers.
2. [RagCache](../backend/app/cache/rag_cache.py) derives a keyed digest of hospital, membership, current library versions, question, locale, provider, model, prompt and retrieval settings. By default each process has an independent random key. A separate RAG_CACHE_SHARED_SECRET enables sharing within a deployment. See [Redis and cost optimization](REDIS_AND_COST_OPTIMIZATION.md).
3. A vector hit skips query embedding. Authorized retrieval and evidence filtering always run. A second key includes the exact ordered evidence text and chunk IDs. Changed evidence causes a miss even if the library version did not change.
4. The answer entry stores excerpt positions and the model label. The service reconstructs quotes from current evidence and reruns grounding and citation resolution. Only successfully verified answers are written. No raw question, document text or generated answer is written into Redis. Treat vectors as sensitive derived data.
5. Redis read/write errors during RAG reuse fall back to normal computation. Authorization and rate limiting retain their independent checks. Cache events log layer, outcome and lookup time. Provider usage logs contain numeric token counts and reported cost when supplied. Connection establishment gets one retry. Rate-limit responses and completed requests are not automatically replayed.

[Cache evaluation](HOW_WE_EVALUATE_RAG.md#9-how-to-evaluate-caching-without-confusing-speed-with-quality) explains why semantic reuse remains disabled. No cross-user reuse, billing dashboard or measured live savings are claimed.

## 9. Feedback and regression testing

The [feedback guide](FEEDBACK_AND_CONTINUOUS_IMPROVEMENT.md) explains how a report can lead to a reviewed synthetic test. Feedback never enters retrieval, prompts or ground truth automatically. Reproduce the failure with approved synthetic sources, score the same cases before and after a change and run the wider benchmark.

## 10. Operational monitoring

The [monitoring guide](MONITORING_AND_OBSERVABILITY.md) explains how to locate a slow stage, interpret p95 latency, verify cache behavior and distinguish unreported provider cost from zero. Use the evaluation suite to establish whether an operational change also improves answers.

## 11. Security and safety checks

See the [validation report](SECURITY_AND_MEDICAL_SAFETY.md) for how to reproduce the checks and interpret outstanding release gates. Cache configuration now rejects questions classified as sensitive, unsupported or emergency requests. This repeats only a small part of runtime screening. The normal classifier and library authorization still run on every request. Source previews screen the child, parent, title and section before display.
