"""Expose the five narrow tools to a LangChain agent.

Tools are built per conversation around a fixed ``ToolContext``, so the model
can choose a tool and its arguments but never the employee identity. Approval,
editing, and rejection of actions are deliberately NOT tools.
"""

from typing import Literal

from langchain_core.tools import BaseTool, tool

from company_assistant.tools import actions, functions
from company_assistant.tools.context import ToolContext


def build_tools(context: ToolContext) -> list[BaseTool]:
    @tool
    def search_company_knowledge(query: str) -> dict:
        """Search Northstar emails, Slack messages, and documents (policies,
        release briefs) that the current employee may see. Use for customer
        commitments, refund rules, release dates, and company policy. Returns
        evidence with source IDs; archived sources are flagged."""
        return functions.search_company_knowledge(context, query).model_dump(mode="json", exclude_none=True)

    @tool
    def search_work_items(
        query: str = "", state: Literal["open", "closed", "all"] = "all"
    ) -> dict:
        """Search GitHub issues (engineering work items) the current employee may
        see. Use for questions about open or closed issues, blockers, and
        engineering tasks. Leave query empty to list issues. Says whether the
        data is live or a saved local copy."""
        return functions.search_work_items(context, query, state).model_dump(mode="json", exclude_none=True)

    @tool
    def get_support_case(case_id: str) -> dict:
        """Look up one customer support case by its ID, e.g. CASE-481. Returns
        status, owner, severity, customer name, and last update. Use only when
        a case ID is known."""
        return functions.lookup_support_case(context, case_id).model_dump(mode="json", exclude_none=True)

    @tool
    def compare_sources(source_ids: list[str]) -> dict:
        """Compare several sources (by source ID) that may conflict, e.g. two
        policies or an old and a new date. Orders them by authority and date and
        flags archived sources and differing dates or EUR amounts. Use before
        answering whenever evidence disagrees or may be outdated."""
        return functions.compare_sources(context, source_ids).model_dump(mode="json", exclude_none=True)

    @tool
    def propose_customer_email(
        to: str, subject: str, body: str, cited_source_ids: list[str]
    ) -> dict:
        """Draft an email to a customer, e.g. to correct a date that was
        communicated earlier. The draft is NOT sent: it is saved as pending and
        the employee must approve it separately in the interface. Only known
        customer addresses are allowed, and the draft must cite its sources."""
        return actions.propose_customer_email(
            context, to, subject, body, cited_source_ids
        ).model_dump(mode="json", exclude_none=True)

    return [
        search_company_knowledge,
        search_work_items,
        get_support_case,
        compare_sources,
        propose_customer_email,
    ]
