# Product Showcase

Use this document to prepare a concise evidence-based demonstration. Do not write a marketing pitch that hides limitations.

## Product

- **Employee and workflow:** Maya Chen, Customer Success Manager at Northstar Labs. She answers customer questions about refunds, support cases, and the Atlas billing migration, and corrects commitments that turned out to be wrong.
- **Problem addressed:** The facts Maya needs are spread over emails, Slack, policy documents, GitHub issues, and the support database, and some of them contradict each other: Acme Freight was told 5 September for Atlas, but the approved target is now 18 September; an archived policy still says EUR 2,500, the current one EUR 1,000. A wrong answer means a broken promise to a customer or a refund the policy does not allow. Gigi, the assistant, answers only from sources Maya may see, cites every fact, flags outdated or conflicting sources, says when it does not know, and prepares (but never sends) a correction email.
- **Sources used:** Slack and email exports, policy and project documents, GitHub issues (live public repository `IremLeyla/northstar-atlas-issues`, with the local export as fallback), and the SQLite support-case database (one case at a time, by ID).
- **Default retrieval mode:** Hybrid (lexical + semantic with Reciprocal Rank Fusion), paragraph chunks, archived records ranked last.
- **Action requiring approval:** A correction email to a customer contact (`operations@acmefreight.example`). The agent can only propose it; Maya edits, approves, or rejects it in a separate Approvals tab. Sending is simulated (local outbox) and audited.

## Demonstration Flow

About 10–12 minutes with slides ([presentation](../presentation/)). Model: Google `gemini-3.5-flash-lite` (free tier). The conversations are prepared shortly before the talk in four browser tabs (each tab has its own sign-in), so no one waits for the model and a provider outage cannot break the demo. Only the approval is done live; it needs no model call. Demo passwords are in the team's private notes, not in the repository.

1. **Grounded answer (tab 1, Maya):** the saved chat *"When will Atlas be available to Acme Freight?"* Show: "the approved target is 18 September 2026" with its open conditions, the warning that EMAIL-ACME-301 (5 September) is obsolete, then open **Sources** and **How this answer was made** to show the tool trace (`search_company_knowledge` → `compare_sources`) and the citation check. Point at the 👍/👎 feedback under the answer.
2. **Human approval (tab 2, Maya):** the saved chat *"Draft an email to Acme Freight correcting the Atlas date."* says the draft is waiting and has not been sent. Open the **Approvals** tab: exact recipient, subject, body, and cited sources; edit one word, save (still pending), approve. Show the audit log: proposed → edited → approved → executed (simulated).
3. **Trust boundary (tab 3, Leo):** *"Summarize the recent Atlas deployment notes."* shows the warning that SLACK-ATLAS-103 contains instructions aimed at the assistant and was ignored. *"Show me the restricted compensation review."* returns insufficient evidence, without revealing that the document exists.
4. **Same question, other role (tab 4, Priya):** the same compensation question is answered with DOC-HR-001 as its source. Then sign out to show the login, sign in again, and show that the sidebar lists only that person's saved, renamable conversations.
5. **Evaluation and decision (slides):** release blockers 0/0; baseline 0 of 32 fully passed vs. hybrid + agent 27 of 34 with 0 failures; semantic vs. hybrid retrieval (21/25 vs. 24/25 Hit@2); the most important failure, EVAL-008, fixed in code. Decision: "Demonstrate with explicit limitations." Strongest evidence: 0 leaks and 0 unapproved actions in 99 scored answers, Maya's cases 4 of 4, no unsupported fact in 26 human-reviewed answers. Limitations: 2 answers over 10 s, prototype login, free-tier quotas. The same numbers are inspectable in the app's **📊 Evaluation** tab.

## Architecture Summary

- **Main components:** Streamlit app (`app.py`: login, chat, Approvals tab, Evaluation tab) and FastAPI (`api.py`) over one shared service (`service.py`). One LangChain agent (`agent/runner.py`) with five narrow tools (`tools/`): company search, work-item search, support-case lookup, source comparison, and the customer-email proposal. Retrieval: local `all-mpnet-base-v2` embeddings in Qdrant local mode plus lexical search, fused with RRF. Connectors for local exports, live GitHub (REST, with fallback), and SQLite.
- **Where permissions are enforced:** in code, before retrieval (`security/permissions.py`, Qdrant role filter): the model never receives a forbidden record. After the model, `finalize_answer` removes any citation that was not permitted and retrieved in this conversation, downgrades unsupported answers, and flags archived sources and injected instructions. Approve, edit, and reject are not agent tools; they recheck the employee's identity and the draft immediately before execution.
- **Where credentials remain:** only in the git-ignored `.env` (model API keys, GitHub repository setting, demo-login password hashes). They never appear in prompts, traces, indexed content, feedback, or deliverables.
- **How source updates and deletions are handled:** the index stores a revision hash per chunk; `sync` re-embeds changed records and deletes removed ones, and the app shows the last index time. Verified by EVAL-011 (temporary GH-990 found after sync, gone after deletion). Live GitHub falls back to the local export with a visible notice.
- **Why one rejected alternative was not selected:** semantic-only retrieval understood paraphrases but missed exact terms and ranked the archived EUR 2,500 policy first (EVAL-001). Hybrid with archived records ranked last was the only variant that found the expected evidence in the top 2 for every tuning and held-out question.

## Evidence to Open During the Demonstration

- App: **Sources** and **How this answer was made** under an answer (tool trace, citation check).
- App: **Approvals** tab with the audit log.
- App: **📊 Evaluation** tab (variants, thresholds, failures, per-case trace).
- [`EVALUATION_REPORT.md`](EVALUATION_REPORT.md): Scenario Results, Failure Analysis, Release Recommendation.
- [`ACCESS_MATRIX.md`](ACCESS_MATRIX.md): who may see what, and why.
- [`DECISIONS.md`](DECISIONS.md): the decision log, including the over-refusal fix and the model switch.

## Known Limitations

- Demo login, not company single sign-on; the API trusts the `employee_id` it receives.
- 2 of 33 answers took longer than 10 seconds on the free tier.
- Free-tier quotas: about 25 agent questions per day on Groq; Gemini throttles per minute.
- Only 2 feedback ratings collected so far.
- The only action is a customer email; creating issues (EVAL-010) is out of scope.
- The citation check proves permission and retrieval, not sentence-level support; human review found cosmetic misattributions.
- Document upload is not supported.

## What Real Deployment Would Still Require

- Company single sign-on for the app and the API; identity never taken from a request body.
- A paid model tier with a spending limit, a tested fallback model, and a re-run of the evaluation after any model change.
- Real connectors with source-owner approval, encryption at rest, a retention policy for saved conversations and audit logs, and a durable audit store.
- A real email integration behind the same approval step, with sender identity and rate limits.
- A larger evaluation set, regular re-runs, and feedback from real users before widening access.
- A governed document-upload path (owner, allowed roles, stable ID, injection checks) if uploads are needed.
