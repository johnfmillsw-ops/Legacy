"""Convert Legacy's semantic intelligence into organization plans."""

from dataclasses import dataclass
from typing import Tuple

from memory_discovery import SourceReference


@dataclass(frozen=True)
class SelectedMemory:
    reference: SourceReference
    title: str
    text: str
    relevance: str
    explanation: str
    segment_index: int
    segment_count: int
    event_date: str = None
    parent_document_id: str = None
    parent_journal_id: str = None


@dataclass(frozen=True)
class OrganizationResult:
    instruction: str
    scope: str
    destinations: tuple
    selected: Tuple[SelectedMemory, ...]
    uncertain: Tuple[SelectedMemory, ...]
    evaluated_items: int
    elapsed_seconds: float


def build_organization_result(plan, batches, evaluation):

    batches = tuple(batches)

    expected = {
        item.identifier: item
        for batch in batches
        for item in batch.items
    }

    if len(expected) != sum(
        len(batch.items) for batch in batches
    ):
        raise ValueError("Duplicate evaluation identifiers.")

    selected = []
    uncertain = []
    processed = set()

    for batch_result in evaluation.batches:

        batch = batches[batch_result.batch_index]

        batch_items = {
            item.identifier: item
            for item in batch.items
        }

        for classification in batch_result.classifications:

            identifier = classification["id"]

            if identifier not in batch_items:
                raise ValueError("Unknown evaluation item.")

            if identifier in processed:
                raise ValueError("Duplicate evaluation result.")

            processed.add(identifier)

            item = batch_items[identifier]
            candidate = item.candidate

            relevance = classification["relevance"]

            if relevance not in (
                "direct",
                "contextual",
                "uncertain",
            ):
                continue

            memory = SelectedMemory(
                reference=candidate.reference,
                title=candidate.title,
                text=item.text,
                relevance=relevance,
                explanation=classification["explanation"],
                segment_index=item.segment_index,
                segment_count=item.segment_count,
                event_date=candidate.event_date,
                parent_document_id=candidate.parent_document_id,
                parent_journal_id=candidate.parent_journal_id,
            )

            if relevance == "uncertain":
                uncertain.append(memory)
            else:
                selected.append(memory)

    if processed != set(expected):
        raise ValueError("Incomplete memory evaluation.")

    return OrganizationResult(
        instruction=plan.original_instruction,
        scope=plan.scope,
        destinations=plan.destinations,
        selected=tuple(selected),
        uncertain=tuple(uncertain),
        evaluated_items=len(processed),
        elapsed_seconds=evaluation.elapsed_seconds,
    )



def retrieve_organization_candidates(cursor, request, plan):

    from memory_sources import load_initial_candidates

    if request.scope != plan.scope:
        raise ValueError("Organization scope mismatch.")

    return tuple(
        load_initial_candidates(cursor, request)
    )


def evaluate_organization_candidates(
    candidates,
    request,
    plan,
    max_workers=4,
):

    from memory_shared_context import build_shared_context_batches
    from memory_semantic_llm import evaluate_semantic_batches

    if request.scope != plan.scope:
        raise ValueError("Organization scope mismatch.")

    batches = build_shared_context_batches(
        candidates,
        byte_budget=96000,
        max_items=120,
    )

    evaluation = evaluate_semantic_batches(
        batches,
        plan.scope,
        max_workers=max_workers,
    )

    return build_organization_result(
        plan,
        batches,
        evaluation,
    )


def organize_memories(cursor, request, plan, max_workers=4):

    candidates = retrieve_organization_candidates(
        cursor,
        request,
        plan,
    )

    return evaluate_organization_candidates(
        candidates,
        request,
        plan,
        max_workers=max_workers,
    )
