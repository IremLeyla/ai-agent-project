"""Streamlit interface for the Northstar internal assistant.

The interface sets the employee identity; the agent and tools never choose it.
Approval controls live in their own tab, separate from the chat, so a model
answer can never approve its own action.
"""

import uuid

import streamlit as st

from company_assistant import service
from company_assistant.api import EMPLOYEES
from company_assistant.models import Answer
from company_assistant.tools import ActionError, read_audit

STATUS_BADGES = {
    "answered": ("Answered", "green"),
    "evidence_found": ("Evidence found (baseline)", "green"),
    "insufficient_evidence": ("Not enough evidence", "orange"),
    "forbidden": ("Not available to you", "red"),
    "error": ("Error", "red"),
}


# ------------------------------------------------------------------ helpers
def source_link(path: str) -> str:
    """Live GitHub issues get a real link; local files show their path."""

    return f"[open]({path})" if path.startswith("http") else f"`{path}`"


def render_answer(answer: Answer) -> None:
    label, color = STATUS_BADGES.get(answer.status, (answer.status, "gray"))
    st.badge(label, color=color)
    st.markdown(answer.text)
    for warning in answer.warnings:
        st.warning(warning, icon="⚠️")
    if answer.citations:
        with st.expander(f"Sources ({len(answer.citations)})"):
            for c in answer.citations:
                date = c.occurred_at.date().isoformat() if c.occurred_at else "no date"
                st.markdown(
                    f"- **{c.source_id}**: {c.title} ({c.source_type}, {date}) "
                    f"{source_link(c.source_path)}"
                )
    if answer.action_proposal:
        st.info(
            f"Draft **{answer.action_proposal.proposal_id}** is waiting for your approval "
            "in the **Approvals** tab. It has not been sent.",
            icon="✉️",
        )
    seconds = f"{answer.latency_ms / 1000:.1f} s" if answer.latency_ms else "n/a"
    with st.expander(f"How this answer was made ({answer.retrieval_mode}, {seconds})"):
        for step in answer.trace:
            st.markdown(f"- {step}")


def render_feedback(index: int, message: dict) -> None:
    """Thumbs plus a reason category and an optional short comment."""

    key = f"fb-{st.session_state.conversation_id}-{index}"
    if st.session_state.feedback_sent.get(key):
        st.caption("Thanks, your feedback was saved.")
        return
    rating = st.feedback("thumbs", key=key)
    if rating is None:
        return
    up = rating == 1
    with st.form(f"{key}-form", border=False):
        reasons = (
            ["helpful", "other"] if up
            else [r for r in service.FEEDBACK_REASONS if r != "helpful"]
        )
        reason = st.selectbox("What was the main reason?", reasons)
        comment = st.text_input("Comment (optional, no personal data)", max_chars=500)
        if st.form_submit_button("Send feedback"):
            service.record_feedback(
                employee,
                message["question"],
                Answer.model_validate(message["answer"]),
                "up" if up else "down",
                reason,
                comment,
            )
            st.session_state.feedback_sent[key] = True
            st.rerun()


def reset_conversation() -> None:
    st.session_state.messages = []
    st.session_state.conversation_id = uuid.uuid4().hex[:8]


# ------------------------------------------------------------------- layout
st.set_page_config(page_title="Northstar Assistant", page_icon="🧭", layout="centered")

if "conversation_id" not in st.session_state:
    reset_conversation()
    st.session_state.feedback_sent = {}

with st.sidebar:
    st.header("🧭 Northstar Assistant")
    employee_id = st.selectbox(
        "Signed in as (fictional profile)",
        options=list(EMPLOYEES),
        format_func=lambda key: f"{EMPLOYEES[key].display_name} ({EMPLOYEES[key].role})",
    )
    if st.session_state.get("employee_id") != employee_id:
        # A different person never inherits the previous conversation.
        st.session_state.employee_id = employee_id
        reset_conversation()
    employee = EMPLOYEES[employee_id]

    mode = st.radio(
        "Answer mode",
        ["Agent", "Baseline"],
        captions=["Tool-using agent with citations", "Keyword search only, no AI model"],
    )
    st.button("New conversation", on_click=reset_conversation, use_container_width=True)

    st.divider()
    st.subheader("Data status")
    with st.spinner("Loading sources..."):
        info = service.system_status(employee)
    github = info["github"]
    if github.mode == "live":
        fetched = github.fetched_at.strftime("%Y-%m-%d %H:%M UTC") if github.fetched_at else ""
        st.success(f"GitHub: **live** ({github.repository}), {github.issue_count} issues, {fetched}")
    else:
        st.warning(f"GitHub: **not live**. {github.reason or ''}")
    index = info["index"]
    if index:
        st.caption(
            f"Search index: {index.source_count} sources, {index.chunk_count} chunks, "
            f"last updated {index.last_indexed_at.strftime('%Y-%m-%d %H:%M UTC')}"
        )
    else:
        st.caption("Search index: not built yet")
    st.caption(f"Retrieval: {info['retrieval_mode']}")
    st.caption(f"Model: {info['model']}")
    st.caption("Free model tier: about one agent question per minute.")

chat_tab, approvals_tab = st.tabs(["💬 Chat", "✉️ Approvals"])

# --------------------------------------------------------------------- chat
with chat_tab:
    st.caption(f"Answers only use sources that **{employee.display_name}** is allowed to see.")
    for i, message in enumerate(st.session_state.messages):
        with st.chat_message("user"):
            st.markdown(message["question"])
        with st.chat_message("assistant"):
            render_answer(Answer.model_validate(message["answer"]))
            render_feedback(i, message)

    if question := st.chat_input("Ask about customers, projects, policies, or work items"):
        with st.chat_message("user"):
            st.markdown(question)
        with st.chat_message("assistant"):
            if mode == "Agent":
                with st.spinner("Searching permitted sources and checking citations..."):
                    answer = service.answer_with_agent(
                        question, employee, st.session_state.conversation_id
                    )
            else:
                answer = service.answer_with_baseline(question, employee)
        st.session_state.messages.append(
            {"question": question, "answer": answer.model_dump(mode="json")}
        )
        st.rerun()

# ---------------------------------------------------------------- approvals
with approvals_tab:
    st.caption(
        "Drafts the assistant prepared for you. Nothing is sent until you approve it here. "
        "Sending is simulated: approved emails go to a local outbox."
    )
    proposals = service.pending_and_recent_actions(employee)
    if not proposals:
        st.info("No drafts yet. Ask the assistant in the chat to draft a customer email.")
    latest_pending = next(
        (p.proposal_id for p in proposals if p.status == "pending_approval"), None
    )
    for proposal in proposals:
        pid = proposal.proposal_id
        with st.container(border=True):
            title, tag = st.columns([4, 1])
            title.markdown(f"**{pid}** to `{proposal.destination}`")
            if pid == latest_pending:
                with tag:
                    st.badge("latest", icon="✨", color="violet")
            created = (
                proposal.created_at.astimezone().strftime("%d %b %Y, %H:%M")
                if proposal.created_at else "unknown time"
            )
            st.caption(f"Created {created} · Sources: {proposal.payload.get('cited_source_ids')}")
            if proposal.status != "pending_approval":
                color = {"executed": "green", "rejected": "gray"}.get(proposal.status, "red")
                st.badge(proposal.status, color=color)
                st.markdown(f"**Subject:** {proposal.payload['subject']}")
                st.text(proposal.payload["body"])
                continue
            st.badge("pending approval", color="orange")
            subject = st.text_input("Subject", proposal.payload["subject"], key=f"{pid}-s")
            body = st.text_area("Body", proposal.payload["body"], height=220, key=f"{pid}-b")
            edited = subject != proposal.payload["subject"] or body != proposal.payload["body"]
            save, send, cancel = st.columns(3)
            try:
                if save.button("Save edits", key=f"{pid}-e", disabled=not edited):
                    service.edit(employee, pid, subject, body)
                    st.toast("Edits saved. The draft is still pending.")
                    st.rerun()
                if send.button(
                    "Approve and send", key=f"{pid}-a", type="primary", disabled=edited,
                    help="Save your edits first" if edited else None,
                ):
                    result = service.approve(employee, pid)
                    if result.status == "executed":
                        st.toast("Approved. Email written to the local outbox (simulated send).")
                    else:
                        st.toast(f"Not sent: the draft {result.status}. See the audit log.")
                    st.rerun()
                if cancel.button("Reject", key=f"{pid}-r"):
                    service.reject(employee, pid)
                    st.toast("Draft rejected. Nothing was sent.")
                    st.rerun()
            except ActionError as error:
                st.error(str(error))

    own_ids = {p.proposal_id for p in proposals}
    audit = [r for r in read_audit(service.ACTIONS_PATH) if r["proposal_id"] in own_ids]
    if audit:
        with st.expander(f"Audit log ({len(audit)} events)"):
            st.dataframe(
                [{k: r[k] for k in ("at", "proposal_id", "event", "actor", "status", "note")}
                 for r in reversed(audit)],
                hide_index=True,
            )
