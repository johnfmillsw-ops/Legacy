"""Shared-source context batching for Legacy."""

import json

from dataclasses import dataclass
from typing import Tuple

from memory_semantics import (
    EvaluationItem,
    estimate_tokens,
    serialize_item,
    split_text,
)


@dataclass(frozen=True)
class SharedContextBatch:
    items: Tuple[EvaluationItem, ...]
    contexts: dict
    estimated_tokens: int


def build_shared_context_batches(
    candidates,
    byte_budget=96000,
    max_items=120,
    segment_budget=8000,
):
    """
    Deduplicate supporting passages inside each batch.

    Every evaluation item retains its original source
    identity. Context is provided once per batch and
    referenced by source_chunk_id.
    """

    if byte_budget <= 0 or max_items <= 0:
        raise ValueError("Invalid batch limits.")

    candidates = tuple(candidates)

    chunks = {
        item.reference.source_id: item
        for item in candidates
        if item.reference.source_type == "knowledge_chunk"
    }

    batches = []
    current_items = []
    current_contexts = {}
    current_size = 0
    identifier = 0

    def flush():
        nonlocal current_items
        nonlocal current_contexts
        nonlocal current_size

        if current_items:
            batches.append(
                SharedContextBatch(
                    items=tuple(current_items),
                    contexts=dict(current_contexts),
                    estimated_tokens=current_size,
                )
            )

        current_items = []
        current_contexts = {}
        current_size = 0

    for candidate in candidates:

        segments = split_text(
            candidate.text,
            segment_budget,
        )

        for index, segment in enumerate(segments):

            identifier += 1

            context_id = None
            context_text = None

            if (
                candidate.reference.source_type
                == "structured_memory"
                and candidate.source_chunk_id in chunks
            ):

                chunk = chunks[
                    candidate.source_chunk_id
                ]

                if (
                    chunk.profile_id == candidate.profile_id
                    and chunk.parent_document_id
                    == candidate.parent_document_id
                ):
                    context_id = candidate.source_chunk_id
                    context_text = chunk.text

            item = EvaluationItem(
                identifier=str(identifier),
                candidate=candidate,
                segment_index=index,
                segment_count=len(segments),
                text=segment,
            )

            item_payload = serialize_item(item)

            if context_id:
                item_payload["context_id"] = context_id

            item_bytes = estimate_tokens(
                json.dumps(
                    item_payload,
                    ensure_ascii=False,
                )
            ) + 32

            context_bytes = 0

            if (
                context_id
                and context_id not in current_contexts
            ):
                context_bytes = estimate_tokens(
                    json.dumps(
                        {context_id: context_text},
                        ensure_ascii=False,
                    )
                )

            if current_items and (
                len(current_items) >= max_items
                or current_size
                + item_bytes
                + context_bytes > byte_budget
            ):
                flush()

                if context_id:
                    context_bytes = estimate_tokens(
                        json.dumps(
                            {context_id: context_text},
                            ensure_ascii=False,
                        )
                    )

            if (
                item_bytes + context_bytes
                > byte_budget
            ):
                raise ValueError(
                    "Evaluation item exceeds batch budget."
                )

            current_items.append(item)
            current_size += item_bytes

            if context_id:
                if context_id not in current_contexts:
                    current_contexts[context_id] = context_text
                    current_size += context_bytes

    flush()

    return tuple(batches)


def serialize_shared_batch(batch, scope):

    items = []

    for item in batch.items:

        payload = serialize_item(item)

        context_id = item.candidate.source_chunk_id

        if (
            item.candidate.reference.source_type
            == "structured_memory"
            and context_id in batch.contexts
        ):
            payload["context_id"] = context_id

        items.append(payload)

    return {
        "instruction": scope,
        "contexts": batch.contexts,
        "items": items,
    }
