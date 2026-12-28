"""Authenticated shared artwork endpoints; existing application CSRF applies."""
from flask import Blueprint, Response, jsonify, request
from flask_login import current_user, login_required
from psycopg.errors import UndefinedTable

import journal_artwork as artwork
from journal_routes import authorized_profile, writing_allowed

journal_artwork_bp = Blueprint("journal_artwork", __name__, url_prefix="/api/journal-artwork")


def error(message, code):
    return jsonify(success=False, error=message), code


@journal_artwork_bp.get("/library")
@login_required
def library():
    try:
        offset = int(request.args.get("offset", "0"))
        if not 0 <= offset <= 100000:
            raise ValueError
        return jsonify(success=True, **artwork.library(str(current_user.id), offset,
                       request.args.get("q", ""), request.args.get("category", "all")))
    except ValueError:
        return error("Invalid search, category or page.", 400)
    except UndefinedTable:
        return error("The image bank has not been initialized.", 503)


@journal_artwork_bp.get("/images/<artwork_id>")
@login_required
def image(artwork_id):
    try:
        data = artwork.image_bytes(artwork_id)
    except UndefinedTable:
        data = None
    if data is None:
        return error("Artwork is unavailable.", 404)
    # Private cache: sharing is limited to authenticated platform users.
    return Response(data, mimetype="image/webp", headers={"Cache-Control": "private, max-age=300",
                    "X-Content-Type-Options": "nosniff"})


@journal_artwork_bp.post("/generate")
@login_required
def generate():
    if not artwork.paid_enabled():
        return error("AI image provider is not configured.", 403)
    record = authorized_profile()
    if record is None or not writing_allowed(record):
        return error("Profile access and consent are required.", 403)
    try:
        result = artwork.generate(str(current_user.id), record["id"],
            request.form.get("journal_id", ""), request.form.get("request_id", ""),
            request.form.get("prompt", ""), request.form.get("style", ""),
            request.form.get("share_consent", ""), int(request.form.get("expected_cost", "0")))
        return jsonify(success=True, **result)
    except ValueError as exc:
        return error(str(exc), 400)
    except PermissionError as exc:
        return error(str(exc), 403)
    except artwork.ArtworkError as exc:
        return error(str(exc), 409)
    except UndefinedTable:
        return error("The image bank has not been initialized.", 503)
