"""Unified memory discovery foundation for Legacy."""

from dataclasses import dataclass, field
from typing import Optional, Tuple


SOURCE_TYPES = (
    "journal_entry",
    "voice_journal",
    "knowledge_entry",
    "knowledge_document",
    "knowledge_chunk",
    "structured_memory",
    "archive_asset",
)


@dataclass(frozen=True)
class SourceReference:
    source_type: str
    source_id: str

    def __post_init__(self):
        if self.source_type not in SOURCE_TYPES:
            raise ValueError("Unsupported memory source.")

        if not isinstance(self.source_id, str):
            raise ValueError("Invalid source identifier.")

        if not self.source_id.strip():
            raise ValueError("Missing source identifier.")


@dataclass(frozen=True)
class MemoryCandidate:
    reference: SourceReference
    profile_id: str
    text: str

    title: str = ""
    event_date: Optional[str] = None
    recorded_date: Optional[str] = None

    parent_document_id: Optional[str] = None
    parent_journal_id: Optional[str] = None
    source_chunk_id: Optional[str] = None

    related_sources: Tuple[SourceReference, ...] = field(
        default_factory=tuple
    )

    def __post_init__(self):
        if not isinstance(self.profile_id, str):
            raise ValueError("Invalid profile identifier.")

        if not self.profile_id.strip():
            raise ValueError("Missing profile identifier.")

        if not isinstance(self.text, str):
            raise ValueError("Invalid memory content.")


@dataclass(frozen=True)
class DiscoveryRequest:
    owner_id: str
    profile_id: str
    original_instruction: str
    scope: str
    audience: object = field(default=None, repr=False, compare=False)

    def __post_init__(self):
        for value in (
            self.owner_id,
            self.profile_id,
            self.original_instruction,
            self.scope,
        ):
            if not isinstance(value, str) or not value.strip():
                raise ValueError("Incomplete discovery request.")


@dataclass(frozen=True)
class DiscoveryMatch:
    candidate: MemoryCandidate
    relevance: str
    explanation: str

    def __post_init__(self):
        if self.relevance not in (
            "direct",
            "contextual",
            "uncertain",
            "excluded",
            "unrelated",
        ):
            raise ValueError("Invalid relevance classification.")


def unique_candidates(candidates, profile_id):
    """Remove repeated source identities within one profile."""

    seen = set()
    results = []

    for candidate in candidates:

        if candidate.profile_id != profile_id:
            raise ValueError("Cross-profile candidate detected.")

        key = (
            candidate.reference.source_type,
            candidate.reference.source_id,
        )

        if key in seen:
            continue

        seen.add(key)
        results.append(candidate)

    return tuple(results)
