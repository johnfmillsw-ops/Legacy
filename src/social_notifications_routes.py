"""Read-only social notifications for the authenticated account."""
import psycopg
from flask import Blueprint, jsonify, request
from flask_login import current_user, login_required
from social_notifications import read_social_notifications

social_notifications_bp = Blueprint("social_notifications", __name__, url_prefix="/api/notifications")


@social_notifications_bp.get("/social")
@login_required
def status():
    details = request.args.get("details", "0")
    if details not in ("0", "1"):
        return jsonify(success=False, error="Invalid notification request."), 400
    try:
        data = read_social_notifications(current_user.id, details=details == "1")
    except psycopg.Error:
        return jsonify(success=False, error="Notifications temporarily unavailable."), 503
    return jsonify(success=True, **data)


@social_notifications_bp.after_request
def private_response(response):
    response.headers["Cache-Control"] = "private, no-store"
    return response
