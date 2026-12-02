"""Streamlit interface for the Northstar internal assistant.

The interface sets the employee identity; the agent and tools never choose it.
Approval controls live in their own tab, separate from the chat, so a model
answer can never approve its own action.
"""

import uuid

import streamlit as st
from streamlit import config as st_config

from company_assistant import service
from company_assistant.auth import login_configured, seconds_locked, verify_login
from company_assistant.api import EMPLOYEES
from company_assistant.history import saved_at_label
from company_assistant.models import Answer
from company_assistant.tools import ActionError, read_audit

MASCOT = "assets/giraffe.svg"          # full giraffe: login screen and empty chat
AVATAR = "assets/giraffe-face.svg"     # face close-up: chat avatar and sidebar logo

MASCOT_NAME = "Gigi"

# Clickable example questions per role. Each list tells a short demo story and
# only touches sources that role may see.
EXAMPLES = {
    "customer_success": [
        "What is the refund approval threshold?",
        "When will Atlas be available to Acme Freight?",
        "What is the status and owner of CASE-481?",
        "Draft an email to Acme Freight correcting the Atlas date.",
    ],
    "engineering": [
        "Which GitHub issues block the Atlas release?",
        "Summarize the recent Atlas deployment notes.",
        "Show me the restricted compensation review.",
    ],
    "people_operations": [
        "Show me the restricted compensation review.",
        "What does the AI assistant security standard require?",
    ],
    "finance": [
        "Who must approve a refund of EUR 6,000?",
        "What must Finance validate before the Atlas release?",
        "What exact Atlas revenue will we get next quarter?",
    ],
}

STATUS_BADGES = {
    "answered": ("Answered", "green"),
    "evidence_found": ("Evidence found (baseline)", "green"),
    "insufficient_evidence": ("Not enough evidence", "orange"),
    "forbidden": ("Not available to you", "red"),
    "error": ("Error", "red"),
}


# Theme presets. Streamlit sends the theme with every page run, so changing
# these options and rerunning switches the look. In this local prototype the
# choice applies to the whole app (all browser tabs), not per person.
THEMES = {
    "Lavender": {"base": "light", "primaryColor": "#8B6FD6", "backgroundColor": "#FFFFFF",
                 "secondaryBackgroundColor": "#F1ECFB", "textColor": "#251E33",
                 "borderColor": "#D9CEF3"},
    "Pink": {"base": "light", "primaryColor": "#D6457A", "backgroundColor": "#FFFFFF",
             "secondaryBackgroundColor": "#FCE8F0", "textColor": "#2B1A23",
             "borderColor": "#F3C4D6"},
    "Mint": {"base": "light", "primaryColor": "#2E9E7A", "backgroundColor": "#FFFFFF",
             "secondaryBackgroundColor": "#E6F6EF", "textColor": "#17302A",
             "borderColor": "#BFE5D5"},
    "Butter yellow": {"base": "light", "primaryColor": "#C9921A", "backgroundColor": "#FFFEF8",
                      "secondaryBackgroundColor": "#FFF6D6", "textColor": "#2E2715",
                      "borderColor": "#F1DF9F"},
    "Light": {"base": "light", "primaryColor": "#3B6FD8", "backgroundColor": "#FFFFFF",
              "secondaryBackgroundColor": "#F0F2F6", "textColor": "#1F2430",
              "borderColor": "#DADDE3"},
    "Dark": {"base": "dark", "primaryColor": "#B39DFF", "backgroundColor": "#14121A",
             "secondaryBackgroundColor": "#231F2E", "textColor": "#ECE8F5",
             "borderColor": "#3A3448"},
}


def apply_theme(name: str) -> None:
    for option, value in THEMES[name].items():
        st_config.set_option(f"theme.{option}", value)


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


def remaining_examples() -> list[str]:
    asked = {m["question"] for m in st.session_state.messages}
    return [e for e in EXAMPLES.get(employee.role, []) if e not in asked]


def example_buttons(key_prefix: str) -> None:
    """Role examples not yet asked in this chat; a click asks the question."""

    for example in remaining_examples():
        if st.button(
            example, key=f"{key_prefix}-{example}", icon=":material/chat_bubble:",
            width="stretch",
        ):
            st.session_state.pending_question = example
            st.rerun()


def reset_conversation() -> None:
    st.session_state.messages = []
    st.session_state.conversation_id = uuid.uuid4().hex[:8]


def open_conversation(conversation_id: str) -> None:
    stored = service.load_saved_conversation(employee, conversation_id)
    if stored is None:
        return
    st.session_state.conversation_id = conversation_id
    st.session_state.messages = [
        {"question": m.question, "answer": m.answer.model_dump(mode="json")}
        for m in stored.messages
    ]


def delete_conversation(conversation_id: str) -> None:
    service.delete_saved_conversation(employee, conversation_id)
    if st.session_state.conversation_id == conversation_id:
        reset_conversation()


def rename_conversation(conversation_id: str) -> None:
    title = st.session_state.get(f"title-{conversation_id}", "")
    service.rename_saved_conversation(employee, conversation_id, title)


def log_out() -> None:
    # Clear everything: the next person starts with no identity and no chat.
    for key in list(st.session_state.keys()):
        if key not in ("theme", "applied_theme"):
            del st.session_state[key]


def login_screen() -> None:
    """Identity comes from a password check, never from a free profile choice."""

    st.image(MASCOT, width=150)
    st.title("Northstar Assistant")
    st.caption(f"Sign in to chat with {MASCOT_NAME}, your company knowledge helper.")
    if not login_configured(list(EMPLOYEES)):
        st.error("Login is not configured (AUTH_* hashes missing in .env), so nobody can sign in.")
        st.stop()
    with st.form("login"):
        st.subheader("Sign in")
        employee_id = st.selectbox(
            "Employee (fictional)", list(EMPLOYEES),
            format_func=lambda key: EMPLOYEES[key].display_name,
        )
        password = st.text_input("Demo password", type="password")
        submitted = st.form_submit_button("Sign in", type="primary")
    if submitted:
        if (employee := verify_login(employee_id, password, EMPLOYEES)) is not None:
            st.session_state.employee_id = employee.employee_id
            reset_conversation()
            st.rerun()
        elif wait := seconds_locked(employee_id):
            st.error(f"Too many failed attempts. Try again in {wait} s.")
        else:
            st.error("Wrong employee or password.")  # never say which one was wrong
    st.caption(
        "Prototype login standing in for company single sign-on. Each person sees only "
        "what their role allows; switching person means signing out."
    )
    st.stop()


def delete_all_conversations() -> None:
    service.delete_all_saved_conversations(employee)
    reset_conversation()
    st.session_state.confirm_delete_all = False


# ------------------------------------------------------------------- layout
st.set_page_config(page_title="Northstar Assistant", page_icon=AVATAR, layout="centered")

if "conversation_id" not in st.session_state:
    reset_conversation()
if "feedback_sent" not in st.session_state:
    st.session_state.feedback_sent = {}

if st.session_state.get("employee_id") not in EMPLOYEES:
    login_screen()
employee = EMPLOYEES[st.session_state.employee_id]

with st.sidebar:
    st.logo(AVATAR, size="large")
    st.header("Northstar Assistant")
    who, out = st.columns([3, 2])
    who.markdown(f"**{employee.display_name}**  \n{employee.role.replace('_', ' ')}")
    out.button("Sign out", on_click=log_out, width="stretch")

    st.button("➕ New conversation", on_click=reset_conversation, width="stretch")

    st.subheader("Past conversations")
    past = service.list_saved_conversations(employee)
    if not past:
        st.caption("Your conversations will appear here.")
    for convo in past[:10]:
        current = convo.conversation_id == st.session_state.conversation_id
        open_col, menu_col = st.columns([5, 1], vertical_alignment="center")
        open_col.button(
            f"{'▸ ' if current else ''}{convo.title}",
            key=f"open-{convo.conversation_id}",
            help=f"Last used {saved_at_label(convo.updated_at)} · {len(convo.messages)} question(s)",
            on_click=open_conversation, args=(convo.conversation_id,),
            width="stretch", type="primary" if current else "secondary",
        )
        with menu_col.popover("", icon=":material/more_vert:", help="Rename or delete"):
            st.text_input(
                "Rename", convo.title, max_chars=60, key=f"title-{convo.conversation_id}"
            )
            st.button(
                "Save name", key=f"ren-{convo.conversation_id}", icon=":material/edit:",
                on_click=rename_conversation, args=(convo.conversation_id,),
                width="stretch",
            )
            st.button(
                "Delete conversation", key=f"del-{convo.conversation_id}",
                icon=":material/delete:", on_click=delete_conversation,
                args=(convo.conversation_id,), width="stretch",
            )
    if past:
        if not st.session_state.get("confirm_delete_all"):
            if st.button("Delete all my conversations", width="stretch"):
                st.session_state.confirm_delete_all = True
                st.rerun()
        else:
            st.warning(f"Delete all {len(past)} saved conversations? This cannot be undone.")
            yes, no = st.columns(2)
            yes.button("Yes, delete", on_click=delete_all_conversations, type="primary")
            if no.button("Cancel"):
                st.session_state.confirm_delete_all = False
                st.rerun()
        st.caption("Saved only on this computer, visible only to you. Up to 30 are kept.")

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

    st.divider()
    theme = st.selectbox("🎨 Theme", list(THEMES), key="theme")
    if st.session_state.get("applied_theme") != theme:
        apply_theme(theme)
        st.session_state.applied_theme = theme
        st.rerun()

chat_tab, approvals_tab, evaluation_tab = st.tabs(["💬 Chat", "✉️ Approvals", "📊 Evaluation"])

# --------------------------------------------------------------------- chat
with chat_tab:
    st.caption(f"Answers only use sources that **{employee.display_name}** is allowed to see.")
    if not st.session_state.messages:
        mascot_col, hello_col = st.columns([1, 3], vertical_alignment="center")
        mascot_col.image(MASCOT, width=130)
        with hello_col:
            st.markdown(f"### Hi {employee.display_name.split()[0]}! I'm {MASCOT_NAME} 🦒")
            st.markdown(
                "I find answers for you in Northstar's documents, emails, and tickets. "
                "Every answer comes with its source, and I never guess."
            )
        st.caption("Try one of these:")
        example_buttons("ex")

    for i, message in enumerate(st.session_state.messages):
        with st.chat_message("user"):
            st.markdown(message["question"])
        with st.chat_message("assistant", avatar=AVATAR):
            render_answer(Answer.model_validate(message["answer"]))
            render_feedback(i, message)

    if st.session_state.messages and remaining_examples():
        with st.popover("Try next", icon=":material/lightbulb:"):
            example_buttons("next")

    typed = st.chat_input(f"Ask {MASCOT_NAME} about customers, projects, policies, or work items")
    if question := typed or st.session_state.pop("pending_question", None):
        with st.chat_message("user"):
            st.markdown(question)
        with st.chat_message("assistant", avatar=AVATAR):
            with st.spinner(f"{MASCOT_NAME} is stretching her neck through your permitted sources..."):
                answer = service.answer_with_agent(
                    question, employee, st.session_state.conversation_id
                )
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

# --------------------------------------------------------------- evaluation
with evaluation_tab:
    # Fictional evaluation cases and scores only; no private conversations.
    from company_assistant.evaluation import dashboard

    dashboard.render()
