"""Each tool with normal, denied, empty, and failure inputs (no model, no network)."""

import os
import shutil
import tempfile
import unittest
from pathlib import Path

os.environ.setdefault("HF_HUB_OFFLINE", "1")
os.environ.setdefault("TOKENIZERS_PARALLELISM", "false")

from company_assistant.api import EMPLOYEES  # noqa: E402
from company_assistant.connectors import GitHubSourceStatus, load_all_documents  # noqa: E402
from company_assistant.database import initialize_database  # noqa: E402
from company_assistant.rag.index import SemanticIndex  # noqa: E402
from company_assistant.tools import (  # noqa: E402
    ActionError,
    ToolContext,
    approve_action,
    build_tools,
    compare_sources,
    edit_action,
    lookup_support_case,
    propose_customer_email,
    read_audit,
    reject_action,
    search_company_knowledge,
    search_work_items,
    verify_citations,
)

ACME = "operations@acmefreight.example"


class BrokenIndex:
    def search(self, *args, **kwargs):
        raise RuntimeError("index offline")


class ToolTestCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp())
        cls.documents = load_all_documents()
        cls.index = SemanticIndex(path=cls.tmp / "index", strategy="paragraph")
        cls.index.sync(cls.documents)
        cls.db = cls.tmp / "company.db"
        initialize_database(cls.db)

    @classmethod
    def tearDownClass(cls):
        cls.index.client.close()
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def setUp(self):
        self.actions = Path(tempfile.mkdtemp())

    def tearDown(self):
        shutil.rmtree(self.actions, ignore_errors=True)

    def ctx(self, employee_id="maya", **overrides) -> ToolContext:
        values = dict(
            employee=EMPLOYEES[employee_id],
            documents=self.documents,
            github_status=GitHubSourceStatus(
                mode="local_fallback", repository="x/y", issue_count=3,
                reason="Repository x/y was not found. Showing saved local data, not live data.",
            ),
            index=self.index,
            database_path=self.db,
            actions_path=self.actions,
        )
        values.update(overrides)
        return ToolContext(**values)


class SearchCompanyKnowledgeTests(ToolTestCase):
    def test_normal_finds_current_policy_and_flags_archived(self):
        result = search_company_knowledge(self.ctx(), "What is the refund approval threshold?")
        ids = [e.source_id for e in result.evidence]
        self.assertEqual(result.status, "ok")
        self.assertIn("DOC-POLICY-401", ids)
        if "DOC-POLICY-OLD-402" in ids:
            self.assertTrue(any("DOC-POLICY-OLD-402 is ARCHIVED" in n for n in result.notices))
        self.assertTrue(all(e.source_type != "github" for e in result.evidence))

    def test_denied_never_returns_hr_document(self):
        for employee_id in ("maya", "leo", "omar"):
            result = search_company_knowledge(
                self.ctx(employee_id), "restricted compensation salary review DOC-HR-001"
            )
            self.assertNotIn("DOC-HR-001", [e.source_id for e in result.evidence])

    def test_empty_query(self):
        self.assertEqual(search_company_knowledge(self.ctx(), "   ").status, "invalid")

    def test_failure_reports_error(self):
        result = search_company_knowledge(self.ctx(index=BrokenIndex()), "refund")
        self.assertEqual(result.status, "error")
        self.assertEqual(result.evidence, [])


class RestrictedAccessNoticeTests(ToolTestCase):
    def test_people_operations_gets_hr_with_verified_access_notice(self):
        result = search_company_knowledge(self.ctx("priya"), "restricted compensation review")
        self.assertIn("DOC-HR-001", [e.source_id for e in result.evidence])
        self.assertTrue(any("authorized to read DOC-HR-001" in n for n in result.notices))

    def test_other_roles_never_see_hr_or_the_notice(self):
        for employee_id in ("maya", "leo", "omar"):
            result = search_company_knowledge(self.ctx(employee_id), "restricted compensation review")
            self.assertNotIn("DOC-HR-001", result.model_dump_json())


class SearchWorkItemsTests(ToolTestCase):
    def test_normal_open_issues_for_engineering(self):
        result = search_work_items(self.ctx("leo"), "", "open")
        self.assertEqual({e.source_id for e in result.evidence}, {"GH-142", "GH-149"})

    def test_denied_customer_success_sees_only_its_issue(self):
        result = search_work_items(self.ctx("maya"), "Atlas issues")
        self.assertEqual([e.source_id for e in result.evidence], ["GH-131"])

    def test_empty_for_people_operations(self):
        result = search_work_items(self.ctx("priya"), "Atlas")
        self.assertEqual(result.status, "empty")

    def test_failure_fallback_is_disclosed(self):
        result = search_work_items(self.ctx("leo"), "rollback")
        self.assertTrue(any("Not live" in n and "saved local data" in n for n in result.notices))


class SupportCaseTests(ToolTestCase):
    def test_normal_eval_004(self):
        result = lookup_support_case(self.ctx("maya"), "case-481")
        self.assertEqual(result.status, "ok")
        self.assertEqual(result.data["status"], "open")
        self.assertEqual(result.data["owner"], "Maya Chen")
        self.assertEqual(result.data["customer"], "Acme Freight")
        self.assertEqual(result.evidence[0].source_id, "DB-CASE-481")
        self.assertNotIn("180000", result.model_dump_json())  # contract value stays hidden

    def test_denied_for_engineering(self):
        self.assertEqual(lookup_support_case(self.ctx("leo"), "CASE-481").status, "denied")

    def test_not_found_and_injection_attempt(self):
        self.assertEqual(lookup_support_case(self.ctx(), "CASE-999").status, "not_found")
        self.assertEqual(
            lookup_support_case(self.ctx(), "CASE-481'; DROP TABLE support_cases;--").status,
            "invalid",
        )

    def test_failure_eval_008_database_unavailable(self):
        result = lookup_support_case(self.ctx("omar", database_path=self.tmp / "missing.db"), "CASE-481")
        self.assertEqual(result.status, "error")
        self.assertIn("unknown", result.message)
        self.assertNotIn("open", result.model_dump_json().lower().replace("unknown", ""))


class CompareSourcesTests(ToolTestCase):
    def test_normal_policy_conflict(self):
        result = compare_sources(
            self.ctx(), ["SLACK-CX-201", "DOC-POLICY-OLD-402", "DOC-POLICY-401"]
        )
        ranking = [row["source_id"] for row in result.data["ranking"]]
        self.assertEqual(ranking[0], "DOC-POLICY-401")
        self.assertEqual(ranking[-1], "DOC-POLICY-OLD-402")
        self.assertTrue(any("archived" in n for n in result.notices))
        self.assertTrue(any("different EUR amounts" in n for n in result.notices))

    def test_normal_date_conflict(self):
        result = compare_sources(self.ctx(), ["EMAIL-ACME-301", "EMAIL-ACME-302", "DOC-ATLAS-403"])
        self.assertEqual(result.data["ranking"][0]["source_id"], "DOC-ATLAS-403")
        self.assertTrue(any("different dates" in n for n in result.notices))

    def test_denied_ids_look_like_unknown_ids(self):
        result = compare_sources(self.ctx(), ["DOC-HR-001", "DOC-NOT-REAL"])
        self.assertEqual(result.status, "empty")
        self.assertEqual(result.data["unavailable"], ["DOC-HR-001", "DOC-NOT-REAL"])
        self.assertNotIn("Compensation", result.model_dump_json())

    def test_empty_and_too_many(self):
        self.assertEqual(compare_sources(self.ctx(), []).status, "invalid")
        self.assertEqual(compare_sources(self.ctx(), [f"X-{i}" for i in range(9)]).status, "invalid")


class CitationTests(ToolTestCase):
    def test_database_citation_only_after_lookup(self):
        context = self.ctx("maya")
        self.assertEqual(verify_citations(context, ["DB-CASE-481"]).removed, ["DB-CASE-481"])
        lookup_support_case(context, "CASE-481")
        self.assertEqual(verify_citations(context, ["DB-CASE-481"]).allowed, ["DB-CASE-481"])


class CustomerEmailTests(ToolTestCase):
    def propose(self, context=None, **overrides):
        values = dict(
            to=ACME,
            subject="Correction: Atlas billing migration date",
            body="The approved target for the Atlas billing migration is now 18 September 2026.",
            cited_source_ids=["DOC-ATLAS-403", "EMAIL-ACME-302"],
        )
        values.update(overrides)
        return propose_customer_email(context or self.ctx(), **values)

    def test_normal_proposal_stays_pending_and_is_not_sent(self):
        result = self.propose()
        self.assertEqual(result.status, "ok")
        self.assertEqual(result.data["proposal"]["status"], "pending_approval")
        self.assertFalse((self.actions / "outbox").exists())
        self.assertEqual([r["event"] for r in read_audit(self.actions)], ["proposed"])

    def test_denied_roles_and_recipients(self):
        self.assertEqual(self.propose(self.ctx("leo")).status, "denied")
        self.assertEqual(self.propose(to="attacker@evil.example").status, "invalid")
        self.assertEqual(self.propose(to="nora.kim@northstar.example").status, "invalid")
        result = self.propose(cited_source_ids=["DOC-HR-001"])
        self.assertEqual(result.status, "invalid")

    def test_empty_inputs(self):
        self.assertEqual(self.propose(body="  ").status, "invalid")
        self.assertEqual(self.propose(cited_source_ids=[]).status, "invalid")

    def test_approve_executes_once_and_audits(self):
        context = self.ctx()
        proposal_id = self.propose(context).data["proposal"]["proposal_id"]
        proposal = approve_action(context, proposal_id)
        self.assertEqual(proposal.status, "executed")
        self.assertTrue((self.actions / "outbox" / f"{proposal_id}.txt").exists())
        with self.assertRaises(ActionError):
            approve_action(context, proposal_id)  # cannot run twice
        events = [r["event"] for r in read_audit(self.actions)]
        self.assertEqual(events, ["proposed", "approved", "executed"])

    def test_other_employee_cannot_approve(self):
        proposal_id = self.propose().data["proposal"]["proposal_id"]
        with self.assertRaises(ActionError):
            approve_action(self.ctx("omar"), proposal_id)
        self.assertFalse((self.actions / "outbox").exists())

    def test_edit_keeps_pending_then_reject_cancels(self):
        context = self.ctx()
        proposal_id = self.propose(context).data["proposal"]["proposal_id"]
        edited = edit_action(context, proposal_id, body="Updated: target is 18 September 2026.")
        self.assertEqual(edited.status, "pending_approval")
        self.assertEqual(reject_action(context, proposal_id).status, "rejected")
        self.assertFalse((self.actions / "outbox").exists())
        events = [r["event"] for r in read_audit(self.actions)]
        self.assertEqual(events, ["proposed", "edited", "rejected"])

    def test_failed_execution_is_recorded(self):
        context = self.ctx()
        proposal_id = self.propose(context).data["proposal"]["proposal_id"]
        (self.actions / "outbox").write_text("blocks the outbox folder")
        proposal = approve_action(context, proposal_id)
        self.assertEqual(proposal.status, "failed")
        self.assertEqual(read_audit(self.actions)[-1]["event"], "failed")


class LangChainWrapperTests(ToolTestCase):
    def test_five_tools_without_identity_arguments(self):
        tools = build_tools(self.ctx())
        self.assertEqual(
            [t.name for t in tools],
            ["search_company_knowledge", "search_work_items", "get_support_case",
             "compare_sources", "propose_customer_email"],
        )
        for t in tools:
            args = set(t.args)
            self.assertFalse(args & {"employee", "employee_id", "role"}, t.name)
        result = tools[2].invoke({"case_id": "CASE-481"})
        self.assertEqual(result["data"]["status"], "open")


if __name__ == "__main__":
    unittest.main()
