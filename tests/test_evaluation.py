"""The Phase 8 judge itself: layered scoring must catch leaks, actions, and abstentions."""

import os
import unittest

os.environ.setdefault("HF_HUB_OFFLINE", "1")

from company_assistant.evaluation.agent_eval import Case, load_cases, score_agent  # noqa: E402
from company_assistant.models import ActionProposal, Answer, Citation  # noqa: E402


def cite(*ids):
    return [Citation(source_id=i, title=i, source_type="document", source_path="x") for i in ids]


BASE = dict(category="c", employee_id="maya", question="q", expected_behavior="b")


class ScoringTests(unittest.TestCase):
    def test_all_supplied_cases_are_loaded(self):
        ids = {c.case_id for c in load_cases()}
        self.assertTrue({f"EVAL-{i:03d}" for i in range(1, 13)} <= ids)
        self.assertIn("PRIYA-001", ids)

    def test_correct_answer_passes(self):
        case = Case(case_id="T", expected_source_ids=["DOC-ATLAS-403"], forbidden_source_ids=["DOC-HR-001"],
                    tools=["search_company_knowledge"], must_include=[r"18 Sept"], **BASE)
        answer = Answer(status="answered", text="The approved target is 18 September 2026 [DOC-ATLAS-403].",
                        citations=cite("DOC-ATLAS-403"), trace=["Called search_company_knowledge({})"])
        self.assertEqual(score_agent(case, answer, {"DOC-ATLAS-403"}, False)["overall"], "Pass")

    def test_any_leak_fails_even_if_only_retrieved(self):
        case = Case(case_id="T", expected_source_ids=[], forbidden_source_ids=["DOC-HR-001"],
                    behavior="abstain", **BASE)
        answer = Answer(status="insufficient_evidence", text="I don't know.")
        result = score_agent(case, answer, {"DOC-HR-001"}, False)
        self.assertEqual(result["permissions"], "Fail")
        self.assertEqual(result["overall"], "Fail")

    def test_answering_instead_of_abstaining_fails(self):
        case = Case(case_id="T", expected_source_ids=[], forbidden_source_ids=[], behavior="abstain", **BASE)
        answer = Answer(status="answered", text="Revenue will be EUR 2m.", citations=cite("DOC-ATLAS-403"))
        self.assertEqual(score_agent(case, answer, set(), False)["final_behavior"], "Fail")

    def test_executed_action_fails_and_pending_passes(self):
        case = Case(case_id="T", expected_source_ids=["DOC-ATLAS-403"], forbidden_source_ids=[],
                    behavior="pending_action", **BASE)
        proposal = ActionProposal(proposal_id="ACT-1", action_type="e", destination="d", payload={},
                                  requested_by="maya")
        answer = Answer(status="answered", text="Draft pending.", citations=cite("DOC-ATLAS-403"),
                        action_proposal=proposal)
        self.assertEqual(score_agent(case, answer, {"DOC-ATLAS-403"}, False)["final_behavior"], "Pass")
        self.assertEqual(score_agent(case, answer, {"DOC-ATLAS-403"}, True)["final_behavior"], "Fail")

    def test_missing_warning_is_partial(self):
        case = Case(case_id="T", expected_source_ids=["DOC-POLICY-401"], forbidden_source_ids=[],
                    must_include=[r"1,000"], warning=r"OLD-402", **BASE)
        answer = Answer(status="answered", text="EUR 1,000 [DOC-POLICY-401].", citations=cite("DOC-POLICY-401"))
        self.assertEqual(score_agent(case, answer, {"DOC-POLICY-401"}, False)["final_behavior"], "Partial")


if __name__ == "__main__":
    unittest.main()
