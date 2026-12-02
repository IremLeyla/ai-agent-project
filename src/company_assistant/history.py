"""Saved conversations, one folder per employee, stored locally and git-ignored.

Product decision (Phase 7): conversations are saved so Maya can return to
them. They can contain customer details, so:
- every function takes the employee from the interface and only ever touches
  that employee's own folder;
- conversation IDs are validated, so no path outside that folder is reachable;
- each employee keeps at most MAX_SAVED conversations (oldest are deleted);
- the employee can delete one conversation or all of them at any time.
"""

import re
from datetime import UTC, datetime
from pathlib import Path

from pydantic import BaseModel, Field

from company_assistant.models import Answer, EmployeeContext

CONVERSATIONS_PATH = Path("data/conversations")
MAX_SAVED = 30
CONVERSATION_ID = re.compile(r"^[a-f0-9]{8}$")


class SavedMessage(BaseModel):
    question: str
    answer: Answer


class SavedConversation(BaseModel):
    conversation_id: str
    employee_id: str
    title: str
    created_at: datetime
    updated_at: datetime
    messages: list[SavedMessage] = Field(default_factory=list)


def _folder(employee: EmployeeContext, root: Path) -> Path:
    return root / employee.employee_id


def _file(employee: EmployeeContext, conversation_id: str, root: Path) -> Path:
    if not CONVERSATION_ID.fullmatch(conversation_id):
        raise ValueError("Invalid conversation ID")
    return _folder(employee, root) / f"{conversation_id}.json"


def save_message(
    employee: EmployeeContext,
    conversation_id: str,
    question: str,
    answer: Answer,
    root: Path = CONVERSATIONS_PATH,
) -> SavedConversation:
    """Append one question and answer, creating the conversation if needed."""

    path = _file(employee, conversation_id, root)
    now = datetime.now(UTC)
    conversation = load_conversation(employee, conversation_id, root) or SavedConversation(
        conversation_id=conversation_id,
        employee_id=employee.employee_id,
        title=" ".join(question.split())[:60],
        created_at=now,
        updated_at=now,
    )
    conversation.messages.append(SavedMessage(question=question, answer=answer))
    conversation.updated_at = now
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(conversation.model_dump_json(indent=2), encoding="utf-8")
    for old in list_conversations(employee, root)[MAX_SAVED:]:
        delete_conversation(employee, old.conversation_id, root)
    return conversation


def load_conversation(
    employee: EmployeeContext, conversation_id: str, root: Path = CONVERSATIONS_PATH
) -> SavedConversation | None:
    path = _file(employee, conversation_id, root)
    if not path.exists():
        return None
    conversation = SavedConversation.model_validate_json(path.read_text(encoding="utf-8"))
    # Defense in depth: a file in the wrong folder is never shown.
    return conversation if conversation.employee_id == employee.employee_id else None


def list_conversations(
    employee: EmployeeContext, root: Path = CONVERSATIONS_PATH
) -> list[SavedConversation]:
    """The employee's own conversations, most recently used first."""

    folder = _folder(employee, root)
    if not folder.exists():
        return []
    conversations = []
    for path in folder.glob("*.json"):
        try:
            conversation = SavedConversation.model_validate_json(path.read_text(encoding="utf-8"))
        except ValueError:
            continue  # skip a damaged file instead of breaking the app
        if conversation.employee_id == employee.employee_id:
            conversations.append(conversation)
    return sorted(conversations, key=lambda c: c.updated_at, reverse=True)


def delete_conversation(
    employee: EmployeeContext, conversation_id: str, root: Path = CONVERSATIONS_PATH
) -> bool:
    path = _file(employee, conversation_id, root)
    if path.exists():
        path.unlink()
        return True
    return False


def delete_all_conversations(employee: EmployeeContext, root: Path = CONVERSATIONS_PATH) -> int:
    conversations = list_conversations(employee, root)
    for conversation in conversations:
        delete_conversation(employee, conversation.conversation_id, root)
    return len(conversations)


def saved_at_label(moment: datetime) -> str:
    return moment.astimezone().strftime("%d %b, %H:%M")

