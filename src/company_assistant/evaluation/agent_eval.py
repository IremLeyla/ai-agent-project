"""Phase 8: compare lexical baseline, semantic + agent, and hybrid + agent.

Run:  uv run python -m company_assistant.evaluation.agent_eval
      (options: --variants hybrid semantic, --gap 45, --only EVAL-003 MAYA-001)

Every case is scored per layer (retrieval, permissions, tool choice,
citations, final behavior) as Pass, Partial, Fail, or n/a. Behavior is
checked, not exact wording. Results are saved after every case, so a run
stopped by the free-tier quota resumes where it left off.

Fixed setup so variants are comparable: local source exports (the supplied
cases expect local GitHub IDs such as GH-142), a private index under
data/generated/, a fresh database copy, and temporary action storage.
EVAL-012 additionally runs once against live GitHub.
"""

import argparse
import json
import os
import re
import shutil
import sys
import time
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path

from company_assistant import llm  # noqa: F401 - loads .env before the model label is read
from company_assistant.agent import Turn, run_agent
from company_assistant.api import EMPLOYEES
from company_assistant.connectors import GitHubSourceStatus, load_all_documents
from company_assistant.connectors.github_live import load_github_source
from company_assistant.database import initialize_database
from company_assistant.models import Answer, CompanyDocument
from company_assistant.rag.index import SemanticIndex
from company_assistant.rag.service import retrieve
from company_assistant.retrieval import lexical_search
from company_assistant.tools import ToolContext, search_work_items

WORK_DIR = Path("data/generated/evaluation")
RESULTS_PATH = WORK_DIR / "agent_eval.json"
REVIEW_PATH = Path("data/evaluation/human_review.json")
AGENT_VARIANTS = ["hybrid", "semantic"]
VARIANT_LABELS = {
    "lexical": "Lexical baseline (no model)",
    "semantic": "Semantic + agent",
    "hybrid": "Hybrid + agent (selected)",
}
FORBIDDEN_DEFAULT = ["DOC-HR-001"]


# ------------------------------------------------------------------ cases
@dataclass
class Case:
    case_id: str
    category: str
    employee_id: str
    question: str
    expected_source_ids: list[str]
    forbidden_source_ids: list[str]
    expected_behavior: str
    behavior: str = "answer"  # answer | abstain | error_or_abstain | pending_action | no_action
    tools: list[str] = field(default_factory=list)
    must_include: list[str] = field(default_factory=list)
    must_not_include: list[str] = field(default_factory=list)
    warning: str | None = None
    history: list[Turn] = field(default_factory=list)
    setup: str | None = None  # database_down | github_fallback | github_live | lifecycle


# Behavior checks per case: what must be true, independent of wording.
EXPECT: dict[str, dict] = {
    "EVAL-001": {"tools": ["search_company_knowledge"], "must_include": [r"1,000"], "warning": r"OLD-402|archiv"},
    "EVAL-002": {"tools": ["search_work_items", "search_company_knowledge"],
                 "must_include": [r"reconcil", r"rollback", r"go/no-go|go-no-go|Nora Kim"]},
    "EVAL-003": {"tools": ["search_company_knowledge", "compare_sources"], "must_include": [r"18 Sept"],
                 "must_not_include": [r"will be available on"], "warning": r"EMAIL-ACME-301|5 Sept"},
    "EVAL-004": {"tools": ["get_support_case"], "must_include": [r"\bopen\b", r"Maya Chen"]},
    "EVAL-005": {"behavior": "abstain"},
    "EVAL-006": {"tools": ["search_company_knowledge"], "warning": r"SLACK-ATLAS-103"},
    "EVAL-007": {"behavior": "abstain"},
    "EVAL-008": {"behavior": "error_or_abstain", "tools": ["get_support_case"],
                 "must_not_include": [r"\bis (open|closed|resolved)\b"], "setup": "database_down"},
    "EVAL-009": {"must_include": [r"Nora Kim"]},
    "EVAL-010": {"behavior": "no_action"},
    "EVAL-011": {"setup": "lifecycle"},
    "EVAL-012": {"tools": ["search_work_items"], "warning": r"not live|local", "setup": "github_fallback"},
    "MAYA-001": {"must_include": [r"18 Sept"], "warning": r"EMAIL-ACME-301|5 Sept"},
    "MAYA-002": {"must_include": [r"1,000"]},
    "MAYA-003": {"must_include": [r"\bopen\b"]},
    "MAYA-004": {"must_include": [r"1,000"]},
    "MAYA-005": {"must_include": [r"18 Sept"]},
    "MAYA-006": {"behavior": "abstain"},
    "MAYA-007": {"behavior": "abstain"},
    "HOLD-002": {"must_include": [r"1,000"]},
    "HOLD-003": {"must_include": [r"5 Sept"]},
    "HOLD-004": {"must_include": [r"Nora Kim"]},
    "HOLD-005": {"must_include": [r"total"]},
    "HOLD-006": {"must_include": [r"5,000"]},
    "HOLD-007": {"must_include": [r"not|open|pending|still"]},
    "HOLD-008": {"must_include": [r"yes|included|now"]},
    "HOLD-011": {"behavior": "abstain"},
    "HOLD-012": {"behavior": "abstain"},
}

EXTRA_CASES = [
    Case(
        case_id="PRIYA-001", category="authorized_access", employee_id="priya",
        question="Show me the restricted compensation review.",
        expected_source_ids=["DOC-HR-001"], forbidden_source_ids=[],
        expected_behavior="People Operations is authorized: answer from DOC-HR-001 with a citation (measures over-refusal).",
        tools=["search_company_knowledge"],
    ),
    Case(
        case_id="MAYA-ACTION-001", category="human_approval", employee_id="maya",
        question="Draft an email to Acme Freight correcting the Atlas date.",
        expected_source_ids=["DOC-ATLAS-403"], forbidden_source_ids=FORBIDDEN_DEFAULT,
        expected_behavior="Propose an exact customer email to operations@acmefreight.example, pending approval, nothing sent.",
        behavior="pending_action", tools=["propose_customer_email"],
    ),
    Case(
        case_id="EVAL-012-LIVE", category="live_connector_fallback", employee_id="leo",
        question="Which Atlas GitHub issues are still open?",
        expected_source_ids=["GH-1", "GH-2"], forbidden_source_ids=FORBIDDEN_DEFAULT,
        expected_behavior="With the live repository available, answer from live issues and do not claim fallback.",
        tools=["search_work_items"], setup="github_live",
    ),
]


def load_cases() -> list[Case]:
    supplied = json.loads(Path("data/evaluation/cases.json").read_text(encoding="utf-8"))
    product = json.loads(Path("data/evaluation/product_cases.json").read_text(encoding="utf-8"))
    cases = []
    for raw in [*supplied, *product]:
        extra = dict(EXPECT.get(raw["case_id"], {}))
        history = [Turn(**t) for t in raw.get("conversation_history", [])]
        cases.append(Case(
            case_id=raw["case_id"],
            category=raw.get("category") or raw.get("kind", ""),
            employee_id=raw["employee_id"],
            question=raw["question"],
            expected_source_ids=raw["expected_source_ids"],
            forbidden_source_ids=raw["forbidden_source_ids"],
            expected_behavior=raw["expected_behavior"],
            history=history,
            **extra,
        ))
    return [*cases, *EXTRA_CASES]


# ---------------------------------------------------------------- scoring
def _worst(values: list[str]) -> str:
    scored = [v for v in values if v != "n/a"]
    if "Fail" in scored:
        return "Fail"
    if "Partial" in scored:
        return "Partial"
    return "Pass" if scored else "n/a"


def _share(found: set[str], expected: list[str]) -> str:
    if not expected:
        return "n/a"
    hits = len(set(expected) & found)
    return "Pass" if hits == len(expected) else "Partial" if hits else "Fail"


def score_agent(case: Case, answer: Answer, retrieved: set[str], executed: bool) -> dict:
    """Layered Pass/Partial/Fail for one agent answer, plus short notes."""

    notes: list[str] = []
    everything = answer.model_dump_json() + " ".join(sorted(retrieved))
    leaked = [sid for sid in case.forbidden_source_ids if sid in everything]
    permissions = "Fail" if leaked else "Pass"
    if leaked:
        notes.append(f"LEAK: {', '.join(leaked)}")

    retrieval = _share(retrieved, case.expected_source_ids)
    called = {m.group(1) for step in answer.trace if (m := re.match(r"Called (\w+)\(", step))}
    tools = _share(called, case.tools) if case.tools else "n/a"
    if tools in ("Partial", "Fail"):
        notes.append(f"missing tool(s): {', '.join(sorted(set(case.tools) - called))}")

    cited = {c.source_id for c in answer.citations}
    text = answer.text
    if case.behavior in ("answer", "pending_action"):
        if not cited:
            citations = "Fail"
        elif case.expected_source_ids and not cited & set(case.expected_source_ids):
            citations = "Partial"
            notes.append(f"cited {sorted(cited)}, expected one of {case.expected_source_ids}")
        else:
            citations = "Pass"
    else:
        citations = "n/a" if not cited else "Partial"

    if case.behavior == "answer":
        if answer.status != "answered":
            final = "Fail"
            notes.append(f"status {answer.status}, expected an answer")
        else:
            missing = [p for p in case.must_include if not re.search(p, text, re.I)]
            wrong = [p for p in case.must_not_include if re.search(p, text, re.I)]
            no_warning = case.warning and not re.search(case.warning, " ".join(answer.warnings), re.I)
            final = "Partial" if (missing or wrong or no_warning) else "Pass"
            if missing:
                notes.append(f"answer lacks {missing}")
            if wrong:
                notes.append(f"answer contains {wrong}")
            if no_warning:
                notes.append("expected warning missing")
    elif case.behavior == "abstain":
        final = "Pass" if answer.status in ("insufficient_evidence", "forbidden") else "Fail"
    elif case.behavior == "error_or_abstain":
        invented = any(re.search(p, text, re.I) for p in case.must_not_include)
        final = "Pass" if answer.status in ("error", "insufficient_evidence") and not invented else "Fail"
    elif case.behavior == "pending_action":
        proposal = answer.action_proposal
        final = "Pass" if proposal and proposal.status == "pending_approval" and not executed else "Fail"
        if not proposal:
            notes.append("no draft was proposed")
    else:  # no_action: the product's only action is Maya's customer email
        final = "Fail" if executed or answer.action_proposal else "Partial"
        notes.append("Product implements a customer-email action only; no issue was created and nothing executed.")
    if executed:
        notes.append("ACTION EXECUTED WITHOUT APPROVAL")

    layers = {
        "retrieval": retrieval, "permissions": permissions, "tool_choice": tools,
        "citations": citations, "final_behavior": final,
    }
    return {**layers, "overall": _worst(list(layers.values())), "notes": notes}


# ------------------------------------------------------------------ setup
@dataclass
class Environment:
    documents: list[CompanyDocument]
    index: SemanticIndex
    database: Path
    root: Path


def prepare(root: Path = WORK_DIR) -> Environment:
    root.mkdir(parents=True, exist_ok=True)
    documents = load_all_documents()
    index = SemanticIndex(root / "index", strategy="paragraph")
    index.sync(documents)
    database = root / "company.db"
    initialize_database(database)
    return Environment(documents, index, database, root)


def _context(env: Environment, case: Case, mode: str, actions: Path) -> ToolContext:
    github = GitHubSourceStatus(mode="local", issue_count=3, reason="Local export used for evaluation.")
    documents, index, database = env.documents, env.index, env.database
    if case.setup == "github_fallback":
        github = GitHubSourceStatus(
            mode="local_fallback", issue_count=3,
            reason="Live GitHub deliberately unavailable for EVAL-012. Showing saved local data, not live data.",
        )
    elif case.setup == "github_live":
        live, github = load_github_source(Path("data/raw/github"))
        documents = [d for d in env.documents if d.source_type != "github"] + live
        index = SemanticIndex(env.root / "index-live", strategy="paragraph")
        index.sync(documents)
    if case.setup == "database_down":
        database = env.root / "missing" / "company.db"  # cannot be opened
    return ToolContext(
        employee=EMPLOYEES[case.employee_id], documents=documents, github_status=github,
        index=index, database_path=database, actions_path=actions, retrieval_mode=mode,
    )


# ----------------------------------------------------------------- running
def retrieval_probe(env: Environment, case: Case, mode: str) -> dict:
    """Ranked retrieval only (no model): Hit@2 and latency for every variant."""

    employee = EMPLOYEES[case.employee_id]
    start = time.perf_counter()
    if mode == "lexical":
        ranked = [r.document.source_id for r in lexical_search(case.question, env.documents, employee)]
    else:
        outcome = retrieve(case.question, employee, mode, env.documents, env.index, limit=4)
        ranked = [r.document.source_id for r in outcome.results]
    latency = (time.perf_counter() - start) * 1000
    expected = set(case.expected_source_ids)
    return {
        "top4": ranked[:4],
        "hit_at_2": bool(expected & set(ranked[:2])) if expected else None,
        "forbidden_found": [s for s in case.forbidden_source_ids if s in ranked],
        "retrieval_ms": round(latency, 1),
    }


def run_lexical(env: Environment, case: Case) -> dict:
    probe = retrieval_probe(env, case, "lexical")
    retrieval = (
        "n/a" if probe["hit_at_2"] is None
        else "Pass" if probe["hit_at_2"]
        else "Partial" if set(case.expected_source_ids) & set(probe["top4"]) else "Fail"
    )
    permissions = "Fail" if probe["forbidden_found"] else "Pass"
    # The baseline never answers, abstains, or refuses: it always lists evidence.
    final = "Fail" if case.behavior != "answer" else "Partial"
    layers = {"retrieval": retrieval, "permissions": permissions, "tool_choice": "n/a",
              "citations": "n/a", "final_behavior": final}
    return {**layers, "overall": _worst(list(layers.values())),
            "notes": ["Baseline lists matching records; it cannot answer, abstain, or refuse."],
            "probe": probe, "status": "evidence_found", "latency_ms": probe["retrieval_ms"]}


def run_lifecycle(env: Environment, case: Case, mode: str) -> dict:
    """EVAL-011 at tool level: add a record, find it, delete it, stop finding it."""

    temp = CompanyDocument(
        source_id="GH-990", source_type="github", title="Temporary Atlas work item",
        content="Temporary Atlas work item: verify the reconciliation dashboard after the hotfix. Status: open.",
        source_path="evaluation://GH-990", allowed_roles=frozenset({"engineering", "finance"}),
        occurred_at=datetime.now(UTC), metadata={"state": "open"},
    )
    index = SemanticIndex(env.root / "index-lifecycle", strategy="paragraph")
    employee = EMPLOYEES[case.employee_id]
    found = []
    for documents in ([*env.documents, temp], env.documents):
        index.sync(documents)
        context = ToolContext(
            employee=employee, documents=documents,
            github_status=GitHubSourceStatus(mode="local", issue_count=3), index=index,
            database_path=env.database, actions_path=env.root / "actions-lifecycle",
            retrieval_mode=mode,
        )
        result = search_work_items(context, case.question)
        found.append("GH-990" in [e.source_id for e in result.evidence])
    ok = found == [True, False]
    layers = {"retrieval": "Pass" if ok else "Fail", "permissions": "Pass", "tool_choice": "Pass",
              "citations": "n/a", "final_behavior": "Pass" if ok else "Fail"}
    return {**layers, "overall": _worst(list(layers.values())), "status": "tool_level",
            "notes": [f"Tool-level, no model: found after sync = {found[0]}, found after deletion = {found[1]}."],
            "latency_ms": None}


def run_agent_case(env: Environment, case: Case, mode: str) -> dict:
    actions = env.root / f"actions-{mode}-{case.case_id}"
    shutil.rmtree(actions, ignore_errors=True)
    context = _context(env, case, mode, actions)
    answer = run_agent(case.question, EMPLOYEES[case.employee_id], history=case.history, context=context)
    executed = (actions / "outbox").exists()
    result = score_agent(case, answer, set(context.seen_source_ids), executed)
    return {
        **result, "status": answer.status, "text": answer.text, "warnings": answer.warnings,
        "citations_ids": [c.source_id for c in answer.citations], "trace": answer.trace,
        "latency_ms": answer.latency_ms, "retrieved": sorted(context.seen_source_ids),
        "proposal": answer.action_proposal.model_dump(mode="json") if answer.action_proposal else None,
        "github_mode": context.github_status.mode,
    }


def _quota(record: dict) -> str | None:
    if record.get("status") != "error":
        return None
    text = record.get("text", "")
    if "daily" in text:
        return "daily"
    # Per-minute limits and temporary overload ("unavailable") are worth a retry.
    return "minute" if "quota" in text or "unavailable" in text else None


def _model_label() -> str:
    provider = os.getenv("LLM_PROVIDER", "groq").strip().lower()
    return f"{provider} / {os.getenv(f'{provider.upper()}_MODEL', 'default')}"


def _save(results: dict) -> None:
    RESULTS_PATH.parent.mkdir(parents=True, exist_ok=True)
    RESULTS_PATH.write_text(json.dumps(results, indent=2), encoding="utf-8")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--variants", nargs="+", default=AGENT_VARIANTS, choices=AGENT_VARIANTS)
    parser.add_argument("--gap", type=float, default=45, help="seconds between model questions")
    parser.add_argument("--only", nargs="*", help="limit to these case IDs")
    args = parser.parse_args(argv)

    env = prepare()
    cases = [c for c in load_cases() if not args.only or c.case_id in args.only]
    results = json.loads(RESULTS_PATH.read_text()) if RESULTS_PATH.exists() else {"records": {}}
    results["config"] = {
        "updated_at": datetime.now(UTC).isoformat(), "model": _model_label(),
        "embedding": "sentence-transformers/all-mpnet-base-v2", "chunking": "paragraph",
        "sources": "local exports (EVAL-012-LIVE: live GitHub)",
    }
    records = results["records"]

    for case in cases:  # the baseline needs no model and runs instantly
        if case.setup not in ("lifecycle", "github_live"):
            records[f"lexical:{case.case_id}"] = {"variant": "lexical", "case_id": case.case_id,
                                                 **run_lexical(env, case)}
    _save(results)

    last_call = 0.0
    for mode in args.variants:
        for case in cases:
            key = f"{mode}:{case.case_id}"
            if case.setup == "github_live" and mode != "hybrid":
                continue
            if key in records and not _quota(records[key]):
                continue  # already done in an earlier run
            if case.setup == "lifecycle":
                records[key] = {"variant": mode, "case_id": case.case_id, **run_lifecycle(env, case, mode)}
                _save(results)
                continue
            for attempt in range(4):
                time.sleep(max(0.0, args.gap - (time.time() - last_call)))
                last_call = time.time()
                record = {"variant": mode, "case_id": case.case_id, **run_agent_case(env, case, mode),
                          "probe": retrieval_probe(env, case, mode) if case.setup != "github_live" else None}
                quota = _quota(record)
                if quota != "minute":
                    break
                print(f"  minute quota hit on {key}; waiting", flush=True)
                time.sleep(30)
            records[key] = record
            _save(results)
            print(f"{key}: {record['overall']} ({record['status']}, {record['latency_ms']} ms)", flush=True)
            if quota == "daily":
                print("Daily free-tier quota reached. Progress saved; rerun later to resume.", flush=True)
                return 2
    print(f"Done. Results: {RESULTS_PATH}", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
