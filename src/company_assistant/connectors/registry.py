"""Load every supplied unstructured source through its connector."""

from collections import Counter
from pathlib import Path

from company_assistant.connectors.documents import load_documents
from company_assistant.connectors.email import load_emails
from dotenv import load_dotenv

from company_assistant.connectors.github import load_github_issues
from company_assistant.connectors.github_live import GitHubSourceStatus, load_github_source
from company_assistant.connectors.slack import load_slack_messages
from company_assistant.models import CompanyDocument


def ensure_unique_source_ids(documents: list[CompanyDocument]) -> None:
    """Fail visibly when two records share a source ID.

    Duplicate IDs would make citations ambiguous and could let an index update
    overwrite the wrong record, so they are rejected instead of silently loaded.
    """

    duplicates = sorted(
        source_id
        for source_id, count in Counter(doc.source_id for doc in documents).items()
        if count > 1
    )
    if duplicates:
        raise ValueError(f"Duplicate source IDs: {duplicates}")


def _local_non_github(data_root: Path) -> list[CompanyDocument]:
    return [
        *load_slack_messages(data_root / "slack"),
        *load_emails(data_root / "email"),
        *load_documents(data_root / "documents"),
    ]


def load_all_documents(data_root: Path = Path("data/raw")) -> list[CompanyDocument]:
    """Return normalized documents from all local source families.

    Fully local and deterministic: used by tests and the retrieval comparison.
    """

    documents = [*_local_non_github(data_root), *load_github_issues(data_root / "github")]
    ensure_unique_source_ids(documents)
    return documents


def load_company_sources(
    data_root: Path = Path("data/raw"),
) -> tuple[list[CompanyDocument], GitHubSourceStatus]:
    """Return all sources for the running product, with live GitHub when configured.

    GitHub issues come from ``GITHUB_REPOSITORY`` when it is set and reachable,
    otherwise from the local export; the status says which one is in use.
    """

    load_dotenv(Path(__file__).resolve().parents[3] / ".env")
    github, status = load_github_source(data_root / "github")
    documents = [*_local_non_github(data_root), *github]
    ensure_unique_source_ids(documents)
    return documents, status
