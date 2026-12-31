"""Execute Legacy's memory organization ability."""

from time import perf_counter

from memory_discovery import DiscoveryRequest
from database import database_connection

from memory_organization import (
    retrieve_organization_candidates,
    evaluate_organization_candidates,
)
from memory_collections import execute_organization
from guidance_actions import parse_action


def execute_memory_action(
    owner_id,
    profile_id,
    function_name,
    arguments,
    original_instruction,
    destination_names=None,
    *,
    audience=None,
):

    start = perf_counter()

    plan = parse_action(
        function_name,
        arguments,
        original_instruction,
    )

    request = DiscoveryRequest(
        audience=audience,
        owner_id=owner_id,
        profile_id=profile_id,
        original_instruction=original_instruction,
        scope=plan.scope,
    )

    with database_connection() as read_connection:
        with read_connection.cursor() as cursor:
            candidates = retrieve_organization_candidates(
                cursor,
                request,
                plan,
            )

    result = evaluate_organization_candidates(
        candidates,
        request,
        plan,
        max_workers=4,
    )

    with database_connection() as write_connection:
        with write_connection.transaction():
            with write_connection.cursor() as cursor:
                collections = execute_organization(
                    cursor,
                    request,
                    result,
                    destination_names=destination_names,
                )

    return {
        "status": "completed" if collections else "no_matches",
        "instruction": original_instruction,
        "scope": plan.scope,
        "evaluated_items": result.evaluated_items,
        "matched_items": len(result.selected),
        "uncertain_items": len(result.uncertain),
        "collections": list(collections),
        "evaluation_seconds": round(
            result.elapsed_seconds, 3
        ),
        "total_seconds": round(
            perf_counter() - start, 3
        ),
    }
