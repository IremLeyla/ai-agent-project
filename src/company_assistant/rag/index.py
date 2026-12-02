"""Permission-aware semantic index with Qdrant local mode and local embeddings."""

import atexit
import json
import os
import threading
import uuid
from collections.abc import Sequence
from datetime import UTC, datetime
from functools import lru_cache
from pathlib import Path

from pydantic import BaseModel
from qdrant_client import QdrantClient
from qdrant_client.models import (
    Distance,
    FieldCondition,
    Filter,
    MatchAny,
    MatchValue,
    PointIdsList,
    PointStruct,
    VectorParams,
)

from company_assistant.models import CompanyDocument, EmployeeContext, SearchResult
from company_assistant.rag.chunking import Chunk, ChunkStrategy, chunk_documents
from company_assistant.security import filter_permitted

DEFAULT_INDEX_PATH = Path("data/index")
DEFAULT_EMBEDDING_MODEL = "sentence-transformers/all-mpnet-base-v2"
# CPU is fast enough for this corpus and avoids GPU crashes under threads.
EMBEDDING_DEVICE = os.getenv("EMBEDDING_DEVICE", "cpu")


class IndexStatus(BaseModel):
    """Visible state of the index after the last synchronization."""

    strategy: ChunkStrategy
    embedding_model: str
    last_indexed_at: datetime
    source_count: int
    chunk_count: int
    added: int = 0
    updated: int = 0
    removed: int = 0
    full_rebuild: bool = False


class Embedder:
    """Lazy wrapper around a local Hugging Face sentence-transformers model."""

    def __init__(self, model_name: str = DEFAULT_EMBEDDING_MODEL) -> None:
        self.model_name = model_name
        self._model = None
        # One encode at a time: the agent runs tools in worker threads, and the
        # macOS GPU backend crashes on concurrent use.
        self._lock = threading.Lock()

    def _load(self):
        if self._model is None:
            from sentence_transformers import SentenceTransformer

            try:
                self._model = SentenceTransformer(
                    self.model_name, local_files_only=True, device=EMBEDDING_DEVICE
                )
            except OSError:
                # First run on a new machine: download the model once.
                self._model = SentenceTransformer(self.model_name, device=EMBEDDING_DEVICE)
        return self._model

    @property
    def dimension(self) -> int:
        model = self._load()
        getter = getattr(model, "get_embedding_dimension", None) or (
            model.get_sentence_embedding_dimension
        )
        return int(getter())

    def embed(self, texts: Sequence[str]) -> list[list[float]]:
        with self._lock:
            vectors = self._load().encode(
                list(texts), normalize_embeddings=True, show_progress_bar=False
            )
        return [vector.tolist() for vector in vectors]


@lru_cache(maxsize=4)
def get_embedder(model_name: str = DEFAULT_EMBEDDING_MODEL) -> Embedder:
    """Share one loaded model per process."""

    return Embedder(model_name)


_clients: dict[str, QdrantClient] = {}
_clients_lock = threading.Lock()


def _local_client(path: str) -> QdrantClient:
    """Qdrant local mode locks its folder, so share one client per path.

    The lock matters in Streamlit and FastAPI, where several requests run in
    parallel threads: without it, two threads could both open the folder.
    """

    with _clients_lock:
        if path not in _clients:
            Path(path).mkdir(parents=True, exist_ok=True)
            client = QdrantClient(path=path)
            atexit.register(client.close)  # close cleanly instead of during shutdown
            _clients[path] = client
        return _clients[path]


def _point_id(chunk_id: str) -> str:
    return str(uuid.uuid5(uuid.NAMESPACE_URL, chunk_id))


class SemanticIndex:
    """Semantic retrieval over permitted company records.

    Synchronization is incremental: a manifest maps every chunk ID to its
    revision hash, so only new or changed chunks are embedded and chunks whose
    source disappeared are deleted. ``rebuild`` recreates everything.
    """

    def __init__(
        self,
        path: Path = DEFAULT_INDEX_PATH,
        strategy: ChunkStrategy = "record",
        embedder: Embedder | None = None,
        client: QdrantClient | None = None,
    ) -> None:
        self.path = path
        self.strategy = strategy
        self.embedder = embedder or get_embedder()
        self.client = client or _local_client(str(path / "qdrant"))
        self.collection = f"company_{strategy}"
        self.manifest_path = path / f"manifest_{strategy}.json"

    # ------------------------------------------------------------------ status
    def _read_manifest(self) -> dict | None:
        if not self.manifest_path.exists():
            return None
        return json.loads(self.manifest_path.read_text(encoding="utf-8"))

    def status(self) -> IndexStatus | None:
        """Return the last synchronization status, or None if never indexed."""

        manifest = self._read_manifest()
        return IndexStatus.model_validate(manifest["status"]) if manifest else None

    # --------------------------------------------------------------- lifecycle
    def _ensure_collection(self) -> bool:
        """Create the collection if missing. Return True if it was created."""

        if self.client.collection_exists(self.collection):
            return False
        self.client.create_collection(
            self.collection,
            vectors_config=VectorParams(
                size=self.embedder.dimension, distance=Distance.COSINE
            ),
        )
        return True

    def sync(self, documents: list[CompanyDocument]) -> IndexStatus:
        """Bring the index in line with the current source records."""

        manifest = self._read_manifest()
        created = self._ensure_collection()
        stored: dict[str, str] = {}
        full_rebuild = created
        if manifest and not created:
            if manifest["status"]["embedding_model"] == self.embedder.model_name:
                stored = manifest["chunks"]
            else:
                return self.rebuild(documents)

        by_source = {document.source_id: document for document in documents}
        chunks = chunk_documents(documents, self.strategy)
        current = {chunk.chunk_id: chunk for chunk in chunks}

        to_upsert = [
            chunk for chunk in chunks if stored.get(chunk.chunk_id) != chunk.revision
        ]
        to_remove = [chunk_id for chunk_id in stored if chunk_id not in current]

        if to_upsert:
            vectors = self.embedder.embed([chunk.text for chunk in to_upsert])
            self.client.upsert(
                self.collection,
                points=[
                    PointStruct(
                        id=_point_id(chunk.chunk_id),
                        vector=vector,
                        payload=self._payload(chunk, by_source[chunk.source_id]),
                    )
                    for chunk, vector in zip(to_upsert, vectors, strict=True)
                ],
            )
        if to_remove:
            self.client.delete(
                self.collection,
                points_selector=PointIdsList(
                    points=[_point_id(chunk_id) for chunk_id in to_remove]
                ),
            )

        added = sum(1 for chunk in to_upsert if chunk.chunk_id not in stored)
        status = IndexStatus(
            strategy=self.strategy,
            embedding_model=self.embedder.model_name,
            last_indexed_at=datetime.now(UTC),
            source_count=len(by_source),
            chunk_count=len(current),
            added=added,
            updated=len(to_upsert) - added,
            removed=len(to_remove),
            full_rebuild=full_rebuild,
        )
        self.path.mkdir(parents=True, exist_ok=True)
        self.manifest_path.write_text(
            json.dumps(
                {
                    "status": status.model_dump(mode="json"),
                    "chunks": {cid: chunk.revision for cid, chunk in current.items()},
                },
                indent=2,
            ),
            encoding="utf-8",
        )
        return status

    def rebuild(self, documents: list[CompanyDocument]) -> IndexStatus:
        """Delete the collection and manifest, then index everything again."""

        if self.client.collection_exists(self.collection):
            self.client.delete_collection(self.collection)
        self.manifest_path.unlink(missing_ok=True)
        return self.sync(documents)

    @staticmethod
    def _payload(chunk: Chunk, document: CompanyDocument) -> dict:
        return {
            "chunk_id": chunk.chunk_id,
            "source_id": document.source_id,
            "source_type": document.source_type,
            "title": document.title,
            "source_path": document.source_path,
            "allowed_roles": sorted(document.allowed_roles),
            "confidentiality": document.confidentiality,
            "occurred_at": (
                document.occurred_at.isoformat() if document.occurred_at else None
            ),
            "status": document.metadata.get("status"),
            "revision": chunk.revision,
            "text": chunk.text,
        }

    # ------------------------------------------------------------------ search
    def search(
        self,
        query: str,
        employee: EmployeeContext,
        documents: list[CompanyDocument],
        limit: int = 4,
    ) -> list[SearchResult]:
        """Return the most similar permitted records.

        Permissions are applied twice: the candidate set is restricted inside
        Qdrant to source IDs that the current records permit for this role, and
        every hit is resolved against the current records and filtered again, so
        stale index metadata cannot expose a record.
        """

        permitted = filter_permitted(documents, employee)
        if not permitted or not query.strip():
            return []
        permitted_by_id = {document.source_id: document for document in permitted}

        response = self.client.query_points(
            self.collection,
            query=self.embedder.embed([query])[0],
            query_filter=Filter(
                must=[
                    FieldCondition(
                        key="source_id", match=MatchAny(any=list(permitted_by_id))
                    ),
                    FieldCondition(
                        key="allowed_roles", match=MatchValue(value=employee.role)
                    ),
                ]
            ),
            limit=limit * 4,
            with_payload=True,
        )

        best: dict[str, float] = {}
        for point in response.points:
            source_id = point.payload["source_id"]
            best[source_id] = max(best.get(source_id, -1.0), float(point.score))

        # Resolve against the current permitted records, never the index payload.
        resolved = [
            SearchResult(document=permitted_by_id[source_id], score=score)
            for source_id, score in best.items()
            if source_id in permitted_by_id
        ]
        resolved.sort(key=lambda result: result.score, reverse=True)
        return resolved[:limit]
