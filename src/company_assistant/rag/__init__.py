"""Managed retrieval: chunking, semantic index, hybrid fusion, citation checks."""

from company_assistant.rag.chunking import Chunk, ChunkStrategy, chunk_documents
from company_assistant.rag.index import IndexStatus, SemanticIndex
from company_assistant.rag.service import (
    CitationCheck,
    RetrievalOutcome,
    get_default_index,
    hybrid_search,
    recheck_citations,
    retrieve,
)

__all__ = [
    "Chunk",
    "ChunkStrategy",
    "CitationCheck",
    "IndexStatus",
    "RetrievalOutcome",
    "SemanticIndex",
    "chunk_documents",
    "get_default_index",
    "hybrid_search",
    "recheck_citations",
    "retrieve",
]
