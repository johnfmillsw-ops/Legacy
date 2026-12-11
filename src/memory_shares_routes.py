"""API endpoints for individual memory sharing."""

from datetime import date, datetime

from flask import Blueprint, jsonify, request, session
from flask_login import current_user, login_required

from database import get_profile

from shared_memory_sources import SOURCE_QUERIES

from memory_shares_db import (
    share_memory,
    revoke_memory_share,
    list_memory_recipients,
    list_shared_memories,
    get_shared_memory,
)


memory_shares_bp = Blueprint(
    "memory_shares",
    __name__,
    url_prefix="/api/memory-shares",
)


def error_response(message, status=400):
    return jsonify(
        success=False,
        error=message,
    ), status


def serialize_record(record):

    return {
        key: (
            value.isoformat()
            if isinstance(value, (datetime, date))
            else value
        )
        for key, value in record.items()
    }


def serialize_page(page):

    return {
        **page,
        "items": [
            serialize_record(item)
            for item in page["items"]
        ],
    }


def active_owned_profile():

    profile_id = session.get("profile_id")

    if not profile_id:
        return None

    return get_profile(
        profile_id,
        current_user.id,
    )


def pagination():

    limit = int(request.args.get("limit", 25))
    offset = int(request.args.get("offset", 0))

    if not 1 <= limit <= 50:
        raise ValueError("Invalid page size.")

    if not 0 <= offset <= 1000000:
        raise ValueError("Invalid page offset.")

    return limit, offset


def valid_identifier(value):

    return bool(value) and len(value) <= 64


@memory_shares_bp.route(
    "/source/<source_type>/<source_id>",
    methods=["GET", "POST"],
)
@login_required
def manage_source_sharing(source_type, source_id):

    profile = active_owned_profile()

    if profile is None:
        return error_response(
            "Profile unavailable.", 403
        )

    if source_type not in SOURCE_QUERIES:
        return error_response(
            "Unsupported memory type."
        )

    if not valid_identifier(source_id):
        return error_response(
            "Invalid memory identifier."
        )

    owner_id = current_user.id
    profile_id = profile["id"]

    try:

        if request.method == "GET":

            limit, offset = pagination()

            page = list_memory_recipients(
                owner_id,
                profile_id,
                source_type,
                source_id,
                limit,
                offset,
            )

            return jsonify(
                success=True,
                **serialize_page(page),
            )

        recipient_id = request.form.get(
            "recipient_id", ""
        ).strip()

        if not valid_identifier(recipient_id):
            return error_response(
                "Invalid recipient."
            )

        result = share_memory(
            owner_id,
            profile_id,
            source_type,
            source_id,
            recipient_id,
        )

        return jsonify(
            success=True,
            share=serialize_record(result),
        )

    except ValueError as exc:
        return error_response(str(exc))

    except PermissionError:
        return error_response(
            "Memory sharing unavailable.", 403
        )


@memory_shares_bp.post("/<share_id>/revoke")
@login_required
def revoke_share(share_id):

    profile = active_owned_profile()

    if profile is None:
        return error_response(
            "Profile unavailable.", 403
        )

    if not valid_identifier(share_id):
        return error_response(
            "Invalid sharing identifier."
        )

    removed = revoke_memory_share(
        current_user.id,
        profile["id"],
        share_id,
    )

    if not removed:
        return error_response(
            "Share not found.", 404
        )

    return jsonify(
        success=True,
        removed=True,
    )


@memory_shares_bp.get("/shared/<friend_id>")
@login_required
def shared_memory_library(friend_id):

    if not valid_identifier(friend_id):
        return error_response(
            "Invalid friend identifier."
        )

    try:

        limit, offset = pagination()

        page = list_shared_memories(
            current_user.id,
            friend_id,
            limit,
            offset,
        )

        return jsonify(
            success=True,
            **serialize_page(page),
        )

    except ValueError as exc:
        return error_response(str(exc))


@memory_shares_bp.get(
    "/shared/<friend_id>/<share_id>"
)
@login_required
def shared_memory_detail(friend_id, share_id):

    if not (
        valid_identifier(friend_id)
        and valid_identifier(share_id)
    ):
        return error_response(
            "Invalid memory identifier."
        )

    memory = get_shared_memory(
        current_user.id,
        friend_id,
        share_id,
    )

    if memory is None:
        return error_response(
            "Memory not found.", 404
        )

    return jsonify(
        success=True,
        memory=serialize_record(memory),
    )


@memory_shares_bp.after_request
def prevent_shared_memory_caching(response):

    response.headers["Cache-Control"] = (
        "private, no-store"
    )

    return response
