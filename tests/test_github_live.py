"""Live GitHub connector tests with simulated API responses (no network)."""

import unittest
from pathlib import Path

import httpx

from company_assistant.api import EMPLOYEES
from company_assistant.connectors.github_live import (
    fetch_live_issues,
    load_github_source,
)
from company_assistant.security import filter_permitted

REPO = "northstar/atlas"
LOCAL = Path("data/raw/github")
SECRET = "test-token-should-never-leak"


def issue(number, title, labels=(), state="open", pull_request=False):
    raw = {
        "number": number,
        "title": title,
        "state": state,
        "body": f"Body of {number}",
        "html_url": f"https://github.com/{REPO}/issues/{number}",
        "updated_at": "2026-11-30T10:00:00Z",
        "user": {"login": "nora-kim"},
        "assignees": [{"login": "leo-martins"}],
        "labels": [{"name": name} for name in labels],
    }
    if pull_request:
        raw["pull_request"] = {"url": "..."}
    return raw


def client_for(handler):
    return httpx.Client(transport=httpx.MockTransport(handler))


class FetchTests(unittest.TestCase):
    def test_pagination_pull_request_filtering_and_normalization(self):
        seen_auth = []

        def handler(request):
            seen_auth.append(request.headers.get("authorization"))
            if request.url.params.get("page") == "2":
                return httpx.Response(200, json=[issue(3, "Third", ["customer-facing"])])
            return httpx.Response(
                200,
                json=[issue(1, "First", ["atlas"]), issue(2, "A PR", pull_request=True)],
                headers={"Link": f'<https://api.github.com/repos/{REPO}/issues?page=2>; rel="next"'},
            )

        docs = fetch_live_issues(REPO, token=SECRET, client=client_for(handler))
        self.assertEqual([d.source_id for d in docs], ["GH-1", "GH-3"])
        self.assertEqual(seen_auth, [f"Bearer {SECRET}"] * 2)
        first = docs[0]
        self.assertEqual(first.metadata["url"], f"https://github.com/{REPO}/issues/1")
        self.assertEqual(first.metadata["state"], "open")
        self.assertEqual(first.metadata["origin"], "live")
        self.assertEqual(first.author, "nora-kim")
        self.assertIn("leo-martins", first.content)
        for doc in docs:
            self.assertNotIn(SECRET, doc.model_dump_json())

    def test_label_based_access_policy(self):
        def handler(request):
            return httpx.Response(200, json=[
                issue(1, "Internal", ["atlas"]),
                issue(2, "Customer-facing", ["customer-facing"]),
            ])

        docs = fetch_live_issues(REPO, client=client_for(handler))
        visible = {
            employee_id: [d.source_id for d in filter_permitted(docs, EMPLOYEES[employee_id])]
            for employee_id in EMPLOYEES
        }
        self.assertEqual(visible["maya"], ["GH-2"])
        self.assertEqual(visible["leo"], ["GH-1", "GH-2"])
        self.assertEqual(visible["omar"], ["GH-1", "GH-2"])
        self.assertEqual(visible["priya"], [])


class FallbackTests(unittest.TestCase):
    def assert_fallback(self, handler, expected_reason, repository=REPO):
        docs, status = load_github_source(
            LOCAL, repository=repository, token=SECRET, client=client_for(handler)
        )
        self.assertEqual(status.mode, "local_fallback")
        self.assertIn(expected_reason, status.reason)
        self.assertIn("not live data", status.reason)
        self.assertNotIn(SECRET, status.reason)
        self.assertEqual({d.source_id for d in docs}, {"GH-131", "GH-142", "GH-149"})

    def test_not_found(self):
        self.assert_fallback(lambda r: httpx.Response(404), "not found")

    def test_bad_token(self):
        self.assert_fallback(lambda r: httpx.Response(401), "rejected the configured token")

    def test_rate_limit(self):
        self.assert_fallback(
            lambda r: httpx.Response(403, headers={"x-ratelimit-remaining": "0"}),
            "rate limit",
        )

    def test_server_error(self):
        self.assert_fallback(lambda r: httpx.Response(502), "HTTP 502")

    def test_network_failure(self):
        def handler(request):
            raise httpx.ConnectError("offline")

        self.assert_fallback(handler, "Could not reach GitHub")

    def test_invalid_repository_name(self):
        self.assert_fallback(lambda r: httpx.Response(200, json=[]), "owner/repository", "not a repo")

    def test_no_repository_configured_uses_local(self):
        docs, status = load_github_source(LOCAL, repository="", client=client_for(lambda r: 1 / 0))
        self.assertEqual(status.mode, "local")
        self.assertEqual(len(docs), 3)

    def test_live_success_reports_live(self):
        docs, status = load_github_source(
            LOCAL, repository=REPO, token="",
            client=client_for(lambda r: httpx.Response(200, json=[issue(7, "Live")])),
        )
        self.assertEqual(status.mode, "live")
        self.assertEqual(status.issue_count, 1)
        self.assertIsNotNone(status.fetched_at)
        self.assertEqual(docs[0].source_id, "GH-7")


if __name__ == "__main__":
    unittest.main()
