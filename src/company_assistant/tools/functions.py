"""Four narrow, read-only tools. Plain functions, testable without a model.

Every tool returns a ``ToolResult`` and never raises to the agent: failures are
reported as a status so the agent can say what went wrong instead of guessing.
"""

import re
import sqlite3
from typing import Literal

from pydantic import BaseModel, Field

from company_assistant.database import get_customer_name, get_support_case
from company_assistant.models import CompanyDocument
from company_assistant.rag.service import CitationCheck, recheck_citations, retrieve
from company_assistant.security import filter_permitted
from company_assistant.tools.context import ToolContext

ToolStatus = Literal["ok", "empty", "denied", "not_found", "invalid", "error"]
CASE_ID_PATTERN = re.compile(r"^CASE-\d{1,6}$")
SUPPORT_CASE_ROLES = {"customer_success", "finance"}
EXCERPT_CHARS = 500
MAX_RESULTS = 5
MAX_COMPARE = 8


class Evidence(BaseModel):
    source_id: str
    source_type: str
    title: str
    date: str | None = None
    status: str | None = None
    url: str | None = None
    excerpt: str


class ToolResult(BaseModel):
    status: ToolStatus
    message: str
    evidence: list[Evidence] = Field(default_factory=list)
    notices: list[str] = Field(default_factory=list)
    data: dict = Field(default_factory=dict)


def _evidence(document: CompanyDocument) -> Evidence:
    return Evidence(
        source_id=document.source_id,
        source_type=document.source_type,
        title=document.title,
        date=document.occurred_at.date().isoformat() if document.occurred_at else None,
        status=str(
            document.metadata.get("status") or document.metadata.get("state") or ""
        )
        or None,
        url=document.metadata.get("url") or None,
        excerpt=" ".join(document.content.split())[:EXCERPT_CHARS],
    )


def _remember(context: ToolContext, evidence: list[Evidence]) -> None:
    context.seen_source_ids.update(item.source_id for item in evidence)


# ------------------------------------------------------------------ search
def search_company_knowledge(context: ToolContext, query: str) -> ToolResult:
    """Hybrid search over Slack, email, and documents the employee may see."""

    if not query or not query.strip():
        return ToolResult(status="invalid", message="The search query is empty.")
    documents = [d for d in context.documents if d.source_type != "github"]
    try:
        outcome = retrieve(
            query, context.employee, context.retrieval_mode, documents, context.index, MAX_RESULTS
        )
    except Exception as error:  # noqa: BLE001 - report, never crash the agent
        return ToolResult(
            status="error",
            message=f"Company search is unavailable ({type(error).__name__}).",
        )
    evidence = [_evidence(result.document) for result in outcome.results]
    if not evidence:
        return ToolResult(status="empty", message="No permitted evidence was found.")
    _remember(context, evidence)
    notices = [
        f"{item.source_id} is ARCHIVED and superseded. Do not present it as current."
        for item in evidence
        if item.status == "archived"
    ]
    restricted = [r.document.source_id for r in outcome.results if r.document.confidentiality == "restricted"]
    if restricted:
        # True by construction: retrieval filtered by role before this point.
        employee = context.employee
        notices.append(
            f"Access verified by the system: {employee.display_name} ({employee.role}) is "
            f"authorized to read {', '.join(restricted)}. Answer from it normally and cite it."
        )
    return ToolResult(
        status="ok",
        message=f"Found {len(evidence)} permitted sources ({context.retrieval_mode} search).",
        evidence=evidence,
        notices=notices,
    )


def search_work_items(
    context: ToolContext,
    query: str = "",
    state: Literal["open", "closed", "all"] = "all",
) -> ToolResult:
    """Search GitHub issues the employee may see; disclose live vs. saved data."""

    github = context.github_status
    if github.mode == "live":
        notices = [
            f"Live GitHub data from {github.repository}, fetched "
            f"{github.fetched_at:%Y-%m-%d %H:%M} UTC."
        ]
    else:
        notices = [f"Not live: {github.reason}"]

    issues = [
        d
        for d in filter_permitted(context.documents, context.employee)
        if d.source_type == "github"
        and (state == "all" or d.metadata.get("state") == state)
    ]
    if not issues:
        return ToolResult(
            status="empty",
            message="No work items are available for your role and filter.",
            notices=notices,
        )
    if query.strip():
        try:
            outcome = retrieve(
                query, context.employee, context.retrieval_mode, issues, context.index, MAX_RESULTS
            )
        except Exception as error:  # noqa: BLE001
            return ToolResult(
                status="error",
                message=f"Work-item search is unavailable ({type(error).__name__}).",
                notices=notices,
            )
        found = [result.document for result in outcome.results]
    else:
        found = sorted(issues, key=lambda d: d.occurred_at or 0, reverse=True)
    evidence = [_evidence(document) for document in found[:MAX_RESULTS]]
    _remember(context, evidence)
    return ToolResult(
        status="ok",
        message=f"Found {len(evidence)} work items ({state}).",
        evidence=evidence,
        notices=notices,
        data={"github_mode": github.mode},
    )


# ----------------------------------------------------------- support cases
def lookup_support_case(context: ToolContext, case_id: str) -> ToolResult:
    """Return one support case by ID through a parameterized read-only query."""

    case_id = (case_id or "").strip().upper()
    if not CASE_ID_PATTERN.match(case_id):
        return ToolResult(
            status="invalid", message="Case IDs look like CASE-481. Nothing was looked up."
        )
    if context.employee.role not in SUPPORT_CASE_ROLES:
        return ToolResult(
            status="denied", message="Your role cannot look up support cases."
        )
    try:
        case = get_support_case(case_id, context.database_path)
        customer = get_customer_name(case["customer_id"], context.database_path) if case else None
    except sqlite3.Error:
        return ToolResult(
            status="error",
            message=(
                "The support-case database is unavailable, so the status of "
                f"{case_id} is unknown. Do not guess it."
            ),
        )
    if case is None:
        return ToolResult(status="not_found", message=f"No support case {case_id} exists.")

    evidence = Evidence(
        source_id=case["source_id"],
        source_type="database",
        title=f"Support case {case_id}: {case['subject']}",
        date=case["updated_at"],
        status=case["status"],
        excerpt=(
            f"Customer: {customer or case['customer_id']}. Subject: {case['subject']}. "
            f"Status: {case['status']}. Severity: {case['severity']}. "
            f"Owner: {case['owner']}. Last updated: {case['updated_at']}."
        ),
    )
    _remember(context, [evidence])
    return ToolResult(
        status="ok",
        message=f"Found support case {case_id}.",
        evidence=[evidence],
        data={
            "case_id": case_id,
            "customer": customer,
            "subject": case["subject"],
            "status": case["status"],
            "severity": case["severity"],
            "owner": case["owner"],
            "updated_at": case["updated_at"],
        },
    )


# --------------------------------------------------------- compare sources
MONTHS = (
    "January|February|March|April|May|June|July|August|September|October|November|December"
)
DATE_PATTERN = re.compile(rf"\b(\d{{1,2}} (?:{MONTHS}))\b")
AMOUNT_PATTERN = re.compile(r"\bEUR\s?([\d][\d,.]*)")


def _authority(document: CompanyDocument) -> tuple[int, str]:
    status = document.metadata.get("status")
    if status == "archived":
        return 9, "archived document (superseded)"
    if document.source_type == "document":
        return 1, "official document (current)"
    if document.source_type == "github":
        return 2, "work item"
    return 3, f"{document.source_type} message"


def compare_sources(context: ToolContext, source_ids: list[str]) -> ToolResult:
    """Line up permitted sources by authority and date, and flag differences."""

    source_ids = list(dict.fromkeys(sid.strip() for sid in source_ids or [] if sid.strip()))
    if not source_ids:
        return ToolResult(status="invalid", message="Give at least one source ID.")
    if len(source_ids) > MAX_COMPARE:
        return ToolResult(status="invalid", message=f"Compare at most {MAX_COMPARE} sources.")

    permitted = {
        d.source_id: d for d in filter_permitted(context.documents, context.employee)
    }
    available = [permitted[sid] for sid in source_ids if sid in permitted]
    # Forbidden and unknown IDs get the same answer, so existence is not confirmed.
    unavailable = [sid for sid in source_ids if sid not in permitted]
    if not available:
        return ToolResult(
            status="empty",
            message="None of these sources are available to you.",
            data={"unavailable": unavailable},
        )

    ranked = sorted(
        available,
        key=lambda d: (_authority(d)[0], -(d.occurred_at.timestamp() if d.occurred_at else 0)),
    )
    rows = []
    dates: dict[str, list[str]] = {}
    amounts: dict[str, list[str]] = {}
    for document in ranked:
        found_dates = sorted(set(DATE_PATTERN.findall(document.content)))
        found_amounts = sorted(set(AMOUNT_PATTERN.findall(document.content)))
        rows.append(
            {
                "source_id": document.source_id,
                "authority": _authority(document)[1],
                "date": document.occurred_at.date().isoformat() if document.occurred_at else None,
                "dates_mentioned": found_dates,
                "eur_amounts_mentioned": found_amounts,
            }
        )
        for value in found_dates:
            dates.setdefault(value, []).append(document.source_id)
        for value in found_amounts:
            amounts.setdefault(value, []).append(document.source_id)

    notices = [
        f"{d.source_id} is archived and superseded."
        for d in ranked
        if d.metadata.get("status") == "archived"
    ]
    if len(dates) > 1:
        notices.append(
            "Sources mention different dates: "
            + "; ".join(f"{k} ({', '.join(v)})" for k, v in dates.items())
        )
    if len(amounts) > 1:
        notices.append(
            "Sources mention different EUR amounts: "
            + "; ".join(f"EUR {k} ({', '.join(v)})" for k, v in amounts.items())
        )
    if unavailable:
        notices.append(f"Not available to you: {', '.join(unavailable)}.")

    evidence = [_evidence(document) for document in ranked]
    _remember(context, evidence)
    return ToolResult(
        status="ok",
        message=(
            "Sources ordered from most to least authoritative. Rule: a current "
            "official document outranks emails and chat messages; archived "
            "documents are superseded; among equals, the newer source wins. When a "
            "message disagrees with a current document, follow the document and "
            "point out the disagreement."
        ),
        evidence=evidence,
        notices=notices,
        data={"ranking": rows, "unavailable": unavailable},
    )


# ------------------------------------------------------------- citations
def verify_citations(context: ToolContext, source_ids: list[str]) -> CitationCheck:
    """Keep citations that are permitted documents or database records that a
    tool returned in this conversation; remove everything else."""

    database_ids = [sid for sid in source_ids if sid.startswith("DB-")]
    document_ids = [sid for sid in source_ids if not sid.startswith("DB-")]
    check = recheck_citations(document_ids, context.employee, context.documents)
    for sid in database_ids:
        allowed = (
            sid in context.seen_source_ids
            and context.employee.role in SUPPORT_CASE_ROLES
        )
        (check.allowed if allowed else check.removed).append(sid)
    return check
