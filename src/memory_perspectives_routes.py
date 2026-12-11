"""HTTP endpoints for independent memory perspectives."""

from datetime import date, datetime

from flask import (
    Blueprint,
    jsonify,
    request,
    session,
)

from flask_login import (
    current_user,
    login_required,
)

from database import get_profile

from shared_memory_sources import SOURCE_QUERIES

from memory_perspectives_db import (
    add_memory_perspective,
    update_memory_perspective,
    delete_memory_perspective,
    list_memory_perspectives,
    list_shared_memory_perspectives,
)


memory_perspectives_bp = Blueprint(
    "memory_perspectives",
    __name__,
    url_prefix="/api/memory-perspectives",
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


def valid_identifier(value):
    return (
        isinstance(value, str)
        and 0 < len(value) <= 64
    )


def pagination():
    try:
        limit = int(request.args.get("limit", 25))
        offset = int(request.args.get("offset", 0))
    except (TypeError, ValueError):
        raise ValueError("Invalid pagination.")

    if not 1 <= limit <= 50:
        raise ValueError("Invalid page size.")

    if not 0 <= offset <= 1000000:
        raise ValueError("Invalid page offset.")

    return limit, offset


def active_owned_profile():
    profile_id = session.get("profile_id")

    if not profile_id:
        return None

    return get_profile(
        profile_id,
        current_user.id,
    )


@memory_perspectives_bp.route(
    "/source/<source_type>/<source_id>",
    methods=["GET"],
)
@login_required
def get_owner_perspectives(
    source_type,
    source_id,
):
    """Read perspectives on an owned memory."""

    if (
        source_type not in SOURCE_QUERIES
        or not valid_identifier(source_id)
    ):
        return error_response("Invalid memory source.")

    profile = active_owned_profile()

    if profile is None:
        return error_response(
            "Active profile unavailable.",
            403,
        )

    try:
        limit, offset = pagination()

        page = list_memory_perspectives(
            viewer_id=current_user.id,
            owner_id=current_user.id,
            profile_id=profile["id"],
            source_type=source_type,
            source_id=source_id,
            limit=limit,
            offset=offset,
        )

    except ValueError as error:
        return error_response(str(error))

    except PermissionError:
        return error_response(
            "Memory unavailable.",
            404,
        )

    return jsonify(
        success=True,
        **serialize_page(page),
    )


@memory_perspectives_bp.route(
    "/shared/<friend_id>/<share_id>",
    methods=["GET"],
)
@login_required
def get_recipient_perspectives(
    friend_id,
    share_id,
):
    """Read perspectives on an authorized shared memory."""

    if not (
        valid_identifier(friend_id)
        and valid_identifier(share_id)
    ):
        return error_response("Invalid memory reference.")

    try:
        limit, offset = pagination()

        page = list_shared_memory_perspectives(
            viewer_id=current_user.id,
            friend_id=friend_id,
            share_id=share_id,
            limit=limit,
            offset=offset,
        )

    except ValueError as error:
        return error_response(str(error))

    except PermissionError:
        return error_response(
            "Shared memory unavailable.",
            404,
        )

    return jsonify(
        success=True,
        **serialize_page(page),
    )


@memory_perspectives_bp.route(
    "/shared/<share_id>/add",
    methods=["POST"],
)
@login_required
def create_perspective(share_id):
    """Contribute a perspective to a shared memory."""

    if not valid_identifier(share_id):
        return error_response("Invalid memory reference.")

    content = request.form.get("content", "")

    try:
        perspective = add_memory_perspective(
            author_id=current_user.id,
            share_id=share_id,
            content=content,
        )

    except ValueError as error:
        return error_response(str(error))

    except PermissionError:
        return error_response(
            "Shared memory unavailable.",
            404,
        )

    return jsonify(
        success=True,
        perspective=serialize_record(perspective),
    ), 201


@memory_perspectives_bp.route(
    "/<perspective_id>/edit",
    methods=["POST"],
)
@login_required
def edit_perspective(perspective_id):
    """Revise the authenticated contributor's own words."""

    if not valid_identifier(perspective_id):
        return error_response("Invalid perspective.")

    content = request.form.get("content", "")

    try:
        perspective = update_memory_perspective(
            author_id=current_user.id,
            perspective_id=perspective_id,
            content=content,
        )

    except ValueError as error:
        return error_response(str(error))

    if perspective is None:
        return error_response(
            "Perspective unavailable.",
            404,
        )

    return jsonify(
        success=True,
        perspective=serialize_record(perspective),
    )


@memory_perspectives_bp.route(
    "/<perspective_id>/delete",
    methods=["POST"],
)
@login_required
def remove_perspective(perspective_id):
    """Remove the authenticated contributor's own words."""

    if not valid_identifier(perspective_id):
        return error_response("Invalid perspective.")

    removed = delete_memory_perspective(
        author_id=current_user.id,
        perspective_id=perspective_id,
    )

    if not removed:
        return error_response(
            "Perspective unavailable.",
            404,
        )

    return jsonify(
        success=True,
        removed=True,
    )


@memory_perspectives_bp.after_request
def prevent_perspective_caching(response):
    response.headers["Cache-Control"] = "private, no-store"
    return response
