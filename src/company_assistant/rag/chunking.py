"""Split normalized records into searchable chunks with stable identifiers."""

import hashlib
from typing import Literal

from pydantic import BaseModel

from company_assistant.models import CompanyDocument

ChunkStrategy = Literal["record", "paragraph"]


class Chunk(BaseModel):
    """One searchable piece of a source record.

    The chunk ID is derived from the source ID and the chunk position, so it does
    not change when a title changes. The revision hash changes whenever the
    chunk's text or governance metadata changes, which drives upserts.
    """

    chunk_id: str
    source_id: str
    position: int
    text: str
    revision: str


def _revision(document: CompanyDocument, text: str) -> str:
    """Hash everything that should trigger a re-index when it changes."""

    fingerprint = "|".join(
        [
            text,
            document.title,
            ",".join(sorted(document.allowed_roles)),
            document.confidentiality,
            document.occurred_at.isoformat() if document.occurred_at else "",
            str(sorted(document.metadata.items())),
        ]
    )
    return hashlib.sha256(fingerprint.encode("utf-8")).hexdigest()[:16]


def _paragraphs(content: str) -> list[str]:
    parts = [part.strip() for part in content.split("\n\n")]
    return [part for part in parts if part] or [content.strip()]


def chunk_document(
    document: CompanyDocument, strategy: ChunkStrategy = "record"
) -> list[Chunk]:
    """Return the chunks for one record.

    - ``record``: one chunk per record (title + full text).
    - ``paragraph``: one chunk per paragraph, each prefixed with the title so a
      paragraph keeps its context.
    """

    if strategy == "record":
        texts = [f"{document.title}\n\n{document.content}"]
    else:
        texts = [
            f"{document.title}\n\n{paragraph}"
            for paragraph in _paragraphs(document.content)
        ]
    return [
        Chunk(
            chunk_id=f"{document.source_id}#{position}",
            source_id=document.source_id,
            position=position,
            text=text,
            revision=_revision(document, text),
        )
        for position, text in enumerate(texts)
    ]


def chunk_documents(
    documents: list[CompanyDocument], strategy: ChunkStrategy = "record"
) -> list[Chunk]:
    """Chunk every record with one strategy."""

    return [
        chunk for document in documents for chunk in chunk_document(document, strategy)
    ]
