"""Read-only connector for one live GitHub Issues repository, with local fallback.

Only issue metadata is requested. The token (optional for public repositories)
is read from the environment and never placed in documents, errors, or traces.
"""

import os
import re
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal

import httpx
from pydantic import BaseModel

from company_assistant.connectors.github import load_github_issues
from company_assistant.models import CompanyDocument, EmployeeRole

API_ROOT = "https://api.github.com"
REPOSITORY_PATTERN = re.compile(r"^[A-Za-z0-9-]+/[A-Za-z0-9._-]+$")
TIMEOUT_SECONDS = 10.0
PER_PAGE = 100
MAX_PAGES = 10  # hard stop: at most 1,000 issues per sync

# Access policy (see ACCESS_MATRIX.md): GitHub does not know Northstar roles,
# so roles are derived from labels. API access is not employee access.
DEFAULT_ROLES: frozenset[EmployeeRole] = frozenset({"engineering", "finance"})
CUSTOMER_FACING_LABEL = "customer-facing"


class GitHubSourceStatus(BaseModel):
    """Which GitHub data the assistant is using, shown to users and in traces."""

    mode: Literal["live", "local_fallback", "local"]
    repository: str | None = None
    issue_count: int
    fetched_at: datetime | None = None
    reason: str | None = None


class GitHubFetchError(Exception):
    """A controlled, credential-free description of why live access failed."""


def issue_roles(labels: list[str]) -> frozenset[EmployeeRole]:
    """Engineering and Finance see every issue; Customer Success sees only
    issues labeled ``customer-facing``; People Operations sees none."""

    if CUSTOMER_FACING_LABEL in labels:
        return DEFAULT_ROLES | {"customer_success"}
    return DEFAULT_ROLES


def normalize_live_issue(raw: dict, repository: str) -> CompanyDocument:
    """Convert one GitHub API issue into the shared record contract."""

    labels = [label["name"] for label in raw.get("labels", [])]
    assignees = [person["login"] for person in raw.get("assignees", [])]
    details = (
        f"State: {raw['state']}\nLabels: {', '.join(labels)}\n"
        f"Assignees: {', '.join(assignees) or 'Unassigned'}\n\n{raw.get('body') or ''}"
    )
    return CompanyDocument(
        source_id=f"GH-{raw['number']}",  # stable: does not change with the title
        source_type="github",
        title=f"Issue #{raw['number']}: {raw['title']}",
        content=details.strip(),
        source_path=raw["html_url"],
        allowed_roles=issue_roles(labels),
        author=(raw.get("user") or {}).get("login"),
        occurred_at=datetime.fromisoformat(raw["updated_at"].replace("Z", "+00:00")),
        metadata={
            "number": raw["number"],
            "state": raw["state"],
            "url": raw["html_url"],
            "labels": ", ".join(labels),
            "repository": repository,
            "origin": "live",
        },
    )


def _error_for(response: httpx.Response, repository: str) -> GitHubFetchError:
    if response.status_code == 404:
        return GitHubFetchError(f"Repository {repository} was not found or is private")
    if response.status_code == 401:
        return GitHubFetchError("GitHub rejected the configured token")
    if response.status_code in (403, 429) and response.headers.get(
        "x-ratelimit-remaining"
    ) == "0":
        return GitHubFetchError("GitHub API rate limit reached")
    return GitHubFetchError(f"GitHub API returned HTTP {response.status_code}")


def fetch_live_issues(
    repository: str,
    token: str | None = None,
    client: httpx.Client | None = None,
) -> list[CompanyDocument]:
    """Fetch every issue (not pull request) from one repository, page by page."""

    if not REPOSITORY_PATTERN.match(repository):
        raise GitHubFetchError("GITHUB_REPOSITORY must look like owner/repository")

    headers = {
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
    }
    if token:
        headers["Authorization"] = f"Bearer {token}"

    owns_client = client is None
    client = client or httpx.Client(timeout=TIMEOUT_SECONDS)
    url: str | None = f"{API_ROOT}/repos/{repository}/issues"
    params: dict | None = {"state": "all", "per_page": PER_PAGE}
    documents: list[CompanyDocument] = []
    try:
        for _ in range(MAX_PAGES):
            if url is None:
                break
            try:
                response = client.get(url, params=params, headers=headers)
            except httpx.HTTPError as error:
                raise GitHubFetchError(
                    f"Could not reach GitHub ({type(error).__name__})"
                ) from None
            if response.status_code != 200:
                raise _error_for(response, repository)
            for raw in response.json():
                if "pull_request" not in raw:  # the issues API also lists PRs
                    documents.append(normalize_live_issue(raw, repository))
            url = response.links.get("next", {}).get("url")
            params = None  # the "next" link already carries the query string
    finally:
        if owns_client:
            client.close()
    return documents


def load_github_source(
    local_folder: Path,
    repository: str | None = None,
    token: str | None = None,
    client: httpx.Client | None = None,
) -> tuple[list[CompanyDocument], GitHubSourceStatus]:
    """Use the live repository when configured and reachable, else the local export."""

    repository = repository if repository is not None else os.getenv("GITHUB_REPOSITORY")
    token = token if token is not None else os.getenv("GITHUB_TOKEN") or None

    if not repository:
        local = load_github_issues(local_folder)
        return local, GitHubSourceStatus(
            mode="local",
            issue_count=len(local),
            reason="No live repository configured; using the local export",
        )
    try:
        live = fetch_live_issues(repository, token=token, client=client)
    except GitHubFetchError as error:
        local = load_github_issues(local_folder)
        return local, GitHubSourceStatus(
            mode="local_fallback",
            repository=repository,
            issue_count=len(local),
            reason=f"{error}. Showing saved local data, not live data.",
        )
    return live, GitHubSourceStatus(
        mode="live",
        repository=repository,
        issue_count=len(live),
        fetched_at=datetime.now(UTC),
    )
