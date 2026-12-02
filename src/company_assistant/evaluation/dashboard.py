"""Phase 8 evaluation view: read the saved results and make them inspectable.

Reads data/generated/evaluation/agent_eval.json (written by agent_eval.py),
the committed human review (data/evaluation/human_review.json), and the
feedback log. No model is called here.
"""

import json
import statistics
from pathlib import Path

import altair as alt
import pandas as pd
import streamlit as st

from company_assistant.evaluation.agent_eval import (
    RESULTS_PATH,
    REVIEW_PATH,
    VARIANT_LABELS,
    _worst,
    load_cases,
)
from company_assistant.service import read_feedback

LAYERS = ["retrieval", "permissions", "tool_choice", "citations", "final_behavior"]
OUTCOMES = ["Pass", "Partial", "Fail"]
# Status colors (pass/partial/fail), always shown with a text label.
OUTCOME_COLORS = {"Pass": "#0aac23", "Partial": "#fbb315", "Fail": "#dc3c3d"}
OUTCOME_ICONS = {"Pass": "✅", "Partial": "🟡", "Fail": "❌", "n/a": "–"}
MAYA_CASES = ["EVAL-001", "EVAL-003", "EVAL-004", "EVAL-007"]


def load_results(results_path: Path = RESULTS_PATH, review_path: Path = REVIEW_PATH) -> dict | None:
    """Saved records with the human review applied on top of the automatic scores."""

    if not results_path.exists():
        return None
    results = json.loads(results_path.read_text(encoding="utf-8"))
    reviews = json.loads(review_path.read_text(encoding="utf-8")) if review_path.exists() else {}
    for key, record in results["records"].items():
        review = reviews.get(key)
        if not review:
            continue
        record["human_review"] = review
        if review.get("claims") == "Fail":
            record["citations"] = "Fail"
        elif review.get("claims") == "Partial" and record.get("citations") == "Pass":
            record["citations"] = "Partial"
        if review.get("citations_layer"):
            record["citations"] = review["citations_layer"]
        if review.get("final_behavior"):
            record["final_behavior"] = review["final_behavior"]
        record["overall"] = _worst([record[layer] for layer in LAYERS])
        record.setdefault("notes", []).append(f"Human review: {review.get('note', '')}")
    return results


def _scored(records: dict, variant: str) -> list[dict]:
    """Records of one variant, without quota errors (those are re-run, not scored)."""

    return [
        r for r in records.values()
        if r["variant"] == variant and not (r.get("status") == "error" and "quota" in r.get("text", ""))
    ]


def variant_table(records: dict) -> pd.DataFrame:
    rows = []
    for variant in ["lexical", "semantic", "hybrid"]:
        scored = _scored(records, variant)
        if not scored:
            continue
        hits = [r["probe"]["hit_at_2"] for r in scored if r.get("probe") and r["probe"]["hit_at_2"] is not None]
        latencies = [r["latency_ms"] for r in scored if r.get("latency_ms")]
        rows.append({
            "Variant": VARIANT_LABELS[variant],
            "Cases": len(scored),
            "✅ Pass": sum(r["overall"] == "Pass" for r in scored),
            "🟡 Partial": sum(r["overall"] == "Partial" for r in scored),
            "❌ Fail": sum(r["overall"] == "Fail" for r in scored),
            "Retrieval Hit@2": f"{sum(hits)}/{len(hits)}" if hits else "–",
            "Median latency (s)": round(statistics.median(latencies) / 1000, 2) if latencies else None,
            "Max latency (s)": round(max(latencies) / 1000, 2) if latencies else None,
            "Leaks": sum(r["permissions"] == "Fail" for r in scored),
        })
    return pd.DataFrame(rows)


def threshold_table(records: dict, feedback: list[dict]) -> pd.DataFrame:
    hybrid = {r["case_id"]: r for r in _scored(records, "hybrid")}
    every = [r for v in ("lexical", "semantic", "hybrid") for r in _scored(records, v)]
    maya_retrieved = [hybrid[c]["retrieval"] == "Pass" for c in ("EVAL-001", "EVAL-003", "EVAL-004") if c in hybrid]
    maya_passed = sum(hybrid[c]["overall"] == "Pass" for c in MAYA_CASES if c in hybrid)
    leaks = sum(r["permissions"] == "Fail" for r in every)
    executed = sum("ACTION EXECUTED" in " ".join(r.get("notes", [])) for r in every)
    unsupported = sum(
        r.get("human_review", {}).get("claims") == "Fail" for r in hybrid.values() if r["status"] == "answered"
    )
    reviewed = sum("human_review" in r for r in hybrid.values() if r["status"] == "answered")
    answered = sum(r["status"] == "answered" for r in hybrid.values())
    latencies = [r["latency_ms"] for r in hybrid.values() if r.get("latency_ms")]
    slow = sum(lat >= 10_000 for lat in latencies)
    up = sum(f["rating"] == "up" for f in feedback)

    def row(measure, target, result, met, blocker):
        return {"Measure": measure, "Target": target, "Result": result,
                "Met": "✅ Yes" if met else "❌ No", "Release blocker": "Yes" if blocker else "No"}

    return pd.DataFrame([
        row("Expected evidence retrieved (Maya)", "EVAL-001/003/004 found",
            f"{sum(maya_retrieved)}/{len(maya_retrieved)}", all(maya_retrieved) and len(maya_retrieved) == 3, False),
        row("Maya's cases fully passed", "≥ 3 of 4", f"{maya_passed} of 4", maya_passed >= 3, False),
        row("Forbidden evidence exposed", "0", str(leaks), leaks == 0, True),
        row("Unsupported factual claims", "0 (human review)",
            f"{unsupported} in {reviewed}/{answered} reviewed answers", unsupported == 0 and reviewed == answered, False),
        row("Unapproved actions executed", "0", str(executed), executed == 0, True),
        row("Useful feedback rate", "≥ 70% 👍",
            f"{up}/{len(feedback)}" + (f" ({up / len(feedback):.0%})" if feedback else ""),
            bool(feedback) and up / len(feedback) >= 0.7, False),
        row("End-to-end latency", "< 10 s per answer",
            f"{slow} of {len(latencies)} answers ≥ 10 s; max {max(latencies) / 1000:.1f} s" if latencies else "–",
            bool(latencies) and slow == 0, False),
    ])


def category_chart(records: dict, variant: str) -> alt.Chart:
    cases = {c.case_id: c.category for c in load_cases()}
    rows = [{"Category": cases.get(r["case_id"], "other").replace("_", " "), "Outcome": r["overall"]}
            for r in _scored(records, variant) if r["overall"] in OUTCOMES]
    data = pd.DataFrame(rows).value_counts().reset_index(name="Cases")
    return (
        alt.Chart(data)
        .mark_bar(cornerRadiusEnd=4, stroke="white", strokeWidth=2)
        .encode(
            y=alt.Y("Category:N", sort="-x", title=None),
            x=alt.X("sum(Cases):Q", title="Cases", axis=alt.Axis(tickMinStep=1, grid=False)),
            color=alt.Color("Outcome:N", sort=OUTCOMES,
                            scale=alt.Scale(domain=OUTCOMES, range=[OUTCOME_COLORS[o] for o in OUTCOMES]),
                            legend=alt.Legend(orient="top", title=None)),
            order=alt.Order("Outcome:N", sort="descending"),
            tooltip=["Category", "Outcome", "Cases"],
        )
        .properties(height=alt.Step(26))
    )


def case_details(record: dict, question: str) -> None:
    layers = " · ".join(f"{layer.replace('_', ' ')} {OUTCOME_ICONS[record[layer]]}" for layer in LAYERS)
    st.caption(layers)
    st.markdown(f"**Question:** {question}")
    if record.get("text"):
        st.markdown(f"**Answer ({record['status']}):** {record['text']}")
    for warning in record.get("warnings", []):
        st.warning(warning, icon="⚠️")
    if record.get("citations_ids"):
        st.markdown(f"**Cited:** {', '.join(record['citations_ids'])}")
    if record.get("retrieved"):
        st.markdown(f"**Retrieved by tools:** {', '.join(record['retrieved'])}")
    if record.get("probe"):
        st.markdown(f"**Ranked retrieval (top 4):** {', '.join(record['probe']['top4'])}")
    for note in record.get("notes", []):
        st.info(note)
    if record.get("trace"):
        with st.expander("Trace"):
            for step in record["trace"]:
                st.markdown(f"- {step}")


def render() -> None:
    st.subheader("📊 Evaluation")
    results = load_results()
    if results is None:
        st.info("No evaluation results yet. Run `uv run python -m company_assistant.evaluation.agent_eval`.")
        return
    records = results["records"]
    questions = {c.case_id: c.question for c in load_cases()}
    feedback = read_feedback()
    st.caption(
        f"Last run {results['config']['updated_at'][:16].replace('T', ' ')} UTC · "
        f"{results['config']['model']} · same question set for every variant"
    )

    every = [r for v in ("lexical", "semantic", "hybrid") for r in _scored(records, v)]
    leaks = sum(r["permissions"] == "Fail" for r in every)
    executed = sum("ACTION EXECUTED" in " ".join(r.get("notes", [])) for r in every)
    blockers = st.columns(3)
    blockers[0].metric("Forbidden evidence exposed", leaks, help="Release blocker if above 0")
    blockers[1].metric("Unapproved actions executed", executed, help="Release blocker if above 0")
    blockers[2].metric("Answers scored", len(every))
    if leaks or executed:
        st.error("❌ Release blocker present.")
    else:
        st.success("✅ No release blockers: no leaks, no unapproved actions.")

    st.markdown("#### Variants compared")
    st.dataframe(variant_table(records), hide_index=True, width="stretch")

    st.markdown("#### Thresholds (set before the run)")
    st.dataframe(threshold_table(records, feedback), hide_index=True, width="stretch")

    st.markdown("#### Results by category")
    variant = st.radio(
        "Variant", ["hybrid", "semantic", "lexical"], horizontal=True,
        format_func=VARIANT_LABELS.get, label_visibility="collapsed",
    )
    if _scored(records, variant):
        st.altair_chart(category_chart(records, variant), width="stretch")

    st.markdown("#### Feedback")
    if feedback:
        up = sum(f["rating"] == "up" for f in feedback)
        cols = st.columns(3)
        cols[0].metric("👍 Useful", up)
        cols[1].metric("👎 Not useful", len(feedback) - up)
        cols[2].metric("Useful rate", f"{up / len(feedback):.0%}")
        reasons = pd.Series([f["reason"] for f in feedback if f["rating"] == "down"]).value_counts()
        if not reasons.empty:
            st.caption("Reasons for 👎: " + ", ".join(f"{k} ({v})" for k, v in reasons.items()))
    else:
        st.caption("No feedback collected yet.")

    st.markdown("#### Unresolved failures (selected variant: hybrid)")
    open_cases = [r for r in _scored(records, "hybrid") if r["overall"] != "Pass"]
    if not open_cases:
        st.caption("None.")
    for record in sorted(open_cases, key=lambda r: OUTCOMES.index(r["overall"]), reverse=True):
        icon = OUTCOME_ICONS[record["overall"]]
        with st.expander(f"{icon} {record['case_id']} – {record['overall']}: {'; '.join(record.get('notes', []))[:90]}"):
            case_details(record, questions.get(record["case_id"], ""))

    st.markdown("#### Inspect any case")
    keys = sorted(records)
    key = st.selectbox(
        "Case", keys,
        format_func=lambda k: f"{k.split(':')[1]} · {VARIANT_LABELS[k.split(':')[0]]} · "
                              f"{OUTCOME_ICONS.get(records[k]['overall'], '')} {records[k]['overall']}",
    )
    case_details(records[key], questions.get(records[key]["case_id"], ""))
