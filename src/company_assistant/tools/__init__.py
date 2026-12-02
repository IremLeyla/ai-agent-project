"""Five narrow, typed, read-only tools plus an approval-gated customer email."""

from company_assistant.tools.actions import (
    ActionError,
    approve_action,
    edit_action,
    list_proposals,
    propose_customer_email,
    read_audit,
    reject_action,
)
from company_assistant.tools.context import ToolContext, create_tool_context
from company_assistant.tools.functions import (
    ToolResult,
    compare_sources,
    lookup_support_case,
    search_company_knowledge,
    search_work_items,
    verify_citations,
)
from company_assistant.tools.langchain_tools import build_tools

__all__ = [
    "ActionError",
    "ToolContext",
    "ToolResult",
    "approve_action",
    "build_tools",
    "compare_sources",
    "create_tool_context",
    "edit_action",
    "list_proposals",
    "lookup_support_case",
    "propose_customer_email",
    "read_audit",
    "reject_action",
    "search_company_knowledge",
    "search_work_items",
    "verify_citations",
]
