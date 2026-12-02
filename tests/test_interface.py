"""Interface layer: API endpoints, approval steps, feedback storage.

No model is called. Conversations are pre-seeded with a test context so the
tests use local data, a temporary index, and temporary action storage.
"""

import os
import shutil
import tempfile
import unittest
import unittest.mock
from pathlib import Path

os.environ.setdefault("HF_HUB_OFFLINE", "1")
os.environ.setdefault("TOKENIZERS_PARALLELISM", "false")

from fastapi.testclient import TestClient  # noqa: E402

from company_assistant import service  # noqa: E402
from company_assistant.api import EMPLOYEES, app  # noqa: E402
from company_assistant.connectors import GitHubSourceStatus, load_all_documents  # noqa: E402
from company_assistant.database import initialize_database  # noqa: E402
from company_assistant.models import Answer  # noqa: E402
from company_assistant.rag.index import SemanticIndex  # noqa: E402
from company_assistant.tools import ToolContext, propose_customer_email, search_company_knowledge  # noqa: E402


class InterfaceTestCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp())
        cls.documents = load_all_documents()
        cls.index = SemanticIndex(path=cls.tmp / "index", strategy="paragraph")
        cls.index.sync(cls.documents)
        cls.db = cls.tmp / "company.db"
        initialize_database(cls.db)
        cls.client = TestClient(app)

    @classmethod
    def tearDownClass(cls):
        cls.index.client.close()
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def setUp(self):
        self.actions = Path(tempfile.mkdtemp())
        service._conversations.clear()
        for employee_id in EMPLOYEES:
            service._conversations[f"{employee_id}:default"] = service.Conversation(
                context=ToolContext(
                    employee=EMPLOYEES[employee_id],
                    documents=self.documents,
                    github_status=GitHubSourceStatus(mode="local", issue_count=3, reason="local"),
                    index=self.index,
                    database_path=self.db,
                    actions_path=self.actions,
                )
            )

    def tearDown(self):
        service._conversations.clear()
        shutil.rmtree(self.actions, ignore_errors=True)

    def draft_for_maya(self) -> str:
        context = service.get_conversation(EMPLOYEES["maya"], "default").context
        search_company_knowledge(context, "Atlas target date")
        result = propose_customer_email(
            context, "operations@acmefreight.example", "Correction: Atlas date",
            "The approved target is 18 September 2026.", ["DOC-ATLAS-403"],
        )
        return result.data["proposal"]["proposal_id"]


class ApiTests(InterfaceTestCase):
    def test_unknown_employee_is_refused(self):
        response = self.client.post("/ask", json={"question": "hi", "employee_id": "mallory"})
        self.assertEqual(response.status_code, 403)

    def test_baseline_mode_needs_no_model(self):
        response = self.client.post("/ask", json={
            "question": "refund approval threshold", "employee_id": "maya", "mode": "baseline",
        })
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["retrieval_mode"], "lexical")

    def test_status_shows_github_mode_and_index(self):
        body = self.client.get("/status/maya").json()
        self.assertEqual(body["github"]["mode"], "local")
        self.assertGreater(body["index"]["chunk_count"], 0)
        self.assertIn("last_indexed_at", body["index"])

    def test_approve_executes_simulated_send(self):
        pid = self.draft_for_maya()
        listed = self.client.get("/actions/maya").json()
        self.assertEqual(listed[0]["status"], "pending_approval")
        response = self.client.post(f"/actions/{pid}/approve", json={"employee_id": "maya"})
        self.assertEqual(response.json()["status"], "executed")
        self.assertTrue((self.actions / "outbox" / f"{pid}.txt").exists())

    def test_other_employee_cannot_see_or_approve(self):
        pid = self.draft_for_maya()
        self.assertEqual(self.client.get("/actions/omar").json(), [])
        response = self.client.post(f"/actions/{pid}/approve", json={"employee_id": "omar"})
        self.assertEqual(response.status_code, 409)
        self.assertFalse((self.actions / "outbox").exists())

    def test_edit_keeps_pending_and_reject_sends_nothing(self):
        pid = self.draft_for_maya()
        edited = self.client.post(
            f"/actions/{pid}/edit", json={"employee_id": "maya", "body": "Updated: target 18 September 2026."}
        ).json()
        self.assertEqual(edited["status"], "pending_approval")
        rejected = self.client.post(f"/actions/{pid}/reject", json={"employee_id": "maya"}).json()
        self.assertEqual(rejected["status"], "rejected")
        again = self.client.post(f"/actions/{pid}/approve", json={"employee_id": "maya"})
        self.assertEqual(again.status_code, 409)
        self.assertFalse((self.actions / "outbox").exists())


class FeedbackTests(InterfaceTestCase):
    def test_feedback_is_minimal(self):
        path = self.actions / "feedback.jsonl"
        answer = Answer(status="answered", text="Secret answer text [DOC-POLICY-401].")
        record = service.record_feedback(
            EMPLOYEES["maya"], "Refund threshold?", answer, "down",
            "outdated information", "x" * 900, path=path,
        )
        self.assertEqual(len(record["comment"]), service.MAX_COMMENT)
        self.assertNotIn("Secret answer text", path.read_text())
        self.assertEqual(service.read_feedback(path)[0]["reason"], "outdated information")

    def test_unknown_reason_is_rejected(self):
        response = self.client.post("/feedback", json={
            "employee_id": "maya", "question": "q", "rating": "up", "reason": "made up",
            "answer": {"status": "answered", "text": "a"},
        })
        self.assertEqual(response.status_code, 422)


class SavedConversationTests(unittest.TestCase):
    def setUp(self):
        from company_assistant import history

        self.history = history
        self.root = Path(tempfile.mkdtemp())
        self.answer = Answer(status="answered", text="CASE-481 is open [DB-CASE-481].")

    def tearDown(self):
        shutil.rmtree(self.root, ignore_errors=True)

    def test_each_person_sees_only_their_own(self):
        self.history.save_message(EMPLOYEES["maya"], "aaaaaaaa", "Status of CASE-481?", self.answer, self.root)
        self.assertEqual(len(self.history.list_conversations(EMPLOYEES["maya"], self.root)), 1)
        self.assertEqual(self.history.list_conversations(EMPLOYEES["leo"], self.root), [])
        self.assertIsNone(self.history.load_conversation(EMPLOYEES["leo"], "aaaaaaaa", self.root))

    def test_follow_up_appends_and_title_is_first_question(self):
        maya = EMPLOYEES["maya"]
        self.history.save_message(maya, "bbbbbbbb", "First question", self.answer, self.root)
        stored = self.history.save_message(maya, "bbbbbbbb", "Follow-up", self.answer, self.root)
        self.assertEqual(stored.title, "💬 First question")
        self.assertEqual(len(stored.messages), 2)

    def test_delete_one_and_all(self):
        maya = EMPLOYEES["maya"]
        for cid in ("11111111", "22222222", "33333333"):
            self.history.save_message(maya, cid, "q", self.answer, self.root)
        self.assertTrue(self.history.delete_conversation(maya, "11111111", self.root))
        self.assertEqual(self.history.delete_all_conversations(maya, self.root), 2)
        self.assertEqual(self.history.list_conversations(maya, self.root), [])

    def test_only_the_newest_are_kept(self):
        maya = EMPLOYEES["maya"]
        for i in range(self.history.MAX_SAVED + 3):
            self.history.save_message(maya, f"{i:08x}", f"q{i}", self.answer, self.root)
        kept = self.history.list_conversations(maya, self.root)
        self.assertEqual(len(kept), self.history.MAX_SAVED)
        self.assertNotIn("00000000", {c.conversation_id for c in kept})

    def test_headlines_are_recognizable(self):
        from company_assistant.models import ActionProposal

        cases = {
            "What is the refund approval threshold?": "💶 Refund approval threshold",
            "What is the status and owner of CASE-481?": "🎫 CASE-481: Status and owner",
            "Show me the compensation review": "🔒 Compensation review",
        }
        for question, expected in cases.items():
            self.assertEqual(self.history.make_title(question, self.answer), expected)
        draft = Answer(status="answered", text="x", action_proposal=ActionProposal(
            proposal_id="ACT-1", action_type="send_customer_email", destination="d",
            payload={"subject": "Correction: Atlas date"}, requested_by="maya",
        ))
        self.assertEqual(self.history.make_title("Draft it", draft), "✉️ Draft: Correction: Atlas date")

    def test_later_draft_retitles_unless_renamed(self):
        from company_assistant.models import ActionProposal

        maya = EMPLOYEES["maya"]
        draft = Answer(status="answered", text="x", action_proposal=ActionProposal(
            proposal_id="ACT-1", action_type="send_customer_email", destination="d",
            payload={"subject": "Correction"}, requested_by="maya",
        ))
        self.history.save_message(maya, "dddddddd", "When is Atlas?", self.answer, self.root)
        self.assertEqual(
            self.history.save_message(maya, "dddddddd", "Draft it", draft, self.root).title,
            "✉️ Draft: Correction",
        )
        self.history.rename_conversation(maya, "dddddddd", "  Acme   follow-up ", self.root)
        stored = self.history.save_message(maya, "dddddddd", "Draft again", draft, self.root)
        self.assertEqual(stored.title, "Acme follow-up")
        self.assertIsNone(self.history.rename_conversation(EMPLOYEES["leo"], "dddddddd", "x", self.root))

    def test_path_tricks_are_rejected(self):
        with self.assertRaises(ValueError):
            self.history.load_conversation(EMPLOYEES["maya"], "../leo/aaaaaaaa", self.root)


class ResumeConversationTests(InterfaceTestCase):
    def test_reopened_conversation_restores_history_and_sources(self):
        from company_assistant import history

        root = self.actions / "conversations"
        maya = EMPLOYEES["maya"]
        answer = Answer(status="answered", text="Open [DB-CASE-481].", citations=[{
            "source_id": "DB-CASE-481", "title": "CASE-481", "source_type": "database",
            "source_path": "data/database/company.db",
        }])
        history.save_message(maya, "cccccccc", "Status of CASE-481?", answer, root)
        original = service.CONVERSATIONS_PATH
        service.CONVERSATIONS_PATH = root
        try:
            service._conversations.pop("maya:cccccccc", None)
            with unittest.mock.patch.object(
                service, "create_tool_context",
                return_value=ToolContext(
                    employee=maya, documents=self.documents,
                    github_status=GitHubSourceStatus(mode="local", issue_count=3),
                    index=self.index, database_path=self.db, actions_path=self.actions,
                ),
            ):
                conversation = service.get_conversation(maya, "cccccccc")
        finally:
            service.CONVERSATIONS_PATH = original
        self.assertEqual([t.role for t in conversation.history], ["user", "assistant"])
        self.assertIn("DB-CASE-481", conversation.context.seen_source_ids)


if __name__ == "__main__":
    unittest.main()
