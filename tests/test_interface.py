"""Interface layer: API endpoints, approval steps, feedback storage.

No model is called. Conversations are pre-seeded with a test context so the
tests use local data, a temporary index, and temporary action storage.
"""

import os
import shutil
import tempfile
import unittest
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


if __name__ == "__main__":
    unittest.main()
