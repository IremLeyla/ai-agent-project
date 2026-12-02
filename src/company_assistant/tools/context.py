"""Everything a tool needs, fixed by the application, never by the model."""

from dataclasses import dataclass, field
from pathlib import Path

from company_assistant.connectors import GitHubSourceStatus, load_company_sources
from company_assistant.database import DATABASE_PATH
from company_assistant.models import CompanyDocument, EmployeeContext, RetrievalMode
from company_assistant.rag.index import SemanticIndex
from company_assistant.rag.service import get_default_index

ACTIONS_PATH = Path("data/generated/actions")


@dataclass
class ToolContext:
    """Identity, sources, and storage for one conversation.

    The employee is set by the interface. Tools never accept an employee or
    role argument, so neither the model nor injected text can change identity.
    """

    employee: EmployeeContext
    documents: list[CompanyDocument]
    github_status: GitHubSourceStatus
    index: SemanticIndex
    database_path: Path = DATABASE_PATH
    actions_path: Path = ACTIONS_PATH
    # Hybrid is the evaluated default; other modes exist for the Phase 8 comparison.
    retrieval_mode: RetrievalMode = "hybrid"
    # Source IDs returned by tools in this conversation, for citation checks.
    seen_source_ids: set[str] = field(default_factory=set)


def create_tool_context(employee: EmployeeContext) -> ToolContext:
    """Load current sources (live GitHub when available) and the shared index."""

    documents, github_status = load_company_sources()
    return ToolContext(
        employee=employee,
        documents=documents,
        github_status=github_status,
        index=get_default_index(documents),
    )
