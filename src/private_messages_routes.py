"""Authenticated text message API; uses the existing app-wide CSRF gate."""
import psycopg
from flask import Blueprint, jsonify, request, render_template
from flask_login import current_user, login_required

from private_messages_db import (
    FriendshipRequired, InvalidMessage, MessageUnavailable,
    has_unread_messages, list_conversations, mark_read, open_conversation, read_messages,
    send_message,
)

private_messages_bp = Blueprint(
    "private_messages", __name__, url_prefix="/api/messages"
)
private_messages_pages = Blueprint("private_messages_pages", __name__)


@private_messages_pages.get("/messages")
@login_required
def messages_page():
    # No profile synthesis, display cache, or model calls.
    return render_template("private_messages.html")


@private_messages_bp.get("/unread")
@login_required
def unread():
    return jsonify(success=True, unread=has_unread_messages(current_user.id))


@private_messages_bp.errorhandler(MessageUnavailable)
def unavailable(_error):
    return jsonify(success=False, error="Conversation unavailable."), 404


@private_messages_bp.errorhandler(FriendshipRequired)
def friendship_required(_error):
    return jsonify(success=False, error="An accepted friendship is required."), 403


@private_messages_bp.errorhandler(InvalidMessage)
def invalid(_error):
    return jsonify(success=False, error="Invalid message or request."), 400


@private_messages_bp.errorhandler(psycopg.Error)
def database_unavailable(_error):
    # Never serialize exception details: they may include message content.
    return jsonify(success=False, error="Messaging temporarily unavailable."), 503


def integer(value, *, required=False):
    if value is None and not required:
        return None
    if not isinstance(value, str) or len(value) > 19 or not value.isascii() or not value.isdigit():
        raise InvalidMessage()
    return int(value)


@private_messages_bp.get("/conversations")
@login_required
def inbox():
    limit = integer(request.args.get("limit", "30"), required=True)
    offset = integer(request.args.get("offset", "0"), required=True)
    return jsonify(success=True, **list_conversations(current_user.id, limit=limit, offset=offset))


@private_messages_bp.post("/conversations")
@login_required
def open_thread():
    result = open_conversation(current_user.id, request.form.get("peer_id"))
    return jsonify(success=True, conversation=result)


@private_messages_bp.get("/conversations/<conversation_id>/messages")
@login_required
def history(conversation_id):
    result = read_messages(
        current_user.id, conversation_id,
        before=integer(request.args.get("before")),
        after=integer(request.args.get("after")),
    )
    return jsonify(success=True, **result)


@private_messages_bp.post("/conversations/<conversation_id>/messages")
@login_required
def send(conversation_id):
    message, created = send_message(
        current_user.id, conversation_id,
        request.form.get("body"), request.form.get("client_token"),
    )
    return jsonify(success=True, message=message), (201 if created else 200)


@private_messages_bp.post("/conversations/<conversation_id>/read")
@login_required
def read_through(conversation_id):
    sequence = mark_read(
        current_user.id, conversation_id,
        integer(request.form.get("through"), required=True),
    )
    return jsonify(success=True, last_read_seq=sequence)
