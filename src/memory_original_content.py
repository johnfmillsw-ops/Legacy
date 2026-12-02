"""Resolve collected memories to authentic source content."""

from memory_reconciliation import reconcile_sources


def resolve_original_content(items, candidates):

    groups = reconcile_sources(candidates)

    by_reference = {}
    originals = {}

    for group in groups:
        primary = next(
            candidate
            for candidate in group.members
            if candidate.reference == group.primary
        )

        key = (
            primary.reference.source_type,
            primary.reference.source_id,
        )

        originals[key] = primary

        for candidate in group.members:
            by_reference[(
                candidate.reference.source_type,
                candidate.reference.source_id,
            )] = key

    results = []
    displayed = set()

    for item in items:

        reference = (
            item["source_type"],
            item["source_id"],
        )

        original_key = by_reference.get(reference)

        if original_key is None:
            continue

        original = originals[original_key]
        source_type = original.reference.source_type

        if source_type not in (
            "journal_entry",
            "voice_journal",
            "knowledge_document",
            "knowledge_entry",
            "archive_asset",
        ):
            continue

        if original_key in displayed:
            continue

        displayed.add(original_key)

        results.append({
            **item,
            "title": original.title,
            "text": original.text,
            "source_type": source_type,
            "source_id": original.reference.source_id,
            "event_date": original.event_date,
            "recorded_date": original.recorded_date,
        })

    return results
