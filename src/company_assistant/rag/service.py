"""One retrieval entry point for lexical, semantic, and hybrid modes."""

import threading
import time
from collections.abc import Iterable
from functools import lru_cache
from pathlib import Path

from pydantic import BaseModel

from company_assistant.connectors import load_all_documents
from company_assistant.models import (
    CompanyDocument,
    EmployeeContext,
    RetrievalMode,
    SearchResult,
)
from company_assistant.rag.index import SemanticIndex
from company_assistant.retrieval import lexical_search
from company_assistant.security import filter_permitted

# Reciprocal Rank Fusion constant. 60 is the value from the original RRF paper
# (Cormack et al., 2009) and is the common default; it keeps one list's top
# result from dominating the fused ranking.
RRF_K = 60
HYBRID_CANDIDATES = 10
DEFAULT_STRATEGY = "paragraph"


class RetrievalOutcome(BaseModel):
    """Results of one retrieval call, with what the UI and evaluation need."""

    mode: RetrievalMode
    results: list[SearchResult]
    latency_ms: float
    top_semantic_score: float | None = None


class CitationCheck(BaseModel):
    """Outcome of re-checking cited source IDs before an answer is shown."""

    allowed: list[str]
    removed: list[str]


def hybrid_search(
    query: str,
    employee: EmployeeContext,
    documents: list[CompanyDocument],
    index: SemanticIndex,
    limit: int = 4,
) -> tuple[list[SearchResult], float | None]:
    """Fuse lexical and semantic rankings with Reciprocal Rank Fusion.

    Each record scores ``1 / (RRF_K + rank)`` in every list it appears in, and
    the scores are summed. A record ranked well by both methods wins; ranks are
    used instead of raw scores because the two methods' scores are not
    comparable. Both inputs are already permission-filtered.
    """

    lexical = lexical_search(query, documents, employee, limit=HYBRID_CANDIDATES)
    semantic = index.search(query, employee, documents, limit=HYBRID_CANDIDATES)

    fused: dict[str, float] = {}
    by_id: dict[str, CompanyDocument] = {}
    for ranking in (lexical, semantic):
        for rank, result in enumerate(ranking, start=1):
            source_id = result.document.source_id
            fused[source_id] = fused.get(source_id, 0.0) + 1.0 / (RRF_K + rank)
            by_id[source_id] = result.document

    results = [
        SearchResult(document=by_id[source_id], score=score)
        for source_id, score in fused.items()
    ]
    results.sort(key=lambda result: result.score, reverse=True)
    top_semantic = semantic[0].score if semantic else None
    return results[:limit], top_semantic


def demote_archived(results: list[SearchResult]) -> list[SearchResult]:
    """Rank archived records below current ones, keeping both in the results.

    Archived records stay retrievable so the assistant can say "the old rule
    was X", but they can no longer outrank the current version.
    """

    return sorted(
        results, key=lambda result: result.document.metadata.get("status") == "archived"
    )


def retrieve(
    query: str,
    employee: EmployeeContext,
    mode: RetrievalMode = "hybrid",
    documents: list[CompanyDocument] | None = None,
    index: SemanticIndex | None = None,
    limit: int = 4,
    archived_last: bool = True,
) -> RetrievalOutcome:
    """Search permitted company records with the selected mode.

    The product default (hybrid, paragraph chunks, archived last) was chosen
    from the retrieval comparison; see DECISIONS.md.
    """

    documents = documents if documents is not None else load_all_documents()
    start = time.perf_counter()
    top_semantic: float | None = None

    if mode == "lexical":
        results = lexical_search(query, documents, employee, limit=limit)
    else:
        index = index or get_default_index(documents)
        if mode == "semantic":
            results = index.search(query, employee, documents, limit=limit)
            top_semantic = results[0].score if results else None
        else:
            results, top_semantic = hybrid_search(
                query, employee, documents, index, limit=limit
            )
    if archived_last:
        results = demote_archived(results)

    return RetrievalOutcome(
        mode=mode,
        results=results,
        latency_ms=round((time.perf_counter() - start) * 1000, 1),
        top_semantic_score=top_semantic,
    )


def recheck_citations(
    source_ids: Iterable[str],
    employee: EmployeeContext,
    documents: list[CompanyDocument],
) -> CitationCheck:
    """Keep only cited IDs that exist and are permitted for this employee.

    Run this on every answer before it is shown, so a citation to a deleted,
    unknown, or forbidden record can never reach the user.
    """

    permitted = {doc.source_id for doc in filter_permitted(documents, employee)}
    allowed: list[str] = []
    removed: list[str] = []
    for source_id in source_ids:
        (allowed if source_id in permitted else removed).append(source_id)
    return CitationCheck(allowed=allowed, removed=removed)


_index_lock = threading.Lock()


@lru_cache(maxsize=1)
def _default_index(path: str) -> SemanticIndex:
    return SemanticIndex(Path(path), strategy=DEFAULT_STRATEGY)


def get_default_index(
    documents: list[CompanyDocument] | None = None,
    path: Path = Path("data/index"),
) -> SemanticIndex:
    """Return the shared on-disk index, synchronizing it with the sources."""

    with _index_lock:  # one thread at a time creates and synchronizes the index
        index = _default_index(str(path))
        index.sync(documents if documents is not None else load_all_documents())
    return index
