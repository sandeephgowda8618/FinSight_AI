"""Content boundary shared with private text ingestion. PDF parsing remains disabled."""

from dataclasses import dataclass
from pathlib import PurePath
from uuid import UUID


def validate_document(
    name: str, content_type: str, content: bytes, *, byte_limit: int
) -> None:
    if not content or len(content) > byte_limit:
        raise ValueError("Document size outside policy")
    if not name or "/" in name or "\\" in name or "\x00" in name:
        raise ValueError("Invalid document name")
    kind = (PurePath(name).suffix.lower(), content_type)
    if kind == (".pdf", "application/pdf") and content.startswith(b"%PDF-"):
        return
    if kind == (".txt", "text/plain") and b"\x00" not in content:
        content.decode("utf-8")
        return
    raise ValueError("Unsupported document")


@dataclass(frozen=True)
class Evidence:
    document_id: UUID
    text: str


def evidence_messages(
    chunks: list[Evidence], permitted: frozenset[UUID]
) -> list[dict[str, str]]:
    """Only backend-authorized documents enter the untrusted content channel."""
    return [
        {"role": "user", "content": chunk.text}
        for chunk in chunks
        if chunk.document_id in permitted
    ]


@dataclass(frozen=True)
class IndexProfile:
    embedding_model: str
    dimensions: int
    chunk_size: int
    overlap: int

    def __post_init__(self):
        if (
            not self.embedding_model.strip()
            or self.dimensions < 1
            or not 0 <= self.overlap < self.chunk_size
        ):
            raise ValueError("Invalid embedding or chunk settings")

    def require_compatible(self, indexed: "IndexProfile") -> None:
        if self != indexed:
            raise ValueError("Re-indexing required before activation")
