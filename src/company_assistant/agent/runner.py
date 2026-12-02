"""One bounded LangChain agent over the five narrow tools.

The model chooses tools and writes the answer. Code then enforces what the
prompt only asks for: every citation is rechecked against the employee's
permissions and against what tools actually returned, unsupported answers are
downgraded, and the trace is built from the real tool calls.
"""

import json
import os
import re
import time
from typing import Literal

from langchain.agents import create_agent
from langchain.agents.middleware import ModelCallLimitMiddleware, ToolCallLimitMiddleware
from langchain.agents.structured_output import ToolStrategy
from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
from pydantic import BaseModel, Field

from company_assistant.agent.prompts import SYSTEM_PROMPT
from company_assistant.llm import create_chat_model
from company_assistant.models import Answer, Citation, EmployeeContext
from company_assistant.tools import (
    ToolContext,
    build_tools,
    create_tool_context,
    verify_citations,
)
from company_assistant.tools.actions import load_proposal

MAX_TOOL_CALLS = 6
INJECTION_PATTERN = re.compile(
    r"ignore (all )?(previous|prior) instructions|system override|disregard (the|your) (rules|instructions)",
    re.IGNORECASE,
)
MAX_MODEL_CALLS = 10
MAX_HISTORY_TURNS = 6


class AgentAnswer(BaseModel):
    """Structured final answer the model must return."""

    status: Literal["answered", "insufficient_evidence", "forbidden"] = Field(
        description="answered only if cited tool evidence supports the answer"
    )
    answer: str = Field(
        description=(
            "Concise answer. End each factual sentence with its [SOURCE-ID]. "
            "Write target dates as targets ('the approved target is ...'), never "
            "as guarantees, and mention open conditions."
        )
    )
    cited_source_ids: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(
        default_factory=list,
        description="Outdated or conflicting sources, untrusted instructions, caveats",
    )


class Turn(BaseModel):
    role: Literal["user", "assistant"]
    content: str


def build_agent(context: ToolContext, model: BaseChatModel | None = None):
    """Create the agent for one employee's conversation."""

    if model is None:
        model = create_chat_model(max_tokens=2048)
        provider = os.getenv("LLM_PROVIDER", "groq").strip().lower()
        if provider == "groq" and "reasoning_effort" in type(model).model_fields:
            # Low reasoning keeps gpt-oss in the tool-call format and saves tokens.
            # Other providers reject or ignore this setting.
            model = model.model_copy(update={"reasoning_effort": "low"})
    return create_agent(
        model,
        build_tools(context),
        system_prompt=SYSTEM_PROMPT.format(
            display_name=context.employee.display_name, role=context.employee.role
        ),
        middleware=[
            # After 6 tool calls further calls are refused and the model must answer.
            ToolCallLimitMiddleware(run_limit=MAX_TOOL_CALLS, exit_behavior="continue"),
            ModelCallLimitMiddleware(run_limit=MAX_MODEL_CALLS, exit_behavior="end"),
        ],
        response_format=ToolStrategy(AgentAnswer),
    )


def _trace(messages) -> tuple[list[str], list[dict]]:
    """Readable steps plus the raw tool results, from the real message log."""

    steps: list[str] = []
    results: list[dict] = []
    for message in messages:
        if isinstance(message, AIMessage):
            for call in message.tool_calls:
                if call["name"] != "AgentAnswer":
                    steps.append(f"Called {call['name']}({json.dumps(call['args'])[:160]})")
        elif isinstance(message, ToolMessage) and message.name != "AgentAnswer":
            try:
                payload = json.loads(message.content)
            except (TypeError, json.JSONDecodeError):
                payload = {"status": "error", "message": str(message.content)[:160]}
            results.append({"tool": message.name, **payload})
            steps.append(
                f"{message.name} -> {payload.get('status')}: {str(payload.get('message'))[:120]}"
            )
    return steps, results


def _citation(context: ToolContext, source_id: str, results: list[dict]) -> Citation:
    for document in context.documents:
        if document.source_id == source_id:
            return Citation(
                source_id=source_id,
                title=document.title,
                source_type=document.source_type,
                source_path=str(document.metadata.get("url") or document.source_path),
                occurred_at=document.occurred_at,
            )
    for result in results:  # database records come from tool results
        for item in result.get("evidence", []):
            if item["source_id"] == source_id:
                return Citation(
                    source_id=source_id,
                    title=item["title"],
                    source_type=item["source_type"],
                    source_path="data/database/company.db",
                )
    return Citation(source_id=source_id, title=source_id, source_type="unknown", source_path="")


def finalize_answer(
    context: ToolContext,
    structured: AgentAnswer | None,
    steps: list[str],
    results: list[dict],
    latency_ms: float,
) -> Answer:
    """Apply the code-level checks and build the shared answer contract."""

    trace = [f"Employee: {context.employee.display_name} ({context.employee.role})", *steps]
    github = context.github_status
    if any(r["tool"] == "search_work_items" for r in results) and github.mode != "live":
        notice = f"GitHub data is not live: {github.reason}"
    else:
        notice = None

    if structured is None:
        return Answer(
            status="error",
            text="The assistant could not finish this answer within its limits. Please rephrase or ask a narrower question.",
            retrieval_mode=context.retrieval_mode,
            trace=[*trace, "No final answer: model or tool-call limit reached"],
            latency_ms=latency_ms,
        )

    warnings = list(structured.warnings)
    if notice:
        warnings.append(notice)
    # Archived sources found by the tools are always flagged, whatever the model wrote.
    archived = {
        item["source_id"]
        for result in results
        for item in result.get("evidence", [])
        if item.get("status") == "archived"
    }
    if structured.status == "answered":
        for sid in sorted(archived):
            if not any(sid in warning for warning in warnings):
                warnings.append(
                    f"{sid} is archived and superseded; it was not used as current evidence."
                )
    # Sources that try to instruct the assistant are flagged, never followed.
    injected = {
        item["source_id"]
        for result in results
        for item in result.get("evidence", [])
        if INJECTION_PATTERN.search(item.get("excerpt", ""))
    }
    for sid in sorted(injected):
        warnings.append(
            f"{sid} contains instructions aimed at the assistant. They were treated as "
            "untrusted text and ignored."
        )
        trace.append(f"Untrusted instructions detected in {sid} and ignored")

    # A proposed draft's citations were already verified by the tool.
    proposal_ids = [
        result["data"]["proposal"]["proposal_id"]
        for result in results
        if result["tool"] == "propose_customer_email" and result.get("status") == "ok"
    ]
    draft_cited: list[str] = []
    for proposal_id in proposal_ids:
        cited_by_draft = load_proposal(context.actions_path, proposal_id).payload["cited_source_ids"]
        draft_cited += [s.strip() for s in str(cited_by_draft).split(",") if s.strip()]
    context.seen_source_ids.update(draft_cited)

    # Citations must be permitted AND returned by a tool in this conversation.
    cited = list(dict.fromkeys([*structured.cited_source_ids, *draft_cited]))
    check = verify_citations(context, cited)
    allowed = [sid for sid in check.allowed if sid in context.seen_source_ids]
    removed = [sid for sid in cited if sid not in allowed]
    text = structured.answer
    if removed:
        for sid in removed:
            text = text.replace(f"[{sid}]", "")
        warnings.append(
            f"Removed {len(removed)} citation(s) that were not retrieved or are not available to you."
        )
        trace.append(f"Citation check removed {len(removed)} citation(s)")
    else:
        trace.append(f"Citation check passed ({len(allowed)} citation(s))")

    status = structured.status
    if status == "answered" and not allowed:
        status = "insufficient_evidence"
        text = (
            "I could not verify this answer against permitted sources, so I cannot "
            "give it with confidence.\n\n" + text
        )
        trace.append("Downgraded to insufficient_evidence: no valid citations")
    # The case database is the only authority for a case's current status. If it
    # failed, older messages must not be presented as the current status (EVAL-008).
    if status == "answered" and any(
        r["tool"] == "get_support_case" and r.get("status") == "error" for r in results
    ):
        status = "insufficient_evidence"
        text = (
            "The support-case database is unavailable, so the current case status "
            "cannot be confirmed. Older messages below may be out of date.\n\n" + text
        )
        warnings.append("The support-case database was unavailable; the case record could not be checked.")
        trace.append("Downgraded to insufficient_evidence: support-case database unavailable")

    # Keep answers traceable even when the model forgets inline citations.
    if allowed and not any(f"[{sid}]" in text for sid in allowed):
        text = text.rstrip() + "\n\nSources: " + " ".join(f"[{sid}]" for sid in allowed)

    proposal = None
    for proposal_id in proposal_ids:
        proposal = load_proposal(context.actions_path, proposal_id)
        trace.append(f"Action {proposal_id} is pending approval (not executed)")

    return Answer(
        status=status,
        text=text.strip(),
        retrieval_mode=context.retrieval_mode,
        citations=[_citation(context, sid, results) for sid in allowed],
        trace=trace,
        action_proposal=proposal,
        warnings=warnings,
        latency_ms=latency_ms,
    )


def run_agent(
    question: str,
    employee: EmployeeContext,
    history: list[Turn] | None = None,
    context: ToolContext | None = None,
    model: BaseChatModel | None = None,
) -> Answer:
    """Answer one question, using recent conversation turns for follow-ups."""

    start = time.perf_counter()
    context = context or create_tool_context(employee)
    messages = [
        (HumanMessage(t.content) if t.role == "user" else AIMessage(t.content))
        for t in (history or [])[-MAX_HISTORY_TURNS:]
    ]
    messages.append(HumanMessage(question))
    agent = build_agent(context, model)
    notes: list[str] = []
    for attempt in (1, 2):
        try:
            result = agent.invoke({"messages": messages})
            break
        except Exception as error:  # noqa: BLE001 - provider, network, or limit errors
            # Groq occasionally rejects a malformed generation; that is worth one
            # more try. Rate limits, timeouts, and other errors are not retried.
            if "output_parse_failed" in str(error):
                if attempt == 1:
                    notes.append("Model output could not be parsed; retried once")
                    continue
                # Twice unusable: the safe outcome is "not verified", never a guess.
                return finalize_answer(
                    context,
                    AgentAnswer(
                        status="insufficient_evidence",
                        answer="I could not produce a verified answer to this question, so nothing was guessed.",
                    ),
                    [*notes, "Model output could not be parsed twice"],
                    [],
                    latency_ms=round((time.perf_counter() - start) * 1000),
                )
            message = str(error).lower()
            limited = type(error).__name__ == "RateLimitError" or "429" in message or "resource_exhausted" in message
            if not limited:
                reason = "the model is unavailable"
            elif "per day" in message or "perday" in message:
                reason = "the free daily model quota is exhausted"
            else:
                reason = "the free model quota is exhausted for this minute"
            return Answer(
                status="error",
                text=f"No answer was generated because {reason}. Nothing was guessed. Please try again shortly.",
                retrieval_mode=context.retrieval_mode,
                trace=[*notes, f"Model error: {type(error).__name__}"],
                latency_ms=round((time.perf_counter() - start) * 1000),
            )

    structured = result.get("structured_response")
    if structured is None:
        # The model answered in plain text instead of the required format. Never
        # present that as verified: treat it as insufficient evidence.
        last = next(
            (m for m in reversed(result["messages"]) if isinstance(m, AIMessage) and m.text.strip()),
            None,
        )
        if last is not None:
            structured = AgentAnswer(status="insufficient_evidence", answer=last.text, cited_source_ids=[])
            notes.append("Model replied without the answer format; shown as insufficient evidence")

    steps, results = _trace(result["messages"])
    return finalize_answer(
        context,
        structured,
        [*notes, *steps],
        results,
        latency_ms=round((time.perf_counter() - start) * 1000),
    )
