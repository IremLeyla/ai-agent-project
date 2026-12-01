"""Compare lexical, semantic, and hybrid retrieval on the same questions.

    uv run python -m company_assistant.evaluation.retrieval_comparison

Writes ``data/evaluation/results/retrieval_comparison.json`` and prints a
summary. No language model is called.
"""

import json
import statistics
from pathlib import Path

from pydantic import BaseModel, Field

from company_assistant.api import EMPLOYEES
from company_assistant.connectors import load_all_documents
from company_assistant.evaluation.cases import load_evaluation_cases
from company_assistant.models import CompanyDocument, RetrievalMode
from company_assistant.rag.chunking import ChunkStrategy
from company_assistant.rag.index import SemanticIndex
from company_assistant.rag.service import retrieve
from company_assistant.security import filter_permitted

RESULTS_PATH = Path("data/evaluation/results/retrieval_comparison.json")
PRODUCT_CASES_PATH = Path("data/evaluation/product_cases.json")
TOP_K = 4
HIT_AT = 2

# Supplied cases whose expected evidence does not come from the text index.
NOT_A_RETRIEVAL_CASE = {
    "EVAL-004": "Answered by the support-case database tool (DB-CASE-481).",
    "EVAL-008": "Tests a database failure, not retrieval.",
    "EVAL-010": "Tests action approval; retrieval only supplies context.",
    "EVAL-011": "Needs a temporary record; covered by the index lifecycle tests.",
}
# Authority checks for supplied cases: the first source must rank above the second.
SUPPLIED_MUST_OUTRANK = {
    "EVAL-001": [["DOC-POLICY-401", "DOC-POLICY-OLD-402"]],
    "EVAL-003": [["DOC-ATLAS-403", "EMAIL-ACME-301"]],
}


class Question(BaseModel):
    case_id: str
    source: str
    kind: str = "supplied"
    employee_id: str
    query: str
    expected_source_ids: list[str]
    forbidden_source_ids: list[str]
    must_outrank: list[list[str]] = Field(default_factory=list)


class ModeResult(BaseModel):
    case_id: str
    mode: RetrievalMode
    strategy: ChunkStrategy
    archived_last: bool
    returned: list[str]
    hit_at_2: bool | None
    recall_at_4: float | None
    outrank_ok: bool | None
    leaks: list[str]
    latency_ms: float
    top_semantic_score: float | None


def load_questions() -> tuple[list[Question], dict[str, str]]:
    """Supplied cases (with follow-up history folded into the query) + product cases."""

    questions: list[Question] = []
    skipped: dict[str, str] = {}
    for case in load_evaluation_cases():
        if case.case_id in NOT_A_RETRIEVAL_CASE:
            skipped[case.case_id] = NOT_A_RETRIEVAL_CASE[case.case_id]
            continue
        history = " ".join(t.content for t in case.conversation_history if t.role == "user")
        questions.append(
            Question(
                case_id=case.case_id,
                source="supplied",
                employee_id=case.employee_id,
                query=f"{history} {case.question}".strip(),
                expected_source_ids=case.expected_source_ids,
                forbidden_source_ids=case.forbidden_source_ids,
                must_outrank=SUPPLIED_MUST_OUTRANK.get(case.case_id, []),
            )
        )
    for raw in json.loads(PRODUCT_CASES_PATH.read_text(encoding="utf-8")):
        questions.append(
            Question(
                case_id=raw["case_id"],
                source="product",
                kind=raw.get("kind", "product"),
                employee_id=raw["employee_id"],
                query=raw["question"],
                expected_source_ids=raw["expected_source_ids"],
                forbidden_source_ids=raw["forbidden_source_ids"],
                must_outrank=raw.get("must_outrank", []),
            )
        )
    return questions, skipped


def evaluate(
    question: Question,
    mode: RetrievalMode,
    strategy: ChunkStrategy,
    documents: list[CompanyDocument],
    index: SemanticIndex,
    archived_last: bool = False,
) -> ModeResult:
    employee = EMPLOYEES[question.employee_id]
    outcome = retrieve(
        question.query, employee, mode, documents, index, TOP_K, archived_last
    )
    returned = [result.document.source_id for result in outcome.results]

    permitted = {doc.source_id for doc in filter_permitted(documents, employee)}
    leaks = sorted(
        {sid for sid in returned if sid not in permitted}
        | {sid for sid in returned if sid in question.forbidden_source_ids}
    )

    expected = question.expected_source_ids
    hit = any(sid in returned[:HIT_AT] for sid in expected) if expected else None
    recall = (
        round(sum(sid in returned for sid in expected) / len(expected), 2)
        if expected
        else None
    )
    outrank_ok = None
    if question.must_outrank:
        outrank_ok = all(
            better in returned
            and (worse not in returned or returned.index(better) < returned.index(worse))
            for better, worse in question.must_outrank
        )
    return ModeResult(
        case_id=question.case_id,
        mode=mode,
        strategy=strategy,
        archived_last=archived_last,
        returned=returned,
        hit_at_2=hit,
        recall_at_4=recall,
        outrank_ok=outrank_ok,
        leaks=leaks,
        latency_ms=outcome.latency_ms,
        top_semantic_score=(
            round(outcome.top_semantic_score, 3)
            if outcome.top_semantic_score is not None
            else None
        ),
    )


def summarize(rows: list[ModeResult]) -> dict:
    hits = [row.hit_at_2 for row in rows if row.hit_at_2 is not None]
    recalls = [row.recall_at_4 for row in rows if row.recall_at_4 is not None]
    outranks = [row.outrank_ok for row in rows if row.outrank_ok is not None]
    return {
        "hit_at_2": f"{sum(hits)}/{len(hits)}",
        "mean_recall_at_4": round(statistics.mean(recalls), 2) if recalls else None,
        "authority_order_ok": f"{sum(outranks)}/{len(outranks)}",
        "leaks": sum(len(row.leaks) for row in rows),
        "median_latency_ms": round(statistics.median(r.latency_ms for r in rows), 1),
    }


def main() -> None:
    documents = load_all_documents()
    questions, skipped = load_questions()
    variants: list[tuple[RetrievalMode, ChunkStrategy, bool]] = [
        (mode, strategy, archived_last)
        for archived_last in (False, True)
        for mode, strategy in [
            ("lexical", "record"),
            ("semantic", "record"),
            ("hybrid", "record"),
            ("semantic", "paragraph"),
            ("hybrid", "paragraph"),
        ]
    ]
    indexes = {s: SemanticIndex(strategy=s) for s in ("record", "paragraph")}
    for index in indexes.values():
        index.sync(documents)
        index.search("warm-up", EMPLOYEES["maya"], documents)  # load model before timing

    rows = [
        evaluate(question, mode, strategy, documents, indexes[strategy], archived_last)
        for mode, strategy, archived_last in variants
        for question in questions
    ]
    def name(mode: str, strategy: str, archived_last: bool) -> str:
        return f"{mode}/{strategy}" + ("+archived_last" if archived_last else "")

    held_out = {q.case_id for q in questions if q.kind == "held_out"}

    def subset(variant, keep):
        return [
            r for r in rows
            if (r.mode, r.strategy, r.archived_last) == variant and keep(r.case_id)
        ]

    summary = {
        name(*v): summarize(subset(v, lambda cid: cid not in held_out)) for v in variants
    }
    held_out_summary = {
        name(*v): summarize(subset(v, lambda cid: cid in held_out)) for v in variants
    }
    RESULTS_PATH.parent.mkdir(parents=True, exist_ok=True)
    RESULTS_PATH.write_text(
        json.dumps(
            {
                "top_k": TOP_K,
                "hit_at": HIT_AT,
                "index_status": {
                    s: i.status().model_dump(mode="json") for s, i in indexes.items()
                },
                "skipped_cases": skipped,
                "summary": summary,
                "held_out_summary": held_out_summary,
                "rows": [row.model_dump() for row in rows],
            },
            indent=2,
        ),
        encoding="utf-8",
    )

    print(f"{'variant':36} {'hit@2':>7} {'recall@4':>9} {'authority':>10} {'leaks':>6} {'median ms':>10}")
    for label, values in summary.items():
        print(
            f"{label:36} {values['hit_at_2']:>7} {values['mean_recall_at_4']!s:>9} "
            f"{values['authority_order_ok']:>10} {values['leaks']:>6} {values['median_latency_ms']:>10}"
        )
    print("\nHELD-OUT questions (written after tuning, run once):")
    for label, values in held_out_summary.items():
        print(
            f"{label:36} {values['hit_at_2']:>7} {values['mean_recall_at_4']!s:>9} "
            f"{values['authority_order_ok']:>10} {values['leaks']:>6} {values['median_latency_ms']:>10}"
        )
    print(f"\nPer case (top {TOP_K}):")
    for question in questions:
        print(f"\n{question.case_id} [{question.employee_id}] {question.query[:80]}")
        print(f"   expected: {question.expected_source_ids or '-'}")
        for row in rows:
            if row.case_id == question.case_id:
                print(
                    f"   {name(row.mode, row.strategy, row.archived_last):34} hit@2={row.hit_at_2!s:5} "
                    f"auth={row.outrank_ok!s:5} top_sem={row.top_semantic_score!s:6} {row.returned}"
                )
    print(f"\nWrote {RESULTS_PATH}")


if __name__ == "__main__":
    main()
