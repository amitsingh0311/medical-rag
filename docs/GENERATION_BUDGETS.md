# Generation budgets and verification

## What is protected

The API reserves capacity in PostgreSQL before sending chat completions. All hospitals and API processes using the same database share one budget. The default encoder runs locally and consumes no OpenRouter tokens. Cache hits that avoid generation need no reservation. These limits do not cover other applications, scripts, a separate database, or an explicitly configured remote embedding adapter. A key rotation does not reset this database.

The limits below are deliberately conservative starting values. The app cannot infer a remaining allowance from the key. A calendar month is independent of a provider billing cycle.

| Environment variable | Default | Meaning |
|---|---:|---|
| RAG_DAILY_TOKENS | 20000 | Shared UTC calendar day |
| RAG_MONTHLY_TOKENS | 300000 | Shared UTC calendar month |
| RAG_REQUEST_TOKENS | 8000 | Maximum reservation for one chat completion |
| RAG_GENERATION_MAX_TOKENS | 1200 | Maximum output requested from the model |

Override the variables in the root .env and run `docker compose up -d backend`. Set the daily limit to zero to pause new generation. Existing in-flight requests can finish. Keep identical limits across replicas. The initial rollout requires `docker compose up --build -d backend document-worker` to run migration 0009 and grant the runtime role access.

## Calculation and failure handling

1. After authorization, retrieval, safety checks and cache lookup, serialize the full provider payload including the schema and evidence. Reserve one token per UTF-8 byte, plus 256 for formatting and the entire requested output allowance. For example, 3,000 bytes plus 256 plus 1,200 reserves 4,456 tokens. This intentionally overestimates many prompts. Different tokenizers and server-side transformations can still exceed the estimate.
2. Reject an oversized reservation with HTTP 413. Under a PostgreSQL transaction lock, compare usage plus the reservation against both shared limits. HTTP 429 means the reservation would exceed a limit. No generation request goes out in either case. A database failure also stops generation.
3. Commit the reservation independently of chat history before network I/O. The lock is released before the provider call. On a valid usage report, replace the reservation with total_tokens exactly once, even when the answer fails validation. If 503 tokens were reported in the example, 3,953 become available again. A larger actual count is charged in full. Limits govern admission and cannot guarantee a provider-side billing ceiling.
4. Missing or invalid usage, lost connections, provider errors and interrupted requests retain their full reservation for the original UTC periods. There is no automatic generation retry. The API still verifies quotations, authorized source IDs and citations before returning an answer.

## Reading the dashboard

Open [Usage analytics](http://localhost:5173/app/analytics) as a hospital administrator. Refresh to load current totals. Generation budget shows the active hospital's daily and monthly counts, including unconfirmed reservations. Expand the membership table to inspect monthly totals by membership UUID. No other hospital's usage or provider balance is displayed. Another hospital can exhaust the shared budget. The separate recent telemetry panel has a shorter time window and may omit failed model outputs.

The shared daily table contains only dates and counts. The per-request ledger stores random IDs, hospital and membership IDs, UTC day, reservation and reported count. It stores no questions, passages, answers or keys. Membership data is hospital-scoped with row-level security. Ledger rows currently persist until an operator implements a retention policy.

## Phase 16 checks

One isolated synthetic request used the free route with output capped at 192 tokens. The provider returned HTTP 200 and reported 503 tokens. The completion failed structured validation. The cause was not established. No retry was sent and no unverified citation was accepted. Its disposable database was discarded, so these tokens do not appear on the development dashboard.

The offline suite exercises reservation races, tenant isolation, settlement, invalid output accounting, local retrieval and citation checks with a simulated provider. See [budget tests](../backend/tests/test_budget.py). These tests do not establish live answer quality. Use only synthetic or public documents for manual testing.
