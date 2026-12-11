"""HTTP endpoints for independent historical tagging."""

from datetime import date, datetime

from flask import Blueprint, jsonify, request, session
from flask_login import current_user, login_required

from database import get_profile

from memory_tags_db import (
    SUPPORTED_TAG_SOURCES,
    TAG_CATEGORIES,
    TAG_TRANSITIONS,
    create_memory_tag,
    update_memory_tag,
    list_memory_tags,
    list_source_tags,
)


memory_tags_bp = Blueprint(
    "memory_tags",
    __name__,
    url_prefix="/api/memory-tags",
)


def error_response(message, status=400):
    return jsonify({
        "success": False,
        "error": message,
    }), status


def serialize_record(record):
    return {
        key: (
            value.isoformat()
            if isinstance(value, (date, datetime))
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

    return (
        max(1, min(limit, 50)),
        max(0, min(offset, 1000000)),
    )


def active_owned_profile():
    profile_id = session.get("profile_id")

    if not valid_identifier(profile_id):
        return None

    profile = get_profile(
        profile_id,
        current_user.id,
    )

    if profile is None:
        return None

    return profile_id


@memory_tags_bp.after_request
def prevent_private_caching(response):
    response.headers["Cache-Control"] = (
        "private, no-store"
    )
    return response


@memory_tags_bp.get("/")
@login_required
def get_tags():
    category = request.args.get(
        "category",
        "incoming",
    )

    if category not in TAG_CATEGORIES:
        return error_response(
            "Unsupported tag category."
        )

    try:
        limit, offset = pagination()

        page = list_memory_tags(
            current_user.id,
            category,
            limit,
            offset,
        )

        return jsonify({
            "success": True,
            **serialize_page(page),
        })

    except ValueError as exc:
        return error_response(str(exc))


@memory_tags_bp.route(
    "/source/<source_type>/<source_id>",
    methods=["GET", "POST"],
)
@login_required
def source_tags(source_type, source_id):

    if source_type not in SUPPORTED_TAG_SOURCES:
        return error_response(
            "Unsupported tagging source."
        )

    if not valid_identifier(source_id):
        return error_response(
            "Invalid source identifier."
        )

    profile_id = active_owned_profile()

    if profile_id is None:
        return error_response(
            "Active profile unavailable.",
            403,
        )

    try:

        if request.method == "GET":

            limit, offset = pagination()

            page = list_source_tags(
                current_user.id,
                profile_id,
                source_type,
                source_id,
                limit,
                offset,
            )

            return jsonify({
                "success": True,
                **serialize_page(page),
            })

        tagged_user_id = request.form.get(
            "tagged_user_id",
            "",
        ).strip()

        if not valid_identifier(tagged_user_id):
            return error_response(
                "Invalid tagged account."
            )

        result = create_memory_tag(
            current_user.id,
            profile_id,
            source_type,
            source_id,
            tagged_user_id,
        )

        return jsonify({
            "success": True,
            "created": result["created"],
            "tag": serialize_record(result["tag"]),
        }), 201 if result["created"] else 200

    except PermissionError as exc:
        return error_response(str(exc), 403)

    except ValueError as exc:
        return error_response(str(exc))


@memory_tags_bp.post("/<tag_id>/respond")
@login_required
def respond_to_tag(tag_id):

    if not valid_identifier(tag_id):
        return error_response(
            "Invalid tag identifier."
        )

    action = request.form.get(
        "action",
        "",
    ).strip()

    if action not in TAG_TRANSITIONS:
        return error_response(
            "Unsupported tagging action."
        )

    try:

        result = update_memory_tag(
            current_user.id,
            tag_id,
            action,
        )

        return jsonify({
            "success": True,
            "tag": serialize_record(result["tag"]),
        })

    except PermissionError as exc:
        return error_response(str(exc), 403)

    except ValueError as exc:
        return error_response(str(exc), 400)


@memory_tags_bp.get("/notifications")
@login_required
def incoming_tag_notifications():
    """Return pending historical tag notification counts."""

    from memory_tags_db import get_incoming_tag_counts

    counts = get_incoming_tag_counts(current_user.id)

    return jsonify({
        "success": True,
        **counts,
    })
