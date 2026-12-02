"""Interface-independent baseline assistant service."""

from collections import OrderedDict
from dataclasses import dataclass, field
from pathlib import Path
from textwrap import shorten

from company_assistant.agent import Turn, run_agent
from company_assistant.connectors import load_all_documents
from company_assistant.models import Answer, Citation, EmployeeContext
from company_assistant.retrieval import lexical_search
from company_assistant.tools import ToolContext, create_tool_context


def _excerpt(content: str, width: int = 240) -> str:
    """Create a compact readable preview without cutting a word in half."""

    normalized = " ".join(content.split())
    return shorten(normalized, width=width, placeholder="...")


MAX_CONVERSATIONS = 50


@dataclass
class Conversation:
    """One employee's conversation: tool context (what was retrieved) and turns."""

    context: ToolContext
    history: list[Turn] = field(default_factory=list)


_conversations: OrderedDict[str, Conversation] = OrderedDict()


def get_conversation(employee: EmployeeContext, conversation_id: str) -> Conversation:
    """Return the conversation, scoped to the employee so contexts are never shared."""

    key = f"{employee.employee_id}:{conversation_id}"
    if key not in _conversations:
        _conversations[key] = Conversation(context=create_tool_context(employee))
        while len(_conversations) > MAX_CONVERSATIONS:
            _conversations.popitem(last=False)
    _conversations.move_to_end(key)
    return _conversations[key]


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
    return answer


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
