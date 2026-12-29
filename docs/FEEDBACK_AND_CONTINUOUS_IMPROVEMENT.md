# Feedback and continuous improvement

## How I would explain the workflow

> I treat a complaint as a lead to investigate. A reviewer writes a separate public or synthetic question, states what evidence the answer should quote or why it should abstain, and approves it for regression testing. I run that case against the baseline and proposed change, then check the broader evaluation suite for regressions. A falling complaint rate alone cannot demonstrate a better model.

## From one report to a test

1. A doctor asks a synthetic question about the orientation schedule. The answer supplies the day but omits the starting time. Under the response, choose **Not helpful**, select **Missing information** and optionally enter a short comment such as "The start time is missing." Use only public or synthetic text. Press **Send feedback**.
2. A hospital administrator opens **Administration > Answer feedback**. The queue shows open reports first, then completed reviews, in pages of 100. It shows the category, comment, response status, date, model when available, and prompt and retrieval fingerprints. It excludes the original chat and source text. Reviewers must use their own authorized access to check any reference. A report without enough context may require investigation before it can become a test.
3. Diagnose the failure. Was the information in any current approved document? Did it survive extraction and chunking? Was it retrieved, filtered out or omitted from the selected quotes? Reproduce the problem with public data. The report alone cannot identify which stage failed.
4. Enter a resolution. A reviewer can resolve a report without creating a case. To create one, choose **Create a reviewed regression case**, write a new synthetic question, choose the expected status and supply a verified verbatim sentence for an answerable example. An abstention case must have no expected quote. The reporter cannot review their own report. Reviews are final in this version.
5. Select **Download reviewed cases**. The hospital-specific JSON contains only reviewer-authored expected behavior. A rating, a resolution and a model answer never become a label automatically.

### Example export

~~~json
[
  {
    "question": "When does the synthetic orientation start?",
    "expected_status": "answered",
    "expected_quote": "Orientation starts at noon."
  },
  {
    "question": "How much is the synthetic orientation fee?",
    "expected_status": "abstained",
    "expected_quote": ""
  }
]
~~~

The first example assumes the approved test corpus actually contains that sentence. The second assumes the same corpus has no fee information. Recheck both assumptions after a corpus change. Use distinct questions for distinct expected outcomes.

## Running a regression check

Use a dedicated synthetic workspace and the normal authenticated chat endpoint. Capture one ChatResponse per test question using the same authorized libraries, corpus and configuration for each comparison. Save responses as a JSON object keyed by the exact question text. Include the complete response body for each key. Remove optional feedback tokens before sharing local artifacts. Never commit patient information, authentication headers or session cookies.

From the backend directory with the virtual environment active, run the scorer twice.

~~~powershell
python -m scripts.reviewed_cases reviewed-cases.json baseline-responses.json
python -m scripts.reviewed_cases reviewed-cases.json candidate-responses.json
~~~

The [offline scorer](../backend/scripts/reviewed_cases.py) makes no external calls. It prints only total, passed and one-based failed row numbers. Missing responses fail. For an answer it requires the expected quote in the answer and an exact matching claim, and every returned claim must point to a returned citation. For a refusal it checks knowledge-lookup abstention with no claims or citations. Invalid files or any failed case return a nonzero exit code.

This scorer checks the captured response contract. It cannot verify that a stored file is authentic, that the quote is clinically correct or that the source is still current. The application verifies evidence and permission during actual chat. Use the [full evaluation guide](HOW_WE_EVALUATE_RAG.md) for retrieval recall, missed evidence, false answers and regression safeguards. A one-quote case is a minimum check. Add separate evidence-specific tests for multi-part answers.

### Worked example

Suppose two of four reviewed cases pass in the baseline and three pass after a chunking change. The pass rate moves from 2/4 = 50% to 3/4 = 75%, an increase of 25 percentage points. Compare failed row numbers. If one previously passing case now fails, investigate it even when the overall score rises. These numbers are illustrative. No user feedback dataset was used to claim an improvement.

## Dashboard metrics

Every card uses all submitted reports for the selected hospital as its denominator. A response can receive only one report. No reports displays **No data**. The dashboard rounds percentages to whole numbers. Weekly grouping starts Monday in UTC and uses submission time.

| Card | Numerator | Example with 40 reports |
|---|---|---:|
| Helpful | Helpful ratings | 30/40 = 75% |
| Not helpful | All other categories | 10/40 = 25% |
| Citation complaints | Incorrect citation reports | 2/40 = 5% |
| Reported gaps | Missing information reports | 4/40 = 10% |
| Repeat complaints | Negative reports with the same category present in the preceding UTC week | 3/40 = 7.5%, shown as 8% |
| Resolved | Resolved reports plus approved cases | 20/40 = 50% |

These are overlapping indicators. Missing information may reflect a document gap, a retrieval failure or an incomplete answer. Repeated categories do not prove a recurring root cause. Weekly counts are grouped by category. Users who do not rate an answer are absent, so 75% positive feedback is not 75% accuracy across all chat requests. Compare feedback with a stable independent benchmark.

## Privacy and authorization

- [Receipt and input validation](../backend/app/rag/feedback.py) binds message, hospital, membership, outcome and versions to a signed token. It contains no question or answer. The token is issued only for knowledge lookups and expires after the configured conversation retention interval. The built-in development secret uses a process-local signing key, so restarts can invalidate outstanding receipts. Older saved turns without a receipt have no feedback button.
- [Feedback endpoints](../backend/app/api/v1/feedback.py) require current hospital membership. Submission requires chat and library-read permissions. Review and export require feedback.review, assigned to the hospital administrator role. Writes require CSRF verification. PostgreSQL row policies enforce hospital scope and restrict review. The review queue does not grant document access.
- Feedback records include the submitter identity for ownership enforcement and the reviewer membership for review history. They persist separately from conversation history. Deleting a conversation does not delete a submitted report. No scheduled feedback purge is configured. Define retention, access review and deletion procedures before real deployment.
- Free text is screened using the existing safety heuristics. Screening cannot guarantee de-identification. Reviewers must check examples independently. Downloaded files leave application controls. No automatic retraining, index update or prompt change occurs.

## Deployment and verification

Apply migration 0008_feedback after 0007 and refresh runtime grants with the normal migration credentials. The existing Compose startup handles migration and provisioning. Downgrading 0008 drops the feedback table and its contents. Use disposable databases for downgrade testing.

~~~powershell
python -m alembic upgrade head
python -m app.db.provision_app_role grant
python -m pytest -q tests/test_feedback.py tests/test_auth_stage2.py
~~~

The PostgreSQL tests need MEDICAL_RAG_TEST_DATABASE_URL pointing to a migrated isolated database with the restricted runtime role. Browser coverage is in [rating submission](../frontend/e2e/grounding.spec.ts) and [review and export](../frontend/e2e/feedback.spec.ts). Those checks use mocked HTTP. The live provider is not needed.
