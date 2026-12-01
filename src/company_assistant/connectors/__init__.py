"""Connectors that normalize local company exports and one live GitHub source."""

from company_assistant.connectors.documents import load_documents
from company_assistant.connectors.email import load_emails
from company_assistant.connectors.github import load_github_issues
from company_assistant.connectors.github_live import (
    GitHubSourceStatus,
    fetch_live_issues,
    load_github_source,
)
from company_assistant.connectors.registry import load_all_documents, load_company_sources
from company_assistant.connectors.slack import load_slack_messages

__all__ = [
    "GitHubSourceStatus",
    "fetch_live_issues",
    "load_all_documents",
    "load_company_sources",
    "load_documents",
    "load_emails",
    "load_github_issues",
    "load_github_source",
    "load_slack_messages",
]
