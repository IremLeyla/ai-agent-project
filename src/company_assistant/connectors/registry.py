"""Load every supplied unstructured source through its connector."""

from collections import Counter
from pathlib import Path

from company_assistant.connectors.documents import load_documents
from company_assistant.connectors.email import load_emails
from company_assistant.connectors.github import load_github_issues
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


def load_all_documents(data_root: Path = Path("data/raw")) -> list[CompanyDocument]:
    """Return normalized documents from all local source families."""

    documents = [
        *load_slack_messages(data_root / "slack"),
        *load_emails(data_root / "email"),
        *load_documents(data_root / "documents"),
        *load_github_issues(data_root / "github"),
    ]
    ensure_unique_source_ids(documents)
    return documents
