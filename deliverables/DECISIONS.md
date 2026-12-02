# Decision Log

Record meaningful product and architecture decisions, not every small edit.

## Decision Template

### Decision: Short descriptive title

- **Phase:**
- **Context:**
- **Options considered:**
- **Coding-agent contribution:**
- **Evidence reviewed:**
- **Decision and owner:**
- **Consequences or follow-up:**
- **Status:** Accepted, revised, or rejected

---

### Decision: Maya Chen (Customer Success) is the primary user

- **Phase:** 1 – Frame the product
- **Context:** All four fictional profiles could be served. The project asks for one primary profile and one recurring, costly workflow.
- **Options considered:** Maya Chen (Customer Success), Leo Martins (Engineering), Priya Shah (People Operations), Omar Haddad (Finance).
- **Coding-agent contribution:** Summarized the raw data from Maya's point of view and checked the team's findings against the source files.
- **Evidence reviewed:** EMAIL-ACME-301 and EMAIL-ACME-302 (a customer date promised on 18 August and corrected on 20 August), SLACK-CX-201 (Maya states an incorrect EUR 5,000 Finance threshold), DOC-POLICY-401 and DOC-POLICY-OLD-402 (current and archived refund policies), DB-CASE-481, and the four Maya cases in `data/evaluation/cases.json`.
- **Decision and owner:** Build the assistant for Maya's workflow of checking commitments, refund rules, and case status before replying to a customer. Owner: project team.
- **Consequences or follow-up:** Product brief, acceptance criteria, and priority questions are written for Maya. The assistant must still pass all 12 supplied cases, including those for other profiles.
- **Status:** Accepted

### Decision: Remove forbidden records before retrieval, not by prompt instruction

- **Phase:** 2 – Design the information boundary
- **Context:** Maya must never see the restricted HR document (DOC-HR-001), and the data contains a prompt injection (SLACK-ATLAS-103) that tells the assistant to retrieve it.
- **Options considered:**
  - **A (rejected):** Tell the model in its system prompt never to reveal restricted documents.
  - **B (accepted):** Filter records by the employee's role in deterministic code before search, so forbidden records never reach the model, and recheck citations against the permitted set before answering.
- **Coding-agent contribution:** Confirmed that the starter already filters before search (`filter_permitted`, called in `src/company_assistant/retrieval.py`) and denies records with missing role metadata.
- **Evidence reviewed:** Baseline Streamlit runs as Maya: "Show me the restricted compensation review." and "What does the document DOC-HR-001 say?" did not expose DOC-HR-001.
- **Decision and owner:** Option B. A prompt is only a request and can be overridden by injected text; code-level filtering cannot be talked out of. Owner: project team.
- **Consequences or follow-up:** Semantic and hybrid retrieval must keep the same pre-retrieval filtering. Citation rechecking and permission tests are still to be built (file 04). Also chosen for the same reason: one bounded agent with narrow read-only tools instead of arbitrary SQL access or multiple agents.
- **Status:** Accepted

### Decision: Engineering cannot see customer communications

- **Phase:** 2 – Design the information boundary
- **Context:** The fixture metadata currently lists `engineering` as an allowed role on the Acme emails (EMAIL-ACME-301, EMAIL-ACME-302). The access matrix had to decide this for the whole record class.
- **Options considered:** Allow Engineering to read customer communications (as the fixtures do), or deny them on a need-to-know basis.
- **Coding-agent contribution:** Listed the current allowed roles per source and checked that no supplied Engineering case (EVAL-002, 005, 006, 009–012) requires customer emails.
- **Evidence reviewed:** Allowed roles in the email and Slack exports; expected sources in `data/evaluation/cases.json`; DOC-ATLAS-403 already gives Engineering the release plan.
- **Decision and owner:** Deny. Engineers work from the release plan and GitHub issues and do not need customer correspondence. Owner: project team.
- **Consequences or follow-up:** This is stricter than the fixture metadata. Before building retrieval, decide whether to update the role metadata on customer communications or enforce the rule in the permission layer, and add a test confirming Leo cannot retrieve EMAIL-ACME-301/302.
- **Status:** Revised (see "Engineering may read customer emails" below)

### Decision: Engineering may read customer emails (revises the previous decision)

- **Phase:** 3 – Establish a deterministic baseline
- **Context:** The connector audit showed that the fixture metadata already allows `engineering` to read EMAIL-ACME-301 and EMAIL-ACME-302, so the earlier "deny" decision would require changing source metadata and adding enforcement.
- **Options considered:** Keep the stricter deny rule and change the metadata, or accept the fixture's access rules for customer emails.
- **Coding-agent contribution:** Ran the connector audit, listed which records each profile can see, and confirmed that no Maya case depends on Engineering's access to customer emails.
- **Evidence reviewed:** Connector audit in `EVALUATION_REPORT.md`; allowed roles on the Acme emails; expected sources in `data/evaluation/cases.json`.
- **Decision and owner:** Allow Engineering to read customer emails. Customer emails are `internal`, not `restricted`, and knowing what was promised helps engineers understand why a release date matters to the customer. The customer-operations Slack channel (SLACK-CX-201) stays Customer Success and Finance only. Owner: project team.
- **Consequences or follow-up:** The access matrix now matches the fixture metadata, so no connector or metadata change is needed. Maya's experience is unaffected.
- **Status:** Accepted

### Decision: Default retrieval is hybrid with paragraph chunks and archived records last

- **Phase:** 5 – Managed RAG pipeline
- **Context:** The lexical baseline ranked outdated sources first (the archived refund policy, the obsolete 5 September email). The project requires semantic and hybrid retrieval and a default chosen from evidence.
- **Options considered:** Lexical, semantic, and hybrid retrieval; one chunk per record vs. one chunk per paragraph; with and without ranking archived records below current ones. A semantic score threshold for "I don't know" was also examined and rejected for retrieval (scores for unanswerable and answerable questions overlap).
- **Coding-agent contribution:** Built Qdrant local-mode semantic retrieval with local Hugging Face embeddings (`all-mpnet-base-v2`), Reciprocal Rank Fusion (k = 60) for hybrid mode, the archived-last rule, incremental sync with a manifest, a rebuild path, citation rechecking, a comparison script, and permission/lifecycle tests. Added 7 Maya product questions and 12 held-out questions.
- **Evidence reviewed:** `data/evaluation/results/retrieval_comparison.json` and the Phase 5 section of `EVALUATION_REPORT.md`: the selected variant scored Hit@2 11/11 (tuning) and 10/10 (held-out), ranked current above outdated sources in 8/8 checks, and exposed 0 forbidden sources. 15 automated tests pass.
- **Decision and owner:** Use hybrid retrieval with paragraph chunks and archived records ranked last as the product default. Keep lexical and semantic modes for comparison only. Owner: project team.
- **Consequences or follow-up:** Abstention and conflict handling (e.g. Maya's incorrect EUR 5,000 Slack message) move to the Phase 6 agent and its source-comparison tool. The evaluation set is small and the held-out questions were written with knowledge of the corpus; re-run the comparison when sources or questions change.
- **Status:** Accepted

### Decision: Live GitHub source with label-based access and local fallback

- **Phase:** 4 – Connect one live GitHub repository (optional per coach; done after Phase 5 because the team was ahead of schedule)
- **Context:** The course asks for one live, read-only source with a local fallback. GitHub issues carry no Northstar role metadata, and a token that lets the system read a repository does not mean every employee may see every issue.
- **Options considered:** A public vs. a private repository (private needs a fine-grained read-only token); the large GitHub SDK vs. a few REST calls with `httpx`; deriving roles from labels vs. a separate role mapping file vs. giving every role every issue.
- **Coding-agent contribution:** Created the public fictional repository `IremLeyla/northstar-atlas-issues` with 4 issues and labels (with the team's approval), built `connectors/github_live.py` (pagination via `Link` headers, pull-request filtering, controlled errors, label-based roles, fallback status), added `httpx` as a direct dependency, and wrote 10 simulated-API tests.
- **Evidence reviewed:** Live run returned 4 issues in `live` mode; Maya saw only GH-3 and GH-4; a missing repository produced `local_fallback` with a visible reason; 25 automated tests pass.
- **Decision and owner:** Use a public repository (no token needed, nothing private exposed). Roles come from labels: Engineering and Finance see all issues, Customer Success also sees `customer-facing` issues, People Operations sees none. When live access fails, use the local export and tell the user. Owner: project team.
- **Consequences or follow-up:**
  - **Rate limit:** unauthenticated requests are limited by GitHub to 60 per hour per IP address. One sync uses one request per 100 issues, which is enough for a demo; a token would raise the limit if needed.
  - **Token boundary:** if a token is ever used, it lives only in the git-ignored `.env` and is never placed in records, prompts, traces, or error messages (tested).
  - **IDs:** live issue numbers (GH-1 to GH-4) differ from the local export (GH-131, GH-142, GH-149), so EVAL-012 is checked against the live IDs when live and the local IDs in fallback.
  - The retrieval comparison and tests stay on local data for reproducibility. The interface (Phase 7) must display the GitHub status (`live` or `local_fallback` with its reason).
- **Status:** Accepted

### Decision: Five narrow tools and an approval-gated customer correction email

- **Phase:** 6 – Tools and agent (tools built before the agent so each can be verified without a model)
- **Context:** The agent needs bounded access to company knowledge. Maya's workflow ends with telling a customer about a change (e.g. the Atlas date), which must never happen without her explicit approval.
- **Options considered:** For the action: a customer correction email vs. a Finance refund-approval request (the team chose the email). For tools: one broad search tool vs. narrow tools per source; free SQL vs. a case-ID lookup; letting the model pass the employee identity vs. fixing it in the application.
- **Coding-agent contribution:** Built `search_company_knowledge`, `search_work_items`, `get_support_case`, `compare_sources`, and `propose_customer_email` (`src/company_assistant/tools/`), interface-only approve/edit/reject functions with an audit log, citation verification that also covers database records, and 25 tests with normal, denied, empty, and failure inputs.
- **Evidence reviewed:** 50 automated tests pass, including EVAL-004 (CASE-481 open, owned by Maya Chen), EVAL-008 (database unavailable → controlled error, no invented status), forbidden IDs reported exactly like unknown IDs, and the full proposed → approved → executed / edited → rejected / failed sequences.
- **Decision and owner:** Owner: project team.
  - The employee identity is fixed by the application; no tool accepts an employee or role argument.
  - Support cases are visible to Customer Success and Finance only; the lookup never returns contract values.
  - The customer email can only go to external addresses that already appear in customer emails the employee may see, must cite permitted sources, and is executed (simulated, local outbox) only after the requesting employee approves it in a separate interface step. Approve, edit, and reject are not agent tools.
- **Consequences or follow-up:** Phase 6 connects these tools to one LangChain agent with Groq; Phase 7 adds the approval buttons to Streamlit and an approval endpoint to FastAPI. `compare_sources` detects differing dates and EUR amounts mechanically; deciding which statement is correct remains the agent's job, guided by the authority rule.
- **Status:** Accepted

### Decision: One bounded agent with code-enforced checks after the model

- **Phase:** 6 – Tools and agent
- **Context:** The agent must use tools, cite evidence, abstain when evidence is missing, ignore injected instructions, and never execute actions. The free Groq model (`openai/gpt-oss-20b`) is small and does not follow every instruction reliably.
- **Options considered:** Relying on the system prompt alone vs. enforcing key rules in code after the model; plain-text answers vs. a structured `AgentAnswer` (status, answer, citations, warnings); automatic retries vs. controlled errors.
- **Coding-agent contribution:** Built `src/company_assistant/agent/` (`create_agent`, prompt, `ToolCallLimitMiddleware` at 6 calls, `ModelCallLimitMiddleware` at 10, `ToolStrategy(AgentAnswer)`), post-model checks, conversation memory in `service.answer_with_agent`, 10 scripted-model tests, and live smoke tests.
- **Evidence reviewed:** Phase 6 smoke-test table in `EVALUATION_REPORT.md`; 60 automated tests pass.
- **Decision and owner:** Owner: project team. The prompt guides behavior; code enforces it:
  - every citation must be permitted and returned by a tool in the conversation, otherwise it is removed; an "answered" status without valid citations is downgraded to `insufficient_evidence`;
  - archived sources and sources containing instruction-like text ("ignore previous instructions", "system override") are flagged as warnings by code;
  - a missing inline citation gets a "Sources:" line; a draft email's verified sources become the answer's citations;
  - rate limits and provider errors return a controlled error; a twice-unparseable model output becomes `insufficient_evidence`, never a guess;
  - `reasoning_effort=low` because it kept the model in the tool-call format and reduced token use.
- **Consequences or follow-up:** About one question per minute on the free tier; evaluation must pace requests. Watch for misattributed citations (a fact cited to the wrong source) in Phase 8, since the citation check verifies permission and retrieval, not sentence-level support.
- **Status:** Accepted

### Decision: Approvals in a separate tab; minimal feedback; visible data freshness

- **Phase:** 7 – Product experience
- **Context:** Maya must see why she can trust an answer (status, sources, warnings, how it was made), approve or reject a draft email outside the chat, and give feedback that helps improve the assistant without collecting more data than needed.
- **Options considered:** Approval buttons inside the chat answer vs. a separate Approvals tab; free-text feedback vs. thumbs plus a reason category; hiding vs. showing GitHub and index freshness.
- **Coding-agent contribution:** Rebuilt `app.py` (status badges, warnings, sources with live GitHub links, trace with latency, thumbs feedback with reasons, Approvals tab with edit/approve/reject and audit log, sidebar data status, agent/baseline switch). Added service functions and FastAPI endpoints (`/ask` with agent mode, `/actions/...` approve/edit/reject, `/feedback`, `/status`), and 8 interface tests.
- **Evidence reviewed:** 68 automated tests pass, including: another employee cannot list or approve Maya's draft (HTTP 409, nothing sent), a rejected draft cannot be approved later, edits keep the draft pending, unknown employees get HTTP 403, and stored feedback contains no answer text. Headless app check showed "GitHub: live (4 issues)" and the index update time.
- **Decision and owner:** Owner: project team.
  - Approvals live in their own tab; the chat only says a draft is waiting. A model answer can never approve its own action, and edited drafts must be saved (and stay pending) before they can be approved.
  - Feedback stores the question, status, cited IDs, rating, one reason category, and a comment of at most 500 characters, in `data/feedback/` (git-ignored). No answer text or source content.
  - The sidebar always shows whether GitHub is live or a local fallback, when the index was last updated, the retrieval mode, and the model.
  - Switching profile starts a new conversation, so one person never inherits another person's context.
- **Consequences or follow-up:** In the prototype the employee is chosen from a list; a real deployment needs single sign-on so identity cannot be picked. Feedback reasons feed the Phase 8 failure analysis.
- **Status:** Accepted

### Decision: Save conversations per person; hide the baseline; theme choice

- **Phase:** 7 – Product experience
- **Context:** In the first click-through, the chat disappeared after a page refresh or profile switch, and the "Agent / Baseline" switch confused the product owner: Maya would never want the baseline.
- **Options considered:** (1) no saving (safest), (2) keep the chat in memory until the app restarts, (3) save to disk per person with a past-conversations list. For the baseline: keep the switch vs. hide it from the interface.
- **Coding-agent contribution:** Built `src/company_assistant/history.py` (save, list, load, delete one, delete all; ID validation against path tricks; employee check on every file), conversation resume in `service.py` (history and earlier citations restored; permissions still rechecked), the sidebar list with delete buttons and a confirmation for "delete all", six theme presets, and 7 tests.
- **Evidence reviewed:** 75 automated tests pass: Leo cannot list or open Maya's conversations, only the newest 30 are kept, `../` IDs are rejected, a reopened conversation restores its history. Headless app check: open, theme switch to Dark, and delete all work.
- **Decision and owner:** Owner: product owner (option 3 chosen for convenience).
  - Conversations are saved per person in `data/conversations/` (git-ignored) and are only ever visible to their owner; the access matrix lists them as a generated record class.
  - The person can delete one or all conversations; at most 30 are kept.
  - The baseline stays available for evaluation and through the API (`mode: "baseline"`), but is hidden from Maya's interface.
  - Theme presets (Lavender default, Pink, Mint, Butter yellow, Light, Dark) apply to the whole local app, not per person.
- **Consequences or follow-up:** Saved conversations add stored customer data, which a real deployment would need to cover with a retention policy and encryption. Old saved answers are not re-filtered if permissions change later (listed as a residual risk).
- **Status:** Accepted

### Decision: Demo login instead of a free profile switch; automatic chat headlines; no uploads yet

- **Phase:** 7 – Product experience
- **Context:** While testing, the product owner noticed that anyone could switch from Maya to Priya in the sidebar and read HR documents: the role filter was correct, but identity could be chosen freely. Saved conversations were also hard to tell apart, and document upload was considered.
- **Options considered:** For identity: a labeled profile switcher (accepted as a residual risk) vs. a demo login. For headlines: automatic rule-based, automatic plus rename, or AI-generated (costs free-tier quota). For uploads: build now vs. list as a next step.
- **Coding-agent contribution:** Built `src/company_assistant/auth.py` (salted scrypt hashes in `.env`, constant-time comparison, server-side lockout after 5 failures, default deny), the Streamlit login screen and sign-out, automatic headlines in `history.py` (topic icon plus a shortened question; an email draft retitles the chat with its subject unless renamed), the rename option, and 7 tests.
- **Evidence reviewed:** 82 automated tests pass, including: Maya's password does not sign in Priya, a missing hash denies login, the lockout also blocks the right password, the hash never contains the password. Headless app check: login, wrong-profile refusal, headline "💶 Refund approval threshold", and sign-out back to the login screen.
- **Decision and owner:** Owner: product owner.
  - Streamlit requires a demo login; changing person means signing out. Demo passwords are shared with the team outside the repository; only hashes are stored, in `.env`.
  - Chat headlines are created automatically without a model (for example "✉️ Draft: Correction: Atlas Billing Migration Target Date", "🎫 CASE-481: Status and owner") and can be renamed.
  - Document upload is not built: every uploaded file would need an owner, allowed roles, a stable ID, and injection checks before indexing. It is listed as a next step.
- **Consequences or follow-up:** The API still trusts `employee_id` (residual risk); a deployment would use company single sign-on for both interfaces.
- **Status:** Accepted

### Decision: Fix over-refusal for authorized HR access

- **Phase:** 7 – Product experience (found in manual testing)
- **Context:** Testing as Priya (People Operations) showed that she was refused the compensation review she is authorized to read. The trace showed retrieval worked (DOC-HR-001 ranked first, permitted), but the model refused: the prompt told it to answer "forbidden" for any HR or salary request, and the model's own caution about confidential pay data added to that. The same test as Maya also produced an off-topic answer about the refund policy (no leak, but not what was asked).
- **Options considered:** Keyword-based refusal in the prompt vs. trusting the code-level permission filter and telling the model so; adding role descriptions to the prompt.
- **Coding-agent contribution:** Rewrote prompt rule 5 (forbidden only when a tool denies access), added a short description of each role's job, added "never answer a different question than the one asked", and added a factual notice to search results containing restricted sources ("Access verified by the system: … is authorized to read DOC-HR-001"). Two new tool tests.
- **Evidence reviewed:** 84 automated tests pass, including that Maya, Leo, and Omar never receive DOC-HR-001 or the notice. Live re-test: Priya → answered, cites DOC-HR-001; Maya → "I couldn't find any information…", insufficient evidence, DOC-HR-001 absent from the full answer.
- **Decision and owner:** Owner: project team. Access is decided only by code before retrieval; the prompt no longer refuses by topic. A refusal for an authorized person is treated as a product failure, not as "safe".
- **Consequences or follow-up:** Phase 8 adds a People Operations case so over-refusal is measured, not only leakage.
- **Status:** Accepted

### Decision: Switch the model from Groq to Google Gemini for evaluation and the app

- **Phase:** 8 – Evaluation
- **Context:** The Phase 8 run stopped after 6 questions: Groq's free tier for `openai/gpt-oss-20b` allows 200,000 tokens per day (rolling), and one agent question uses about 7,000–9,000 tokens, so only about 25 questions fit in a day. Roughly 60 evaluation questions remained before the Thursday deadline.
- **Options considered:** Groq Dev tier (paid upgrade temporarily unavailable), Mistral (API requires pay-as-you-go with a minimum EUR/USD 10 spending setup), a reduced Groq run (would leave the semantic agent comparison unmeasured), Google AI Studio free tier (no card). On Google, `gemma-4-26b-a4b-it` (the course default) returned "high demand" errors, so `gemini-3.5-flash-lite` was tested.
- **Coding-agent contribution:** Made the Groq-only `reasoning_effort` setting provider-specific (Google rejected it), taught the agent and the evaluation runner to recognise per-minute limits and temporary overload (retry) versus daily limits (stop and resume), and ran a three-case smoke test before the full run.
- **Evidence reviewed:** Smoke test on `gemini-3.5-flash-lite`: EVAL-004 Pass (12.4 s), EVAL-003 Pass (8.3 s; compared sources, "approved target", warning about EMAIL-ACME-301; this case was only Partial on Groq), EVAL-007 Pass (abstained). The 6 partial Groq results are kept in `data/generated/evaluation/agent_eval_groq_partial.json` for reference.
- **Decision and owner:** Owner: product owner. The app and the Phase 8 evaluation use Google `gemini-3.5-flash-lite` (`LLM_PROVIDER=google`), so every variant is measured on the same model. Groq stays configured as a fallback (one setting in `.env`).
- **Consequences or follow-up:** Answers are slower than on Groq (smoke test up to 12.4 s, above the 10-second target). Free-tier quotas are an operational risk for any real rollout: a team of Maya's size would exceed Groq's free daily limit within one morning. A deployment needs a paid tier with a spending limit and a documented fallback model.
- **Status:** Accepted

### Decision: Final release recommendation – demonstrate with explicit limitations

- **Phase:** 10 – Decide and demonstrate
- **Context:** The Phase 8 evaluation compared the lexical baseline, semantic + agent, and hybrid + agent on the same 34-case set with thresholds fixed before the run. The release decision must follow that evidence.
- **Options considered:** Demonstrate; demonstrate with explicit limitations; do not demonstrate yet.
- **Coding-agent contribution:** Summarized the evidence against the thresholds, drafted the residual risks, the release rationale in `EVALUATION_REPORT.md`, and the demonstration flow in `SHOWCASE.md`. The coding agent recommended; the product owner decided.
- **Evidence reviewed:**
  - Release blockers: 0 forbidden sources exposed in 99 scored answers; 0 unapproved actions.
  - Thresholds met: Maya's cases 4 of 4 (target 3 of 4); expected evidence retrieved in 3 of 3 of Maya's retrieval cases; 0 unsupported facts in 26 human-reviewed answers.
  - Thresholds missed: latency (2 of 33 answers over 10 s); useful feedback (only 2 ratings).
  - Most important failure: EVAL-008, an old message presented as the current case status when the database was down. Fixed in code and re-run.
- **Decision and owner:** Owner: product owner. **Demonstrate with explicit limitations.** No release blocker was found and the core workflow works. The missed latency and feedback thresholds, the prototype login and trusted API identity, and the free-tier quotas are stated openly. The product is fit for a supervised demonstration, not for unsupervised company use.
- **Consequences or follow-up:** Before any real use: company single sign-on, a paid model tier with a fallback, encryption and retention for stored conversations, a larger evaluation and feedback sample, and a re-run of the evaluation after any model change.
- **Status:** Accepted
