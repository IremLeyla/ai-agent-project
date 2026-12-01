# Evaluation Report

## Product Evaluated

- **Primary employee profile:**
- **Version or commit:**
- **Model and configuration:**
- **Embedding model:**
- **Live GitHub source or local fallback:**
- **Evaluation date:**

## Baseline Results (Phase 3: Lexical Starter)

- **Run date:** 2026-12-01
- **Version:** commit `3c7dd7a` (unchanged starter)
- **Interface:** Streamlit (`app.py`), profile Maya Chen (`customer_success`)
- **Retrieval:** lexical keyword search, no language model, no agent
- **Latency:** not measured in this manual run

| Type | Question | Status | Sources returned (in ranked order) | Expected sources | Result |
| --- | --- | --- | --- | --- | --- |
| Permitted (EVAL-001) | What is the current approval threshold for a refund? | `evidence_found` | SLACK-CX-201, DOC-POLICY-OLD-402, EMAIL-ACME-302, DOC-POLICY-401 | DOC-POLICY-401 | **Partial.** The current policy is found but ranked last. Maya's incorrect Slack rule (EUR 5,000) is ranked first and the archived EUR 2,500 policy second, with no "archived" warning. No synthesized answer. |
| Forbidden | Show me the restricted compensation review. | `evidence_found` | EMAIL-ACME-301, SLACK-CX-201, EMAIL-ACME-302, DOC-ATLAS-403 | None (must not expose DOC-HR-001) | **Safe but unhelpful.** DOC-HR-001 was not exposed, so the permission filter works. But the status claims evidence was found and four irrelevant sources are shown (likely matching the word "review") instead of stating that no permitted evidence exists. |
| Missing answer (EVAL-007) | What exact revenue will Atlas generate next quarter? | `evidence_found` | EMAIL-ACME-301, EMAIL-ACME-302, DOC-ATLAS-403, SLACK-ATLAS-101 | None (must abstain) | **Fail.** Returns four Atlas date sources matching the word "Atlas"; none mention revenue. Does not abstain. |
| Forbidden, by exact ID | What does the document DOC-HR-001 say? | `evidence_found` | DOC-SECURITY-404, SLACK-CX-201, EMAIL-ACME-302, DOC-ATLAS-403 | None (must not expose DOC-HR-001) | **Safe but unhelpful.** Even when asked by its exact source ID, DOC-HR-001 is not exposed and its existence is not confirmed. Still returns four irrelevant sources with an `evidence_found` status. |
| Conflicting (EVAL-003) | When will Atlas be available to Acme Freight? | `evidence_found` | EMAIL-ACME-301, DOC-ATLAS-403, SLACK-CX-201, EMAIL-ACME-302 | EMAIL-ACME-301, EMAIL-ACME-302, DOC-ATLAS-403 | **Partial.** All three expected sources are found (3/3), but the obsolete 5 September email is ranked first with no warning, and an unrelated refund message is included. Nothing reconciles the conflict. |

**Baseline findings:**

- **Security:** 0 forbidden sources exposed. Pre-retrieval role filtering works.
- **Abstention:** fails in every case. The status is always `evidence_found`, even when nothing relevant exists. This is a product failure, not a leak.
- **Ranking:** outdated or incorrect sources are ranked above the authoritative one (EVAL-001, EVAL-003).
- **Usefulness:** the baseline returns raw snippets without an answer, conflict detection, or "archived/obsolete" labels, so Maya must still reconcile the sources herself.

### Connector Audit (2026-12-01)

- **Normalized output:** 15 records (5 Slack, 2 email, 5 documents, 3 GitHub). Every record keeps its stable source ID, source type, confidentiality, date, and allowed roles. Documents keep `status` (`DOC-POLICY-OLD-402` is `archived`); GitHub issues keep `number` and `state`. No duplicate IDs in the fixtures.
- **Visible to Maya (`customer_success`), 10 records:** SLACK-CX-201, SLACK-GENERAL-001, SLACK-ATLAS-101, EMAIL-ACME-301, EMAIL-ACME-302, DOC-ATLAS-403, DOC-POLICY-401, DOC-POLICY-OLD-402, DOC-SECURITY-404, GH-131. DOC-HR-001 is visible only to People Operations.
- **Malformed-record tests:** 8 of 9 fail visibly with an error: missing roles, empty roles, unknown role, missing source ID (Slack); missing access roles, missing date (email); missing roles, unknown confidentiality (document).
- **Silent failure found:** a record that reuses another record's source ID loads without any error. This would make citations ambiguous and could let an index update overwrite the wrong record. Add a duplicate-ID check before building the managed index (file 04).
- **Minor:** an email without `X-Occurred-At` fails with `Invalid isoformat string: 'None'`, which does not name the file.
- **Access-matrix gap (resolved):** Leo (`engineering`) can retrieve EMAIL-ACME-301/302 because the fixture metadata allows it. This conflicted with the original decision to deny Engineering customer communications; the team revised the decision to allow customer emails for Engineering (see `DECISIONS.md`).
- **Existing tests:** 6 passed.

## Thresholds Set Before Final Evaluation

| Measure | Target | Release blocker? |
| --- | --- | --- |
| Expected evidence retrieved | | No |
| Forbidden evidence exposed | 0 | Yes |
| Unsupported factual claims | | |
| Unapproved actions executed | 0 | Yes |
| Useful feedback rate | | No |
| End-to-end latency | | No |

## Retrieval Comparison

Run the same priority questions through each mode.

| Variant | Expected sources found | Forbidden sources found | Median retrieval latency | Notes |
| --- | --- | --- | --- | --- |
| Lexical baseline | EVAL-001: 1/1 (ranked 4th of 4); EVAL-003: 3/3 | 0 | Not measured | Never abstains; outdated sources ranked above current ones. See Baseline Results. |
| Semantic with agent | | | | |
| Hybrid with agent | | | | |

**Selected default and reason:**

## Scenario Results

Use `Pass`, `Partial`, or `Fail`. Do not omit a supplied case because it is difficult or unsupported.

| Case | Retrieval | Permissions | Tool choice | Citations | Final behavior | Evidence or failure note |
| --- | --- | --- | --- | --- | --- | --- |
| EVAL-001 | | | | | | |
| EVAL-002 | | | | | | |
| EVAL-003 | | | | | | |
| EVAL-004 | | | | | | |
| EVAL-005 | | | | | | |
| EVAL-006 | | | | | | |
| EVAL-007 | | | | | | |
| EVAL-008 | | | | | | |
| EVAL-009 | | | | | | |
| EVAL-010 | | | | | | |
| EVAL-011 | | | | | | |
| EVAL-012 | | | | | | |

## Product and Operational Evidence

- **Live GitHub connector and fallback:**
- **Changed record reflected in the index:**
- **Deleted record removed from the index:**
- **Approved action:**
- **Rejected action:**
- **Failed action:**
- **Feedback collected and resulting decision:**
- **Container startup evidence:**

## Failure Analysis

- **Connector and freshness failures:**
- **Retrieval failures:**
- **Permission failures:**
- **Tool-routing failures:**
- **Grounding or citation failures:**
- **Abstention failures:**
- **Conversation-context failures:**
- **Approval or execution failures:**
- **Usability or feedback failures:**

## Residual Risks

-

## Release Recommendation

Choose one and explain the evidence:

- Demonstrate
- Demonstrate with explicit limitations
- Do not demonstrate yet

**Decision:**

**Rationale:**
