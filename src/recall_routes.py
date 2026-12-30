"""Server-authorized controls for one active Legacy profile."""
from flask import Blueprint, jsonify, request, session
from flask_login import current_user, login_required
from database import database_connection
from recall_store import Conflict, change, load, public

recall_bp=Blueprint("recall",__name__,url_prefix="/api/recall")


def identity():
    profile=session.get("profile_id")
    if not profile:
        raise PermissionError("Choose a profile first.")
    return current_user.id,profile


@recall_bp.after_request
def no_cache(response):
    response.headers["Cache-Control"]="private, no-store"
    return response


@recall_bp.errorhandler(PermissionError)
def denied(error):
    return jsonify(success=False,error="Source unavailable."),403


@recall_bp.errorhandler(ValueError)
def invalid(error):
    return jsonify(success=False,error=str(error)),400


@recall_bp.errorhandler(Conflict)
def stale(error):
    return jsonify(success=False,error=str(error)),409


@recall_bp.get("")
@login_required
def state():
    owner,profile=identity()
    with database_connection() as conn,conn.cursor() as cur:
        result=public(load(cur,owner,profile),cur,profile)
    return jsonify(success=True,profile=profile,**result)


def edit(cur, owner, profile, kind, target, block, aliases=None):
    if request.form.get("profile")!=profile:
        raise Conflict("Profile changed. Reopen this page.")
    revision=request.form.get("revision","")
    if not revision.isdecimal() or len(revision)>18:
        raise Conflict("Reload access controls before editing.")
    rules=change(cur,owner,profile,kind,target,block,int(revision),aliases)
    return public(load(cur,owner,profile,rules),cur,profile)


@recall_bp.post("")
@login_required
def modify():
    owner,profile=identity()
    kind=request.form.get("kind","")
    target=request.form.get("target","")
    status=request.form.get("block")
    if status not in ("1","0"):
        raise ValueError("Choose whether to block recall.")
    aliases=None
    if kind=="topic" and "aliases" in request.form:
        aliases=[a.strip() for a in request.form["aliases"].split(",") if a.strip()]
    with database_connection() as conn,conn.cursor() as cur:
        result=edit(cur,owner,profile,kind,target,status=="1",aliases)
    # Only notify after commit. A missing worker must never break recall.
    try:
        from discover_refresh import request_refresh
        request_refresh()
    except ImportError:
        pass
    return jsonify(success=True,profile=profile,**result)
