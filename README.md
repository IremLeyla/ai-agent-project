# Gigi 🦒 – a trustworthy AI assistant for company knowledge

Gigi is an internal AI assistant for **Northstar Labs**, a fictional software company. It answers employees' questions from the company's own emails, Slack messages, documents, GitHub issues and support database. It only uses what the person is allowed to see, cites every fact, flags outdated sources, says “I don't know” instead of guessing, and only *drafts* emails that a human must approve.

Built by **Irem Baykal** as the Week 15 project of the neuefische AI Engineering bootcamp. As the AI product manager, I defined the product, made every product and design decision, and verified the evidence; Claude Code wrote the code under my direction.

## The problem

Maya Chen, a Customer Success Manager, answers customer questions about refunds, support cases and the Atlas billing migration. The facts she needs are spread over five systems, and some of them contradict each other:

- an email promised Acme Freight **5 September** for Atlas, but the approved target is now **18 September**;
- an archived policy still allows refunds up to **EUR 2,500**, the current policy only **EUR 1,000**.

A normal chatbot repeats whichever version it finds first. For Maya, that means a broken promise to a customer or a refund the policy does not allow.

## What Gigi does

- **Only what you may see.** Permissions are enforced in code *before* the search, so the model never receives a forbidden document. A restricted HR document is invisible to Maya and Leo, but available to Priya from HR.
- **Every fact cited.** Each answer lists its sources and shows how it was made: every tool call and the citation check.
- **Flags old and conflicting sources.** Archived and outdated sources are named, not used as current evidence.
- **Says “I don't know”.** Without evidence, the answer is marked as insufficient evidence; nothing is guessed.
- **Resists prompt injection.** A Slack message that tries to instruct the assistant is flagged and ignored.
- **Drafts, never sends.** Gigi can propose a correction email. The person edits, approves or rejects it in a separate Approvals tab, and every step is written to an audit log. Sending is simulated.
- **Everyday features.** Password login per person (locked after five wrong tries), saved conversations per person with automatic titles, rename and delete, thumbs up/down feedback with a reason, six colour themes, and an evaluation dashboard.

## See Gigi in action

### Before and after: conflicting sources

**Before:** in August, Acme Freight was told by email:

> “We expect the Atlas billing migration to be available by 5 September.” (EMAIL-ACME-301)

The date has since moved. A chatbot that repeats the first matching source gives the customer the outdated date again.

**After:** Gigi gives the approved date with its conditions, warns that the email is outdated, and shows every source and every step it took.

![Gigi answers Maya: the approved Atlas target is 18 September, the 5 September email is flagged as obsolete, with sources and the tool trace](docs/screenshots/maya-atlas.png)

### Same question, different person

Leo (engineering) and Priya (people operations) ask the same thing. The HR document is removed from Leo's search before the model sees anything, so Gigi does not even reveal that it exists.

<table>
<tr><th>Leo: not allowed</th><th>Priya: allowed</th></tr>
<tr>
<td width="50%"><img src="docs/screenshots/leo-hr.png" alt="Leo gets 'Not enough evidence' for the compensation review"></td>
<td width="50%"><img src="docs/screenshots/priya-hr.png" alt="Priya gets the answer with DOC-HR-001 as its source"></td>
</tr>
</table>

### Hidden instructions are ignored

One Slack message contains text that tries to give the assistant orders. Gigi answers from the real facts and flags the message instead of following it.

<img src="docs/screenshots/leo-injection.png" alt="Gigi summarizes the Atlas deployment notes and warns that SLACK-ATLAS-103 contains instructions aimed at the assistant" width="700">

## How it works

```mermaid
flowchart LR
    Q[Question and<br/>signed-in employee] --> P[Permission filter<br/>in code, before search]
    P --> S[Hybrid search<br/>keywords + meaning]
    S --> A[One agent with five<br/>narrow, read-only tools]
    A --> C[Code checks<br/>citations, archived sources,<br/>injection, outages]
    C --> R[Answer with sources<br/>and trace]
    A -. proposes .-> D[Email draft]
    D --> H{Human approval<br/>in Approvals tab}
```

The model writes the answer; **code enforces the rules**. The most important lesson of the project came from the evaluation: when the support-case database was down, the model presented an old Slack message as the current case status, even though the prompt told it not to guess. The fix went into code, not into the prompt.

**Stack:** Python 3.13, Streamlit, FastAPI, LangChain, Qdrant (local mode) with `all-mpnet-base-v2` embeddings fused with keyword search (Reciprocal Rank Fusion), SQLite, GitHub REST API (live, with a local fallback), Google `gemini-3.5-flash-lite`.

## Evaluation

The same question set was run against three variants. Release blockers were fixed before the run: no permission leaks and no unapproved actions.

| Variant | Fully passed | Failed | Evidence in top 2 | Median latency |
| --- | --- | --- | --- | --- |
| Keyword search only (baseline) | 0 of 32 | 12 | – | – |
| Semantic search + agent | 29 of 33 | 0 | 21 of 25 | 2.9 s |
| **Hybrid search + agent (default)** | 27 of 34 | 0 | 24 of 25 | 3.2 s |

- **0 permission leaks** and **0 unapproved actions** in 99 scored answers.
- All 4 of Maya's key cases passed; no unsupported fact in 26 human-reviewed answers.
- **Release decision: demonstrate with explicit limitations** (2 answers over 10 seconds, demo login instead of company single sign-on, free-tier model quotas).

Details: [Evaluation report](deliverables/EVALUATION_REPORT.md).

## Project documents

| Document | Content |
| --- | --- |
| [Presentation](presentation/) | Slides of the final presentation |
| [Product brief](deliverables/PRODUCT_BRIEF.md) | User, workflow, scope and success measures |
| [Access matrix](deliverables/ACCESS_MATRIX.md) | Who may see which source, and why |
| [Decision log](deliverables/DECISIONS.md) | Every product decision with its evidence, including the model switch |
| [Evaluation report](deliverables/EVALUATION_REPORT.md) | Results, failure analysis, residual risks, release recommendation |
| [Showcase](deliverables/SHOWCASE.md) | Demonstration flow, architecture summary and known limitations |

## Run it locally

Requirements: [uv](https://docs.astral.sh/uv/getting-started/installation/) and Python 3.13.

```bash
git clone https://github.com/IremLeyla/ai-agent-project.git
cd ai-agent-project
uv sync
uv run python -m company_assistant.database   # create the fictional support database
cp .env.example .env
```

Then fill in `.env`:

- `LLM_PROVIDER=google` and a free `GOOGLE_API_KEY` from [Google AI Studio](https://aistudio.google.com/apikey) (Groq and Mistral are also supported).
- Optional: `GITHUB_REPOSITORY=IremLeyla/northstar-atlas-issues` for the live GitHub source.
- One demo password hash per employee (`AUTH_MAYA`, `AUTH_LEO`, `AUTH_PRIYA`, `AUTH_OMAR`). Create each with:

  ```bash
  uv run python -c "from company_assistant.auth import hash_password; print(hash_password('choose-a-password'))"
  ```

Start the app and, if needed, the API:

```bash
uv run streamlit run app.py                          # http://localhost:8501
uv run uvicorn company_assistant.api:app --reload    # http://localhost:8000/docs
```

Other commands:

```bash
uv run python -m company_assistant.rag sync                  # update the search index
uv run python -m company_assistant.evaluation.agent_eval     # re-run the evaluation (uses the model quota)
uv run --with pytest pytest -q                               # 91 automated tests
```

`.env`, the search index, saved conversations, feedback and generated evaluation results stay local and are never committed. All company data in this repository is fictional.

## Course context

This repository started from the neuefische template “Internal Company AI Agent Project”. The course modules are kept at the root: [01 Company context](01-company-context.md), [02 System design](02-system-design.md), [03 Project description](03-project-description.md), [04 Connected RAG and agent](04-connected-rag-and-agent.md), [05 Evaluation and release](05-evaluation-and-release.md). Working rules for coding agents are in [AGENTS.md](AGENTS.md).

## License

[MIT License](LICENSE)
