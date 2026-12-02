"""Group related Legacy memory sources without altering originals."""

from dataclasses import dataclass
from typing import Tuple

from memory_discovery import MemoryCandidate, SourceReference


@dataclass(frozen=True)
class MemoryGroup:
    primary: SourceReference
    members: Tuple[MemoryCandidate, ...]


def reconcile_sources(candidates):
    """
    Group candidates by verified source relationships.

    A knowledge chunk belongs to its source document.
    A document belongs to its original written or voice
    journal when that relationship is explicitly known.

    Approved structured memories remain independently
    selectable within their original document group.
    """

    candidates = tuple(candidates)

    by_reference = {
        candidate.reference: candidate
        for candidate in candidates
    }

    parent = {
        reference: reference
        for reference in by_reference
    }

    def find(reference):
        while parent[reference] != reference:
            reference = parent[reference]
        return reference

    def unite(left, right):
        if left not in parent or right not in parent:
            return

        root_left = find(left)
        root_right = find(right)

        if root_left != root_right:
            parent[root_right] = root_left

    for candidate in candidates:

        reference = candidate.reference

        for related in candidate.related_sources:
            unite(reference, related)

        if candidate.parent_document_id:
            unite(
                reference,
                SourceReference(
                    "knowledge_document",
                    candidate.parent_document_id,
                ),
            )

        if (
            candidate.reference.source_type == "journal_entry"
            and candidate.parent_document_id
        ):
            unite(
                SourceReference(
                    "knowledge_document",
                    candidate.parent_document_id,
                ),
                reference,
            )

        if (
            candidate.reference.source_type == "voice_journal"
            and candidate.parent_document_id
        ):
            unite(
                SourceReference(
                    "knowledge_document",
                    candidate.parent_document_id,
                ),
                reference,
            )

    grouped = {}

    for candidate in candidates:
        root = find(candidate.reference)
        grouped.setdefault(root, []).append(candidate)

    def primary_reference(members):
        priority = {
            "journal_entry": 0,
            "voice_journal": 1,
            "knowledge_document": 2,
            "structured_memory": 3,
            "knowledge_entry": 4,
            "archive_asset": 5,
            "knowledge_chunk": 6,
        }

        return min(
            (item.reference for item in members),
            key=lambda ref: (
                priority[ref.source_type],
                ref.source_id,
            ),
        )

    results = []

    for members in grouped.values():
        results.append(
            MemoryGroup(
                primary=primary_reference(members),
                members=tuple(members),
            )
        )

    results.sort(
        key=lambda group: (
            group.primary.source_type,
            group.primary.source_id,
        )
    )

    return tuple(results)
