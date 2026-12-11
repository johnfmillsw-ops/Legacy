"""Read-only photograph viewing for accepted photo tags."""

from io import BytesIO

from flask import (
    Blueprint,
    abort,
    jsonify,
    render_template,
    send_file,
)

from flask_login import current_user, login_required

from archive_gallery import authorized_profile

from tagged_photos_db import (
    get_tagged_photo,
    get_tagged_photo_image,
)


tagged_photos_bp = Blueprint(
    "tagged_photos",
    __name__,
    url_prefix="/archive/tagged-photos",
)


@tagged_photos_bp.after_request
def prevent_private_caching(response):

    response.headers["Cache-Control"] = "private, no-store"
    response.headers["X-Content-Type-Options"] = "nosniff"

    return response


def valid_asset_id(asset_id):

    return (
        isinstance(asset_id, str)
        and 0 < len(asset_id) <= 64
    )


@tagged_photos_bp.get("/<asset_id>")
@login_required
def photograph(asset_id):

    if not authorized_profile():
        abort(403)

    if not valid_asset_id(asset_id):
        abort(404)

    photo = get_tagged_photo(
        current_user.id,
        asset_id,
    )

    if photo is None:
        abort(404)

    return render_template(
        "tagged_photo.html",
        photo=photo,
    )


def serve_tagged_image(asset_id, thumbnail=False):

    if not authorized_profile():
        return jsonify({"error": "Access denied."}), 403

    if not valid_asset_id(asset_id):
        return jsonify({"error": "Photograph not found."}), 404

    image = get_tagged_photo_image(
        current_user.id,
        asset_id,
        thumbnail=thumbnail,
    )

    if image is None:
        return jsonify({"error": "Photograph not found."}), 404

    if image["mime_type"] not in (
        "image/jpeg",
        "image/png",
        "image/webp",
    ):
        return jsonify({
            "error": "Display image unavailable."
        }), 404

    return send_file(
        BytesIO(bytes(image["image_data"])),
        mimetype=image["mime_type"],
        as_attachment=False,
        max_age=0,
    )


@tagged_photos_bp.get("/<asset_id>/thumbnail")
@login_required
def thumbnail(asset_id):

    return serve_tagged_image(
        asset_id,
        thumbnail=True,
    )


@tagged_photos_bp.get("/<asset_id>/image")
@login_required
def image(asset_id):

    return serve_tagged_image(
        asset_id,
        thumbnail=False,
    )


@tagged_photos_bp.get("/pending/<tag_id>/thumbnail")
@login_required
def pending_thumbnail(tag_id):
    """Allow a recipient to preview an incoming photo tag."""

    from tagged_photos_db import get_pending_photo_thumbnail

    if not authorized_profile():
        return "", 403

    if not valid_asset_id(tag_id):
        return "", 404

    image = get_pending_photo_thumbnail(
        current_user.id,
        tag_id,
    )

    if not image:
        return "", 404

    if image["mime_type"] not in (
        "image/jpeg",
        "image/png",
        "image/webp",
    ):
        return "", 404

    return send_file(
        BytesIO(bytes(image["image_data"])),
        mimetype=image["mime_type"],
        as_attachment=False,
        max_age=0,
    )


@tagged_photos_bp.get("/gallery")
@login_required
def tagged_gallery():
    """Return the recipient's accepted tagged photographs."""

    from flask import request, jsonify, url_for
    from tagged_photos_db import list_tagged_photos

    if not authorized_profile():
        return jsonify({
            "error": "Access denied."
        }), 403

    try:
        limit = int(request.args.get("limit", 25))
        offset = int(request.args.get("offset", 0))
    except (ValueError, TypeError):
        return jsonify({
            "error": "Invalid pagination."
        }), 400

    page = list_tagged_photos(
        current_user.id,
        limit=limit,
        offset=offset,
    )

    for item in page["items"]:

        for key, value in item.items():
            if hasattr(value, "isoformat"):
                item[key] = value.isoformat()

        item["is_tagged_photo"] = True
        item["read_only"] = True

        item["thumbnail_url"] = url_for(
            "tagged_photos.thumbnail",
            asset_id=item["id"],
        )

        item["image_url"] = url_for(
            "tagged_photos.image",
            asset_id=item["id"],
        )

        item["viewer_url"] = url_for(
            "tagged_photos.photograph",
            asset_id=item["id"],
        )

    return jsonify(page)
