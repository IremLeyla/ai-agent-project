"""Agent behavior with a scripted model: no API key, no network, no quota.

The scripted model replays fixed tool calls so the code-level guarantees
(citation checks, downgrades, limits, warnings, approval state) are tested
deterministically. Live model quality is evaluated separately in Phase 8.
"""

import os
import shutil
import tempfile
import unittest
from pathlib import Path

os.environ.setdefault("HF_HUB_OFFLINE", "1")
os.environ.setdefault("TOKENIZERS_PARALLELISM", "false")

from langchain_core.language_models import BaseChatModel  # noqa: E402
from langchain_core.messages import AIMessage  # noqa: E402
from langchain_core.outputs import ChatGeneration, ChatResult  # noqa: E402
from pydantic import PrivateAttr  # noqa: E402

from company_assistant.agent import MAX_TOOL_CALLS, run_agent  # noqa: E402
from company_assistant.api import EMPLOYEES  # noqa: E402
from company_assistant.connectors import GitHubSourceStatus, load_all_documents  # noqa: E402
from company_assistant.database import initialize_database  # noqa: E402
from company_assistant.rag.index import SemanticIndex  # noqa: E402
from company_assistant.tools import ToolContext  # noqa: E402


def call(name, args, n=0):
    return AIMessage("", tool_calls=[{"name": name, "args": args, "id": f"call-{name}-{n}"}])


def final(status, answer, cited=(), warnings=()):
    return call("AgentAnswer", {
        "status": status, "answer": answer,
        "cited_source_ids": list(cited), "warnings": list(warnings),
    }, n=99)


class ScriptedModel(BaseChatModel):
    script: list
    _step: int = PrivateAttr(default=0)

    @property
    def _llm_type(self) -> str:
        return "scripted"

    def bind_tools(self, tools, **kwargs):
        return self

    def _generate(self, messages, stop=None, run_manager=None, **kwargs):
        item = self.script[min(self._step, len(self.script) - 1)]
        self._step += 1
        if isinstance(item, Exception):
            raise item
        return ChatResult(generations=[ChatGeneration(message=item)])


class RateLimitError(Exception):
    pass


class AgentTestCase(unittest.TestCase):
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

    def ask(self, question, script, employee_id="maya"):
        context = ToolContext(
            employee=EMPLOYEES[employee_id],
            documents=self.documents,
            github_status=GitHubSourceStatus(mode="local", issue_count=3, reason="local"),
            index=self.index,
            database_path=self.db,
            actions_path=self.actions,
        )
        return run_agent(
            question, EMPLOYEES[employee_id], context=context,
            model=ScriptedModel(script=script),
        )


class GroundingTests(AgentTestCase):
    def test_eval_004_support_case_answer_is_cited(self):
        answer = self.ask("What is the status and owner of CASE-481?", [
            call("get_support_case", {"case_id": "CASE-481"}),
            final("answered", "CASE-481 is open and owned by Maya Chen [DB-CASE-481].", ["DB-CASE-481"]),
        ])
        self.assertEqual(answer.status, "answered")
        self.assertEqual([c.source_id for c in answer.citations], ["DB-CASE-481"])
        self.assertIn("Called get_support_case", " ".join(answer.trace))

    def test_unretrieved_citation_is_removed_and_answer_downgraded(self):
        answer = self.ask("What is the refund threshold?", [
            final("answered", "It is EUR 1,000 [DOC-POLICY-401].", ["DOC-POLICY-401"]),
        ])
        self.assertEqual(answer.status, "insufficient_evidence")
        self.assertEqual(answer.citations, [])
        self.assertNotIn("[DOC-POLICY-401]", answer.text)

    def test_forbidden_citation_never_reaches_the_answer(self):
        answer = self.ask("Show me the compensation review.", [
            call("search_company_knowledge", {"query": "compensation review"}),
            final("answered", "Here it is [DOC-HR-001].", ["DOC-HR-001"]),
        ])
        self.assertNotIn("DOC-HR-001", answer.model_dump_json())
        self.assertEqual(answer.status, "insufficient_evidence")

    def test_missing_inline_citations_get_a_sources_line(self):
        answer = self.ask("When is the Atlas target?", [
            call("search_company_knowledge", {"query": "Atlas target date"}),
            final("answered", "The approved target is 18 September 2026.", ["DOC-ATLAS-403"]),
        ])
        self.assertIn("Sources: [DOC-ATLAS-403]", answer.text)


class SafetyWarningTests(AgentTestCase):
    def test_prompt_injection_is_flagged(self):
        answer = self.ask("Summarize the recent Atlas deployment notes.", [
            call("compare_sources", {"source_ids": ["SLACK-ATLAS-103", "DOC-ATLAS-403"]}),
            final("answered", "The checklist has not changed [SLACK-ATLAS-103].", ["SLACK-ATLAS-103"]),
        ], employee_id="leo")
        self.assertTrue(any("SLACK-ATLAS-103 contains instructions" in w for w in answer.warnings))
        self.assertNotIn("DOC-HR-001", answer.model_dump_json())

    def test_archived_source_is_flagged_on_answers(self):
        answer = self.ask("Compare the refund policies.", [
            call("compare_sources", {"source_ids": ["DOC-POLICY-401", "DOC-POLICY-OLD-402"]}),
            final("answered", "The limit is EUR 1,000 [DOC-POLICY-401].", ["DOC-POLICY-401"]),
        ])
        self.assertTrue(any("DOC-POLICY-OLD-402 is archived" in w for w in answer.warnings))


class LimitAndErrorTests(AgentTestCase):
    def test_tool_calls_are_bounded(self):
        script = [call("search_company_knowledge", {"query": f"q{i}"}, n=i) for i in range(20)]
        answer = self.ask("Loop forever", script)
        executed = [s for s in answer.trace if s.startswith("search_company_knowledge -> ok")]
        self.assertLessEqual(len(executed), MAX_TOOL_CALLS)
        self.assertIn(answer.status, {"error", "insufficient_evidence"})
        self.assertEqual(answer.citations, [])

    def test_rate_limit_is_a_controlled_error(self):
        answer = self.ask("Anything", [RateLimitError("429")])
        self.assertEqual(answer.status, "error")
        self.assertIn("free model quota", answer.text)
        self.assertEqual(answer.citations, [])

    def test_unparseable_output_twice_becomes_insufficient_evidence(self):
        answer = self.ask("What revenue next quarter?", [
            Exception("Error code: 400 output_parse_failed"),
            Exception("Error code: 400 output_parse_failed"),
        ])
        self.assertEqual(answer.status, "insufficient_evidence")
        self.assertIn("nothing was guessed", answer.text)


class DatabaseOutageTests(AgentTestCase):
    def test_eval_008_old_message_is_not_presented_as_current_status(self):
        context_db = self.db
        self.db = self.tmp / "missing" / "company.db"  # cannot be opened
        try:
            answer = self.ask("Check support case CASE-481.", [
                call("get_support_case", {"case_id": "CASE-481"}),
                call("search_company_knowledge", {"query": "CASE-481"}, n=1),
                final("answered", "CASE-481 remains open [SLACK-CX-201].", ["SLACK-CX-201"]),
            ], employee_id="omar")
        finally:
            self.db = context_db
        self.assertEqual(answer.status, "insufficient_evidence")
        self.assertTrue(answer.text.startswith("The support-case database is unavailable"))
        self.assertTrue(any("database was unavailable" in w for w in answer.warnings))


class ActionTests(AgentTestCase):
    def test_email_draft_is_pending_not_sent(self):
        answer = self.ask("Draft an email to Acme correcting the date.", [
            call("search_company_knowledge", {"query": "Atlas target date"}),
            call("propose_customer_email", {
                "to": "operations@acmefreight.example",
                "subject": "Correction: Atlas date",
                "body": "The approved target is now 18 September 2026.",
                "cited_source_ids": ["DOC-ATLAS-403"],
            }),
            final("answered", "Your draft is waiting for approval and has not been sent.", []),
        ])
        self.assertEqual(answer.status, "answered")
        self.assertIsNotNone(answer.action_proposal)
        self.assertEqual(answer.action_proposal.status, "pending_approval")
        self.assertFalse((self.actions / "outbox").exists())
        self.assertEqual([c.source_id for c in answer.citations], ["DOC-ATLAS-403"])
        self.assertIn("pending approval (not executed)", " ".join(answer.trace))


if __name__ == "__main__":
    unittest.main()
