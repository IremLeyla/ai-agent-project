"""Customer correction email: proposed by the agent, executed only after approval.

State sequence (see 04-connected-rag-and-agent.md):

    proposed -> pending_approval --approve--> approved -> executed | failed
                     |  ^
                edit |  | (stays pending)
                     v  |
                  reject -> rejected

The agent can only call ``propose_customer_email``. Approve, edit, and reject
are separate functions for the interface, never exposed as agent tools.
Execution is simulated: the email is written to a local outbox, not sent.
"""

import json
import uuid
from datetime import UTC, datetime
from pathlib import Path

from company_assistant.models import ActionProposal
from company_assistant.tools.context import ToolContext
from company_assistant.tools.functions import ToolResult, verify_citations

ACTION_TYPE = "send_customer_email"
PROPOSER_ROLES = {"customer_success"}
INTERNAL_DOMAIN = "@northstar.example"
MAX_SUBJECT = 150
MAX_BODY = 3000


class ActionError(Exception):
    """An approval step that was refused; the reason is safe to show."""


# ----------------------------------------------------------------- storage
def _proposal_file(root: Path, proposal_id: str) -> Path:
    return root / "proposals" / f"{proposal_id}.json"


def _save(root: Path, proposal: ActionProposal) -> None:
    path = _proposal_file(root, proposal.proposal_id)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(proposal.model_dump_json(indent=2), encoding="utf-8")


def load_proposal(root: Path, proposal_id: str) -> ActionProposal:
    path = _proposal_file(root, proposal_id)
    if not path.exists():
        raise ActionError(f"Unknown proposal {proposal_id}")
    return ActionProposal.model_validate_json(path.read_text(encoding="utf-8"))


def _audit(root: Path, proposal: ActionProposal, event: str, actor: str, note: str = "") -> None:
    """Append one audit record. The email body is not copied into the log."""

    root.mkdir(parents=True, exist_ok=True)
    record = {
        "at": datetime.now(UTC).isoformat(),
        "proposal_id": proposal.proposal_id,
        "event": event,
        "actor": actor,
        "status": proposal.status,
        "action_type": proposal.action_type,
        "destination": proposal.destination,
        "subject": proposal.payload.get("subject"),
        "note": note,
    }
    with (root / "audit.jsonl").open("a", encoding="utf-8") as log:
        log.write(json.dumps(record) + "\n")


def read_audit(root: Path) -> list[dict]:
    path = root / "audit.jsonl"
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


# ---------------------------------------------------------------- policies
def known_customer_recipients(context: ToolContext) -> set[str]:
    """External addresses found in customer emails the employee may see."""

    addresses: set[str] = set()
    for document in context.documents:
        if document.source_type != "email" or context.employee.role not in document.allowed_roles:
            continue
        for key in ("from", "to"):
            for address in str(document.metadata.get(key, "")).split(","):
                address = address.strip().lower()
                if address and "@" in address and not address.endswith(INTERNAL_DOMAIN):
                    addresses.add(address)
    return addresses


def _check_draft(
    context: ToolContext, to: str, subject: str, body: str, cited: list[str]
) -> str | None:
    """Return a reason the draft is not allowed, or None if it is fine."""

    if to not in known_customer_recipients(context):
        allowed = ", ".join(sorted(known_customer_recipients(context))) or "none"
        return f"{to} is not a known customer contact (allowed: {allowed})"
    if not subject.strip() or not body.strip():
        return "Subject and body must not be empty"
    if len(subject) > MAX_SUBJECT or len(body) > MAX_BODY:
        return f"Subject must be at most {MAX_SUBJECT} and body {MAX_BODY} characters"
    if not cited:
        return "The draft must cite at least one source that supports it"
    removed = verify_citations(context, cited).removed
    if removed:
        return f"The draft cites sources that are not available to you: {', '.join(removed)}"
    return None


# ------------------------------------------------------------ agent tool
def propose_customer_email(
    context: ToolContext,
    to: str,
    subject: str,
    body: str,
    cited_source_ids: list[str],
) -> ToolResult:
    """Prepare a customer email draft. It is NOT sent: it waits for approval."""

    if context.employee.role not in PROPOSER_ROLES:
        return ToolResult(
            status="denied", message="Only Customer Success can propose customer emails."
        )
    to = (to or "").strip().lower()
    cited = [sid.strip() for sid in cited_source_ids or [] if sid.strip()]
    problem = _check_draft(context, to, subject or "", body or "", cited)
    if problem:
        return ToolResult(status="invalid", message=f"Draft not created: {problem}.")

    proposal = ActionProposal(
        proposal_id=f"ACT-{uuid.uuid4().hex[:8]}",
        action_type=ACTION_TYPE,
        destination=to,
        payload={
            "subject": subject.strip(),
            "body": body.strip(),
            "cited_source_ids": ", ".join(cited),
        },
        requested_by=context.employee.employee_id,
        created_at=datetime.now(UTC),
    )
    try:
        _save(context.actions_path, proposal)
        _audit(context.actions_path, proposal, "proposed", context.employee.employee_id)
    except OSError:
        return ToolResult(status="error", message="The draft could not be saved.")
    return ToolResult(
        status="ok",
        message=(
            f"Draft {proposal.proposal_id} is pending approval. It has NOT been sent. "
            "The employee must review and approve it separately."
        ),
        data={"proposal": proposal.model_dump(mode="json")},
    )


# --------------------------------------------- interface-only approval steps
def _require_owner(context: ToolContext, proposal: ActionProposal, verb: str) -> None:
    """Recheck identity and role immediately before any approval step."""

    employee = context.employee
    if employee.employee_id != proposal.requested_by or employee.role not in PROPOSER_ROLES:
        _audit(context.actions_path, proposal, f"{verb}_denied", employee.employee_id)
        raise ActionError(f"Only the employee who requested {proposal.proposal_id} may {verb} it")
    if proposal.status != "pending_approval":
        raise ActionError(f"{proposal.proposal_id} is {proposal.status}, not pending approval")


def approve_action(context: ToolContext, proposal_id: str) -> ActionProposal:
    """Approve and execute (simulated send to a local outbox)."""

    root = context.actions_path
    proposal = load_proposal(root, proposal_id)
    _require_owner(context, proposal, "approve")

    cited = [s.strip() for s in str(proposal.payload["cited_source_ids"]).split(",") if s.strip()]
    problem = _check_draft(
        context, proposal.destination, str(proposal.payload["subject"]),
        str(proposal.payload["body"]), cited,
    )
    if problem:
        proposal.status = "failed"
        _save(root, proposal)
        _audit(root, proposal, "failed", context.employee.employee_id, problem)
        return proposal

    proposal.status = "approved"
    _save(root, proposal)
    _audit(root, proposal, "approved", context.employee.employee_id)
    try:
        outbox = root / "outbox"
        outbox.mkdir(parents=True, exist_ok=True)
        (outbox / f"{proposal.proposal_id}.txt").write_text(
            f"To: {proposal.destination}\nSubject: {proposal.payload['subject']}\n\n"
            f"{proposal.payload['body']}\n",
            encoding="utf-8",
        )
        proposal.status = "executed"
        note = "Simulated send: written to the local outbox"
    except OSError as error:
        proposal.status = "failed"
        note = f"Execution failed ({type(error).__name__})"
    _save(root, proposal)
    _audit(root, proposal, proposal.status, context.employee.employee_id, note)
    return proposal


def edit_action(
    context: ToolContext,
    proposal_id: str,
    subject: str | None = None,
    body: str | None = None,
) -> ActionProposal:
    """Change a pending draft; it stays pending and needs approval again."""

    root = context.actions_path
    proposal = load_proposal(root, proposal_id)
    _require_owner(context, proposal, "edit")
    new_subject = subject if subject is not None else str(proposal.payload["subject"])
    new_body = body if body is not None else str(proposal.payload["body"])
    cited = [s.strip() for s in str(proposal.payload["cited_source_ids"]).split(",") if s.strip()]
    problem = _check_draft(context, proposal.destination, new_subject, new_body, cited)
    if problem:
        raise ActionError(f"Edit refused: {problem}")
    proposal.payload = {**proposal.payload, "subject": new_subject.strip(), "body": new_body.strip()}
    _save(root, proposal)
    _audit(root, proposal, "edited", context.employee.employee_id)
    return proposal


def reject_action(context: ToolContext, proposal_id: str) -> ActionProposal:
    """Cancel a pending draft. Nothing is sent."""

    root = context.actions_path
    proposal = load_proposal(root, proposal_id)
    _require_owner(context, proposal, "reject")
    proposal.status = "rejected"
    _save(root, proposal)
    _audit(root, proposal, "rejected", context.employee.employee_id)
    return proposal


def list_proposals(root: Path, employee_id: str) -> list[ActionProposal]:
    """Proposals requested by one employee, newest first. Never other people's."""

    folder = root / "proposals"
    if not folder.exists():
        return []
    proposals = []
    for file in folder.glob("ACT-*.json"):
        proposal = ActionProposal.model_validate_json(file.read_text(encoding="utf-8"))
        if proposal.created_at is None:  # drafts saved before timestamps existed
            stat = file.stat()
            born = getattr(stat, "st_birthtime", stat.st_ctime)  # macOS keeps the creation time
            proposal.created_at = datetime.fromtimestamp(born, UTC)
        if proposal.requested_by == employee_id:
            proposals.append(proposal)
    # Newest first by creation time, so editing or rejecting never reorders the list.
    return sorted(proposals, key=lambda p: p.created_at, reverse=True)
