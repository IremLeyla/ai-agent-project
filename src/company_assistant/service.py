"""Interface-independent assistant service shared by Streamlit and FastAPI."""

import json
import os
import threading
from collections import OrderedDict
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from textwrap import shorten
from typing import Literal

from company_assistant import history as saved
from company_assistant.agent import Turn, run_agent
from company_assistant.connectors import load_all_documents
from company_assistant.models import ActionProposal, Answer, Citation, EmployeeContext
from company_assistant.retrieval import lexical_search
from company_assistant.tools.context import ACTIONS_PATH  # noqa: F401 - used by the interface
from company_assistant.tools import (
    ToolContext,
    approve_action,
    create_tool_context,
    edit_action,
    list_proposals,
    reject_action,
)


def _excerpt(content: str, width: int = 240) -> str:
    """Create a compact readable preview without cutting a word in half."""

    normalized = " ".join(content.split())
    return shorten(normalized, width=width, placeholder="...")


MAX_CONVERSATIONS = 50
CONVERSATIONS_PATH = saved.CONVERSATIONS_PATH


@dataclass
class Conversation:
    """One employee's conversation: tool context (what was retrieved) and turns."""

    context: ToolContext
    history: list[Turn] = field(default_factory=list)


_conversations: OrderedDict[str, Conversation] = OrderedDict()
_conversations_lock = threading.Lock()


def get_conversation(employee: EmployeeContext, conversation_id: str) -> Conversation:
    """Return the conversation, scoped to the employee so contexts are never shared."""

    key = f"{employee.employee_id}:{conversation_id}"
    with _conversations_lock:  # parallel page runs must not create it twice
        if key not in _conversations:
            conversation = Conversation(context=create_tool_context(employee))
            _restore(conversation, employee, conversation_id)
            _conversations[key] = conversation
            while len(_conversations) > MAX_CONVERSATIONS:
                _conversations.popitem(last=False)
        _conversations.move_to_end(key)
        return _conversations[key]


def _restore(conversation: Conversation, employee: EmployeeContext, conversation_id: str) -> None:
    """Reopen a saved conversation so follow-up questions keep their context."""

    if not saved.CONVERSATION_ID.fullmatch(conversation_id):
        return  # e.g. "default" for the API: never saved
    stored = saved.load_conversation(employee, conversation_id, CONVERSATIONS_PATH)
    if stored is None:
        return
    for message in stored.messages:
        conversation.history += [
            Turn(role="user", content=message.question),
            Turn(role="assistant", content=message.answer.text),
        ]
        # Earlier citations count as retrieved; permissions are still rechecked
        # by verify_citations before any of them can be cited again.
        conversation.context.seen_source_ids.update(c.source_id for c in message.answer.citations)


def answer_with_agent(
    question: str,
    employee: EmployeeContext,
    conversation_id: str = "default",
) -> Answer:
    """Answer with the bounded tool-using agent, remembering recent turns."""

    conversation = get_conversation(employee, conversation_id)
    answer = run_agent(
        question, employee, history=conversation.history, context=conversation.context
    )
    conversation.history += [
        Turn(role="user", content=question),
        Turn(role="assistant", content=answer.text),
    ]
    if saved.CONVERSATION_ID.fullmatch(conversation_id):
        saved.save_message(employee, conversation_id, question, answer, CONVERSATIONS_PATH)
    return answer


def list_saved_conversations(employee: EmployeeContext) -> list[saved.SavedConversation]:
    return saved.list_conversations(employee, CONVERSATIONS_PATH)


def load_saved_conversation(
    employee: EmployeeContext, conversation_id: str
) -> saved.SavedConversation | None:
    return saved.load_conversation(employee, conversation_id, CONVERSATIONS_PATH)


def rename_saved_conversation(employee: EmployeeContext, conversation_id: str, title: str) -> None:
    saved.rename_conversation(employee, conversation_id, title, CONVERSATIONS_PATH)


def delete_saved_conversation(employee: EmployeeContext, conversation_id: str) -> None:
    saved.delete_conversation(employee, conversation_id, CONVERSATIONS_PATH)
    _conversations.pop(f"{employee.employee_id}:{conversation_id}", None)


def delete_all_saved_conversations(employee: EmployeeContext) -> int:
    for conversation in list_saved_conversations(employee):
        _conversations.pop(f"{employee.employee_id}:{conversation.conversation_id}", None)
    return saved.delete_all_conversations(employee, CONVERSATIONS_PATH)


# ------------------------------------------------------- approval steps
# These are called by the interface after a human clicks a button. The agent
# never reaches them. The employee comes from the interface, and the action
# module rechecks identity, ownership, and the draft before every step.
def pending_and_recent_actions(employee: EmployeeContext) -> list[ActionProposal]:
    context = get_conversation(employee, "default").context
    return list_proposals(context.actions_path, employee.employee_id)


def approve(employee: EmployeeContext, proposal_id: str) -> ActionProposal:
    return approve_action(get_conversation(employee, "default").context, proposal_id)


def edit(
    employee: EmployeeContext, proposal_id: str, subject: str | None, body: str | None
) -> ActionProposal:
    return edit_action(get_conversation(employee, "default").context, proposal_id, subject, body)


def reject(employee: EmployeeContext, proposal_id: str) -> ActionProposal:
    return reject_action(get_conversation(employee, "default").context, proposal_id)


# ----------------------------------------------------------------- feedback
FEEDBACK_PATH = Path("data/feedback/feedback.jsonl")
FeedbackRating = Literal["up", "down"]
FEEDBACK_REASONS = [
    "helpful",
    "wrong or unsupported answer",
    "missing or wrong source",
    "outdated information",
    "should have said I don't know",
    "too slow",
    "other",
]
MAX_COMMENT = 500


def record_feedback(
    employee: EmployeeContext,
    question: str,
    answer: Answer,
    rating: FeedbackRating,
    reason: str,
    comment: str = "",
    path: Path = FEEDBACK_PATH,
) -> dict:
    """Store minimal feedback: no answer text, no source content, no secrets.

    Only what is needed to find the failing case again: the question, the
    answer status, the cited IDs, the rating, a reason category, and a short
    optional comment.
    """

    if reason not in FEEDBACK_REASONS:
        raise ValueError(f"Unknown feedback reason: {reason}")
    record = {
        "at": datetime.now(UTC).isoformat(),
        "employee_id": employee.employee_id,
        "role": employee.role,
        "question": question[:500],
        "status": answer.status,
        "cited_source_ids": [c.source_id for c in answer.citations],
        "warning_count": len(answer.warnings),
        "latency_ms": answer.latency_ms,
        "rating": rating,
        "reason": reason,
        "comment": comment.strip()[:MAX_COMMENT],
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as log:
        log.write(json.dumps(record) + "\n")
    return record


def read_feedback(path: Path = FEEDBACK_PATH) -> list[dict]:
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line]


# ------------------------------------------------------------ system status
def system_status(employee: EmployeeContext) -> dict:
    """What the interface shows about freshness: GitHub mode, index, model."""

    context = get_conversation(employee, "default").context
    index = context.index.status()
    provider = os.getenv("LLM_PROVIDER", "groq").strip().lower()
    return {
        "github": context.github_status,
        "index": index,
        "model": f"{provider} / {os.getenv(f'{provider.upper()}_MODEL', 'openai/gpt-oss-20b' if provider == 'groq' else 'default')}",
        "retrieval_mode": "hybrid (lexical + semantic, archived last)",
    }


def answer_with_baseline(
    question: str,
    employee: EmployeeContext,
    data_root: Path = Path("data/raw"),
) -> Answer:
    """Return extractive evidence from the deterministic starter retriever.

    Participants replace or extend this baseline with semantic retrieval and a
    tool-using agent. Keeping it runnable provides a comparison point.
    """

    documents = load_all_documents(data_root)
    results = lexical_search(question, documents, employee)
    if not results:
        return Answer(
            status="insufficient_evidence",
            text="I could not find permitted evidence for this question.",
            trace=["Loaded local exports", "Applied role filter", "Ran lexical search"],
        )

    evidence_lines = [
        f"- {result.document.title}: {_excerpt(result.document.content)}"
        for result in results
    ]
    citations = [
        Citation(
            source_id=result.document.source_id,
            title=result.document.title,
            source_type=result.document.source_type,
            source_path=result.document.source_path,
            occurred_at=result.document.occurred_at,
        )
        for result in results
    ]
    return Answer(
        status="evidence_found",
        text="Baseline evidence found:\n" + "\n".join(evidence_lines),
        citations=citations,
        trace=[
            "Loaded local exports",
            f"Applied role filter for {employee.role}",
            f"Returned {len(results)} lexical results",
            "No language model or agent was used",
        ],
    )
