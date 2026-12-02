"""Lightweight evidence consolidation for Legacy."""

import hashlib
from dataclasses import dataclass
from typing import Tuple

from memory_discovery import MemoryCandidate, SourceReference


@dataclass(frozen=True)
class EvidenceRecord:
    candidate: MemoryCandidate
    source_references: Tuple[SourceReference, ...]


def content_fingerprint(text):
    normalized = " ".join(text.split()).casefold()

    return hashlib.sha256(
        normalized.encode("utf-8")
    ).hexdigest()


def consolidate_evidence(candidates):
    """
    Consolidate exact duplicate content within one profile.

    Keep every source reference. Never merge different
    content based on similarity alone.
    """

    candidates = tuple(candidates)

    grouped = {}
    order = []

    for candidate in candidates:

        lineage = (
            candidate.parent_document_id
            or (
                candidate.reference.source_id
                if candidate.reference.source_type
                == "knowledge_document"
                else None
            )
        )

        key = (
            candidate.profile_id,
            candidate.text,
            candidate.title,
            candidate.event_date,
            candidate.recorded_date,
            candidate.reference.source_type,
            lineage,
            candidate.parent_journal_id,
            candidate.source_chunk_id,
            candidate.related_sources,
            None if lineage else candidate.reference,
        )

        if key not in grouped:
            grouped[key] = []
            order.append(key)

        grouped[key].append(candidate)

    results = []

    for key in order:

        members = grouped[key]

        primary = min(
            members,
            key=lambda item: (
                {
                    "journal_entry": 0,
                    "voice_journal": 1,
                    "knowledge_document": 2,
                    "structured_memory": 3,
                    "knowledge_entry": 4,
                    "archive_asset": 5,
                    "knowledge_chunk": 6,
                }[item.reference.source_type],
                item.reference.source_id,
            ),
        )

        references = tuple(
            sorted(
                {
                    item.reference
                    for item in members
                },
                key=lambda ref: (
                    ref.source_type,
                    ref.source_id,
                ),
            )
        )

        results.append(
            EvidenceRecord(
                candidate=primary,
                source_references=references,
            )
        )

    return tuple(results)
