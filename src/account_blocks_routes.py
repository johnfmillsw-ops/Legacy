"""Private account block controls; use existing Flask login and CSRF."""
import psycopg
from flask import Blueprint, jsonify, render_template, request
from flask_login import current_user, login_required
from account_blocks_db import (
    BlockUnavailable, block_account, unblock_account, list_blocked_accounts,
)

account_blocks_bp = Blueprint("account_blocks", __name__, url_prefix="/api/blocks")
account_blocks_pages = Blueprint("account_blocks_pages", __name__)


@account_blocks_pages.get("/settings/blocked-users")
@login_required
def blocked_users_page():
    return render_template("blocked_users.html")


@account_blocks_bp.errorhandler(BlockUnavailable)
def unavailable(_error):
    return jsonify(success=False, error="Account unavailable."), 404


@account_blocks_bp.errorhandler(psycopg.Error)
def database_unavailable(_error):
    return jsonify(success=False, error="Account controls temporarily unavailable."), 503


@account_blocks_bp.get("/")
@login_required
def blocked_list():
    try:
        raw = request.args.get("offset", "0")
        if len(raw) > 7 or not raw.isascii() or not raw.isdigit():
            raise ValueError()
        return jsonify(success=True, **list_blocked_accounts(current_user.id, offset=int(raw)))
    except ValueError:
        return jsonify(success=False, error="Invalid pagination."), 400


@account_blocks_bp.post("/block")
@login_required
def block():
    block_account(current_user.id, request.form.get("peer_id"))
    return jsonify(success=True)


@account_blocks_bp.post("/unblock")
@login_required
def unblock():
    unblock_account(current_user.id, request.form.get("peer_id"))
    return jsonify(success=True)
