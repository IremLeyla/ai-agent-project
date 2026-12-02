"""FastAPI boundary for the internal assistant application layer."""

from typing import Literal

from fastapi import FastAPI, HTTPException, status
from pydantic import BaseModel, Field

from company_assistant import service
from company_assistant.models import ActionProposal, Answer, EmployeeContext, EmployeeRole
from company_assistant.tools import ActionError

app = FastAPI(title="Northstar Internal Assistant", version="0.2.0")

EMPLOYEES = {
    "maya": EmployeeContext(
        employee_id="maya", display_name="Maya Chen", role="customer_success"
    ),
    "leo": EmployeeContext(
        employee_id="leo", display_name="Leo Martins", role="engineering"
    ),
    "priya": EmployeeContext(
        employee_id="priya", display_name="Priya Shah", role="people_operations"
    ),
    "omar": EmployeeContext(
        employee_id="omar", display_name="Omar Haddad", role="finance"
    ),
}


class AskRequest(BaseModel):
    question: str = Field(min_length=1, max_length=2000)
    employee_id: str
    conversation_id: str | None = None
    mode: Literal["agent", "baseline"] = "agent"


class EmployeeRequest(BaseModel):
    """Identity for approval steps. In production this comes from SSO, not the body."""

    employee_id: str


class EditRequest(EmployeeRequest):
    subject: str | None = None
    body: str | None = None


class FeedbackRequest(EmployeeRequest):
    question: str = Field(min_length=1, max_length=2000)
    answer: Answer
    rating: Literal["up", "down"]
    reason: str
    comment: str = Field(default="", max_length=500)


class HealthResponse(BaseModel):
    status: str
    employee_roles: list[EmployeeRole]


@app.get("/health")
def health() -> HealthResponse:
    """Return a small readiness response without calling a model."""

    return HealthResponse(
        status="ok",
        employee_roles=[
            "customer_success",
            "engineering",
            "people_operations",
            "finance",
        ],
    )


def _employee(employee_id: str) -> EmployeeContext:
    employee = EMPLOYEES.get(employee_id)
    if employee is None:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Unknown employee profile.",
        )
    return employee


@app.post("/ask", response_model=Answer)
def ask(request: AskRequest) -> Answer:
    """Answer with the agent (default) or the model-free lexical baseline."""

    employee = _employee(request.employee_id)
    if request.mode == "baseline":
        return service.answer_with_baseline(request.question, employee)
    return service.answer_with_agent(
        request.question, employee, request.conversation_id or "default"
    )


@app.get("/actions/{employee_id}", response_model=list[ActionProposal])
def list_actions(employee_id: str) -> list[ActionProposal]:
    """The employee's own proposals only."""

    return service.pending_and_recent_actions(_employee(employee_id))


def _approval_step(step, *args) -> ActionProposal:
    try:
        return step(*args)
    except ActionError as error:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(error)) from error


@app.post("/actions/{proposal_id}/approve", response_model=ActionProposal)
def approve(proposal_id: str, request: EmployeeRequest) -> ActionProposal:
    """Separate human approval. Execution is simulated (local outbox)."""

    return _approval_step(service.approve, _employee(request.employee_id), proposal_id)


@app.post("/actions/{proposal_id}/edit", response_model=ActionProposal)
def edit(proposal_id: str, request: EditRequest) -> ActionProposal:
    return _approval_step(
        service.edit, _employee(request.employee_id), proposal_id, request.subject, request.body
    )


@app.post("/actions/{proposal_id}/reject", response_model=ActionProposal)
def reject(proposal_id: str, request: EmployeeRequest) -> ActionProposal:
    return _approval_step(service.reject, _employee(request.employee_id), proposal_id)


@app.post("/feedback")
def feedback(request: FeedbackRequest) -> dict:
    try:
        return service.record_feedback(
            _employee(request.employee_id), request.question, request.answer,
            request.rating, request.reason, request.comment,
        )
    except ValueError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error


@app.get("/status/{employee_id}")
def system_status(employee_id: str) -> dict:
    """GitHub live/fallback mode, index freshness, model, retrieval mode."""

    return service.system_status(_employee(employee_id))
