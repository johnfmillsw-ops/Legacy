from flask import Blueprint, jsonify, request
from flask_login import login_required, current_user

from friends_db import (
    send_friend_request,
    update_friendship,
    list_friendships,
)


friends_bp = Blueprint(
    "friends",
    __name__,
    url_prefix="/api/friends",
)


# --------------------------------------------------
# Friends and pending requests
# --------------------------------------------------

@friends_bp.get("/")
@login_required
def get_friends():

    category = request.args.get("category", "friends")

    if category not in ("friends", "incoming", "outgoing"):
        return jsonify({
            "success": False,
            "error": "Invalid category."
        }), 400

    try:
        limit = int(request.args.get("limit", 25))
        offset = int(request.args.get("offset", 0))

        if limit < 1 or limit > 50:
            raise ValueError()

        if offset < 0 or offset > 1000000:
            raise ValueError()

    except (ValueError, TypeError):
        return jsonify({
            "success": False,
            "error": "Invalid pagination parameters."
        }), 400

    result = list_friendships(
        current_user.id,
        category=category,
        limit=limit,
        offset=offset,
    )

    return jsonify({
        "success": True,
        **result,
    })


# --------------------------------------------------
# Send friend request
# --------------------------------------------------

@friends_bp.post("/request")
@login_required
def create_friend_request():

    email = request.form.get("email", "").strip().lower()

    if not email or "@" not in email or len(email) > 254:
        return jsonify({
            "success": False,
            "error": "Enter a valid email address."
        }), 400

    result = send_friend_request(
        current_user.id,
        email,
    )

    return jsonify(result), (
        201 if result["success"] else 400
    )


# --------------------------------------------------
# Accept, decline, cancel or remove
# --------------------------------------------------

@friends_bp.post("/respond")
@login_required
def respond_to_friendship():

    friendship_id = request.form.get(
        "friendship_id", ""
    ).strip()

    action = request.form.get(
        "action", ""
    ).strip().lower()

    if not friendship_id or len(friendship_id) > 64:
        return jsonify({
            "success": False,
            "error": "Invalid friendship identifier."
        }), 400

    if action not in (
        "accept", "decline", "cancel", "remove"
    ):
        return jsonify({
            "success": False,
            "error": "Invalid action."
        }), 400

    result = update_friendship(
        current_user.id,
        friendship_id,
        action,
    )

    return jsonify(result), (
        200 if result["success"] else 400
    )
