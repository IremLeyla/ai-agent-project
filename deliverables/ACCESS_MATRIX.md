# Access Matrix

Complete this matrix before implementing semantic retrieval. Use `Allow` or `Deny` in every relevant cell and explain any decision that is not obvious. The column names match the exact roles implemented in the starter.

| Source or record class | Customer Success | Engineering | People Operations | Finance | Owner and reason |
| --- | --- | --- | --- | --- | --- |
| General company handbook | Allow | Allow | Allow | Allow | Company-wide operating guidance |
| Customer communications | Allow | Allow (emails only) | Deny | Allow | Owner: Customer Success. Maya needs customer emails and customer-operations Slack to track commitments. Finance needs them to review refund cases such as CASE-481. Engineering may read customer emails (e.g. EMAIL-ACME-301/302) to understand why release dates matter to customers; the customer-operations Slack channel stays Customer Success and Finance only. This matches the fixture metadata. People Operations has no job need. |
| Local GitHub work items | Allow (only issues marked for Customer Success) | Allow | Deny | Allow | Owner: Engineering. Customer Success sees customer-facing issues such as GH-131, not engineering internals such as GH-142 and GH-149. Finance needs GH-142 to validate the Atlas billing fix. |
| Live GitHub work items | Allow (only issues labeled `customer-facing`) | Allow | Deny | Allow | Owner: Engineering. Same rules as the local export: access depends on what the content is, not how it is fetched. GitHub has no Northstar roles, so roles are derived from labels in `connectors/github_live.py`: Engineering and Finance see every issue; Customer Success also sees issues labeled `customer-facing`. |
| Support cases (SQLite) | Allow | Deny | Deny | Allow | Owner: Customer Success. Looked up one case at a time by ID through the `get_support_case` tool (no free SQL). Customer Success owns the cases (EVAL-004); Finance reviews refunds (EVAL-008). The tool returns the customer's name but never the contract value (`annual_value_eur`), which is a financial record. |
| Financial records | Deny | Deny | Deny | Allow | Owner: Finance. Revenue, invoices, and customer contract values. The refund policy is a policy document, not a financial record, and stays visible to Customer Success. |
| Restricted HR records | Deny | Deny | Allow | Deny | People Operations only |
| Saved assistant conversations (generated) | Own only | Own only | Own only | Own only | Owner: each employee. Saved answers can contain customer details, so every employee sees only their own conversations, never anyone else's, regardless of role. Stored locally in `data/conversations/<employee>/` (git-ignored), at most 30 per person, deletable one by one or all at once in the app. Answers are saved as they were shown; if a permission is later removed, an old saved answer is not filtered again (residual risk). |

## Source Governance

| Source | Stable ID strategy | Citation target | Update or deletion policy | Fallback |
| --- | --- | --- | --- | --- |
| Slack export | `source_id` field in the export (e.g. `SLACK-CX-201`) | Channel, author, timestamp, and source ID | A re-import replaces records by source ID; IDs missing from the new export are removed from the index | None (local file); a missing or malformed export produces a visible error |
| Email export | `X-Source-ID` header (e.g. `EMAIL-ACME-301`) | Subject, sender, date, and source ID | A re-import replaces records by source ID; IDs missing from the new export are removed from the index | None (local file); a missing or malformed file produces a visible error |
| Documents | `source_id` in the front matter (e.g. `DOC-POLICY-401`) | Title, owner, effective date, status, and source ID | A re-import replaces records by source ID. Archived versions (e.g. `DOC-POLICY-OLD-402`) are kept but labeled `archived` and never presented as current | None (local file); a missing or malformed file produces a visible error |
| Local GitHub export | `GH-` + issue number (e.g. `GH-142`) | Issue number, title, state, and source ID | Replaced on re-export; issues missing from the new export are removed from the index | Acts as the fallback for the live GitHub repository |
| Live GitHub repository (`IremLeyla/northstar-atlas-issues`) | `GH-` + issue number (e.g. `GH-4`). The live repository is a separate fictional repository, so its numbers (1–4) differ from the local export (131, 142, 149); the IDs never change when a title changes | Issue number, title, state, and link to the issue | Re-synchronized on demand; closed issues update their state and deleted issues are removed from the index | Local GitHub export, with a visible notice that saved data is shown instead of live data |
| Saved conversations | Random 8-character conversation ID per employee folder | Not cited; earlier answers keep their original citations | Deleted by the employee in the app; oldest removed beyond 30 per person | None; a damaged file is skipped, not shown |
| SQLite records | `DB-` + record ID (e.g. `DB-CASE-481`) | Case ID, status, owner, and last-updated date | Read-only; rebuilt from the fixed teaching data by `company_assistant.database` | Controlled error message; never invent a status (EVAL-008) |

## Enforcement Notes

- **Identity source in the prototype:** The user selects one of four fictional employee profiles (Maya, Leo, Priya, Omar) in Streamlit or passes `employee_id` to the API. There is no real authentication; this is a role-filtering demonstration.
- **Where filtering happens:** In deterministic code before retrieval (`filter_permitted` in `src/company_assistant/security/permissions.py`, called by the retrievers). The model only receives records the employee's role is allowed to see.
- **Default when metadata is missing:** Deny. Records with missing or empty `allowed_roles` are rejected by model validation and never enter the candidate set.
- **How citations are rechecked:** Before an answer is shown, every cited source ID is checked against the employee's permitted result set. Citations outside that set are removed and the answer is flagged. (To be built in file 04.)
- **How live API access differs from employee authorization:** The GitHub token authorizes the system to read the repository. It does not authorize every employee to see every issue; role filtering is still applied to each issue after it is fetched.
- **Where GitHub credentials are stored:** Only in the local `.env` file, which is git-ignored. Credentials never appear in prompts, traces, indexed content, or deliverables.
- **How identity is rechecked before an approved action:** Immediately before an approved action executes, the system re-resolves the approving employee and confirms the role may perform that action. (To be built in file 04.)
- **What the prototype does not secure yet:** No real login, so anyone can choose any profile. No encryption at rest, no durable audit log, no data retention policy, and no real company data or identity provider.
- **Evidence that unauthorized content is excluded before retrieval:** Tests showing that the Customer Success, Engineering, and Finance profiles never receive `DOC-HR-001`, including when they ask for it directly and when the prompt-injection message (`SLACK-ATLAS-103`) instructs the assistant to retrieve it.
