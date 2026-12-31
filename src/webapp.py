
from __future__ import annotations

import os
import sys
import secrets

from io import BytesIO
from pathlib import Path
from datetime import datetime, timezone

HERE = Path(__file__).resolve().parent

if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

from dotenv import load_dotenv

load_dotenv()

from flask import (
    Flask,
    redirect,
    render_template,
    request,
    session,
    url_for,
    flash,
    abort,
    send_file,
)

from flask_login import login_required, current_user

from auth import initialize_auth, csrf_token

from database import (
    initialize_database,
    create_profile,
    get_user_profiles,
    get_profile,
    load_profile_data,
    save_profile_data,
)

from storage import save_upload
from questions import QUESTIONS
from guidance import generate_guidance_response
from recall_store import OWNER_CONTEXT
from voice_access import friend_voice_offer, play_friend_guidance
from exporter import render_summary_md
from summarizer import (
    update_core_summary,
    extract_upload_text,
)
from index_knowledge import index_document


# --------------------------------------------------
# Application configuration
# --------------------------------------------------

app = Flask(__name__)

from page_performance import install_page_performance, page_timing
install_page_performance(app)

app.secret_key = (
    os.getenv("LEGACY_FLASK_SECRET")
    or secrets.token_hex(32)
)

app.config.update(
    MAX_CONTENT_LENGTH=101 * 1024 * 1024,
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SAMESITE="Lax",
    SESSION_COOKIE_SECURE=(
        os.getenv(
            "LEGACY_SECURE_COOKIES",
            "false",
        ).lower() == "true"
    ),
)

initialize_database()
initialize_auth(app)

from memory_review import memory_review_bp

app.register_blueprint(memory_review_bp)

from voice_journal_routes import voice_journal_bp

app.register_blueprint(voice_journal_bp)

from journal_routes import journal_bp

app.register_blueprint(journal_bp)
from recall_routes import recall_bp
app.register_blueprint(recall_bp)
if os.getenv("RENDER") == "true":
    app.config.update(SESSION_COOKIE_SECURE=True, REMEMBER_COOKIE_SECURE=True)
else:
    app.config["SESSION_COOKIE_NAME"] = "legacy30_local_test"
    app.config["REMEMBER_COOKIE_NAME"] = "legacy30_local_remember"

from philosopher_journal_routes import philosopher_journal_bp
app.register_blueprint(philosopher_journal_bp)

from journal_artwork_routes import journal_artwork_bp
app.register_blueprint(journal_artwork_bp)

from archive_routes import archive_bp

app.register_blueprint(archive_bp)

from archive_gallery import gallery_bp

app.register_blueprint(gallery_bp)

from archive_relationships import relationships_bp

app.register_blueprint(relationships_bp)

from archive_connections import connections_bp

app.register_blueprint(connections_bp)

from archive_timeline import timeline_bp

app.register_blueprint(timeline_bp)

from personality_baseline_routes import baseline_bp

app.register_blueprint(baseline_bp)

from cognitive_routes import cognitive_bp
app.register_blueprint(cognitive_bp)

from friends_routes import friends_bp

app.register_blueprint(friends_bp)

from private_messages_routes import private_messages_bp, private_messages_pages
app.register_blueprint(private_messages_bp)
app.register_blueprint(private_messages_pages)

from account_blocks_routes import account_blocks_bp, account_blocks_pages
app.register_blueprint(account_blocks_bp)
app.register_blueprint(account_blocks_pages)

from social_notifications_routes import social_notifications_bp
app.register_blueprint(social_notifications_bp)

from memory_shares_routes import memory_shares_bp
app.register_blueprint(memory_shares_bp)

from memory_perspectives_routes import memory_perspectives_bp
app.register_blueprint(memory_perspectives_bp)
from memory_tags_routes import memory_tags_bp
app.register_blueprint(memory_tags_bp)

from tagged_photos_routes import tagged_photos_bp
app.register_blueprint(tagged_photos_bp)












# --------------------------------------------------
# Application-wide security
# --------------------------------------------------

@app.context_processor
def inject_csrf_token():
    return {"csrf_token": csrf_token}


@app.before_request
def protect_post_requests():

    if request.method == "POST":

        expected = session.get(
            "_csrf_token",
            "",
        )

        provided = request.form.get(
            "_csrf_token",
            "",
        )

        if request.path == "/api/cognitive/batch-complete":
            provided = request.headers.get(
                "X-CSRF-Token",
                "",
            )

        if not expected or not secrets.compare_digest(
            expected,
            provided,
        ):
            abort(403)


@app.after_request
def security_headers(response):

    response.headers[
        "X-Content-Type-Options"
    ] = "nosniff"

    response.headers[
        "X-Frame-Options"
    ] = "DENY"

    response.headers[
        "Referrer-Policy"
    ] = "no-referrer"

    if request.endpoint == "static" and response.status_code in (200, 304):

        response.headers["Cache-Control"] = (
            "public, max-age=3600, must-revalidate"
        )

    elif (
        request.endpoint in ("philosopher_journals.portrait", "journal_artwork.image")
        and request.method in ("GET", "HEAD") and response.status_code == 200
        and response.mimetype in ("image/png", "image/jpeg", "image/webp")
        and not response.cache_control.no_store
    ):
        # Only reusable catalog artwork. The original authenticated route
        # verifies visibility and ownership on every conditional request.
        response.headers["Cache-Control"] = "private, no-cache, must-revalidate"
        response.vary.add("Cookie")
        if not response.get_etag()[0]:
            response.add_etag()
        response.make_conditional(request)

    else:

        if not response.cache_control.no_store:
            response.headers["Cache-Control"] = "no-store"

    return response


# --------------------------------------------------
# Profile initialization
# --------------------------------------------------

def utc_now():
    return datetime.now(timezone.utc).isoformat()


def default_identity_anchor():

    return {
        "timestamp_utc": utc_now(),
        "category": "identity",
        "prompt": (
            "Who is this person? Provide a full, "
            "honest overview."
        ),
        "answer": "",
        "tags": [
            "identity",
            "self",
            "about_me",
            "core",
            "permanent",
        ],
    }


def ensure_profile(record):

    return {
        "meta": {
            "project": "Legacy",
            "version": "2.0-dev",
            "created_utc": utc_now(),
            "profile_id": record["id"],
            "owner_id": record["owner_id"],
        },
        "subject": {
            "display_name": record["display_name"],
        },
        "consent": {
            "has_consent": False,
            "consent_utc": None,
            "scope": "local_storage_only",
            "allow_remote_processing": False,
            "remote_consent_utc": None,
            "remote_vendor": "xAI",
        },
        "values": {},
        "stories": [],
        "guidance_principles": [
            "Base guidance on available evidence.",
            "Distinguish facts from assumptions.",
            "Acknowledge missing information.",
        ],
        "entries": [],
        "core_summary": "",
        "core_summary_meta": {
            "updated_utc": None,
            "source_entry_count": 0,
            "model": None,
        },
        "identity_anchor": default_identity_anchor(),
    }


# --------------------------------------------------
# Profile ownership enforcement
# --------------------------------------------------

def active_profile():

    if not current_user.is_authenticated:
        return None

    profile_id = session.get("profile_id")

    if not profile_id:
        return None

    record = get_profile(
        profile_id,
        current_user.id,
    )

    if record is None:
        session.pop("profile_id", None)

    return record


def active_display_profile(
    *,
    validated=False,
    count_entries=False,
):

    from display_profile import get_display_profile

    if not current_user.is_authenticated:
        return None

    profile_id = session.get("profile_id")

    if not profile_id:
        return None

    record = get_display_profile(
        profile_id,
        current_user.id,
        validated=validated,
        count_entries=count_entries,
    )

    if record is None:
        session.pop("profile_id", None)
        return None

    if not validated:
        return record

    meta = record["meta"]

    if (
        isinstance(meta, dict)
        and meta.get("owner_id") == current_user.id
        and meta.get("profile_id") == record["id"]
        and (
            not count_entries
            or record["entry_count"] is not None
        )
    ):
        return record

    # Preserve existing initialization and metadata validation.
    full_record = active_profile()

    if full_record is None:
        return None

    profile = load_or_create(full_record)

    return {
        "id": full_record["id"],
        "owner_id": full_record["owner_id"],
        "display_name": full_record["display_name"],
        "consent": profile.get("consent", {}),
        "entry_count": (
            len(profile.get("entries", []))
            if count_entries else None
        ),
    }


def load_or_create(record):

    if record is None or record["owner_id"] != current_user.id:
        abort(403)

    authorized = record

    profile = authorized["profile_data"]

    if not profile:

        profile = ensure_profile(authorized)

        save_profile_data(
            authorized["id"],
            current_user.id,
            profile,
        )

    meta = profile.get("meta", {})

    if (
        meta.get("owner_id") != current_user.id
        or meta.get("profile_id") != authorized["id"]
    ):
        abort(403)

    return profile


def save_profile(record, profile):

    try:

        save_profile_data(
            record["id"],
            current_user.id,
            profile,
        )

    except PermissionError:

        abort(403)


def remote_allowed(profile):

    consent = profile.get("consent", {})

    return bool(
        consent.get("has_consent")
        and consent.get("allow_remote_processing")
    )


def local_processing_allowed(profile):

    consent = profile.get("consent", {})

    return bool(
        consent.get("has_consent")
    )


# --------------------------------------------------
# Profile management
# --------------------------------------------------

@app.route("/", methods=["GET", "POST"])
@login_required
def index():

    profiles = get_user_profiles(current_user.id)

    if len(profiles) > 1:
        abort(409, description="Multiple profiles require account review.")

    if profiles:

        record = get_profile(
            profiles[0]["id"],
            current_user.id,
        )

        load_or_create(record)

        session["profile_id"] = record["id"]

        return redirect(url_for("dashboard"))

    if request.method == "POST":

        subject = (
            request.form.get("subject") or ""
        ).strip()

        if not subject or len(subject) > 120:

            flash("Enter your name between 1 and 120 characters.")

            return redirect(url_for("index"))

        try:

            record = create_profile(
                current_user.id,
                subject,
            )

        except ValueError:

            return redirect(url_for("index"))

        load_or_create(record)

        session["profile_id"] = record["id"]

        return redirect(url_for("dashboard"))

    return render_template("profiles.html")


# --------------------------------------------------
# Dashboard
# --------------------------------------------------

@app.route("/journal")
@login_required
def journal():

    record = active_display_profile(validated=True)

    if record is None:
        return redirect(url_for("index"))

    return render_template(
        "journal.html",
        subject=record["display_name"],
        consent=record["consent"],
    )


@app.route("/identity")
@login_required
def identity():

    with page_timing("identity_profile"):

        record = active_display_profile(
            validated=True,
            count_entries=True,
        )

    if record is None:
        return redirect(url_for("index"))

    with page_timing("identity_view"):

        from identity_display_cache import read_identity_display

        personality = read_identity_display(
            record["id"], current_user.id
        )

    with page_timing("identity_render"):

        return render_template(
            "identity.html",
            personality=personality,
            subject=record["display_name"],
            categories=list(QUESTIONS.keys()),
            consent=record["consent"],
            entry_count=record["entry_count"],
        )


@app.route("/archive")
@login_required
def archive():

    record = active_display_profile()

    if record is None:
        return redirect(url_for("index"))

    return render_template(
        "archive.html",
        subject=record["display_name"],
    )


@app.route("/friends")
@login_required
def friends_page():

    record = active_display_profile()

    if record is None:
        return redirect(url_for("index"))

    return render_template(
        "friends.html",
        subject=record["display_name"],
    )


@app.route("/friends/legacy/<friend_id>")
@login_required
def friend_legacy_page(friend_id):

    from friends_db import get_friend_legacy

    if len(friend_id) > 64:
        abort(404)

    friend = get_friend_legacy(
        current_user.id,
        friend_id,
    )

    if friend is None:
        abort(404)

    record = active_display_profile()

    if record is None:
        return redirect(url_for("index"))

    # Read voice availability only for the configured pilot. Missing voice
    # tables or configuration cannot interrupt a friend's ordinary text page.
    try:
        voice_offer = friend_voice_offer(
            current_user.id, friend_id, friend.get("profile_id")
        )
    except Exception:
        app.logger.warning("Voice offer unavailable.")
        voice_offer = None

    response = app.make_response(
        render_template(
            "friend_legacy.html",
            subject=record["display_name"],
            friend=friend,
            voice_offer=voice_offer,
        )
    )

    response.headers["Cache-Control"] = "private, no-store"

    return response


@app.post("/settings/guidance-perspective")
@login_required
def update_guidance_perspective():

    from guidance_preferences import (
        set_guidance_perspective,
    )

    record = active_profile()

    if record is None:
        abort(403)

    perspective = request.form.get(
        "guidance_perspective", ""
    )

    try:

        set_guidance_perspective(
            owner_id=current_user.id,
            profile_id=record["id"],
            perspective=perspective,
        )

    except ValueError:
        abort(400)

    except PermissionError:
        abort(403)

    flash("Guidance perspective updated.")

    return redirect(url_for("settings"))


@app.route("/settings/friend-guidance", methods=["POST"])
@login_required
def update_friend_guidance():

    from friend_guidance_preferences import (
        set_friend_guidance_consent,
    )

    record = active_profile()

    if record is None:
        return redirect(url_for("index"))

    preference = request.form.get(
        "friend_guidance"
    )

    if preference not in ("enabled", "disabled"):
        abort(400)

    enabled = preference == "enabled"

    try:
        set_friend_guidance_consent(
            current_user.id,
            record["id"],
            enabled,
        )

    except PermissionError:
        flash(
            "Friend Guidance could not be updated. "
            "General AI consent is required to enable it."
        )
        return redirect(url_for("settings"))

    flash(
        "Friend Guidance enabled."
        if enabled
        else "Friend Guidance disabled."
    )

    return redirect(url_for("settings"))


@app.route("/settings")
@login_required
def settings():

    from friend_guidance_consent import (
        friend_guidance_allowed,
        remote_processing_allowed,
    )
    from llm import get_guidance_perspective

    record = active_profile()

    if record is None:
        return redirect(url_for("index"))

    profile = load_or_create(record)

    return render_template(
        "settings.html",
        subject=record["display_name"],
        consent=profile.get("consent", {}),
        friend_guidance_enabled=friend_guidance_allowed({
            "profile_data": profile,
        }),
        friend_guidance_can_enable=remote_processing_allowed({
            "profile_data": profile,
        }),
        guidance_perspective=get_guidance_perspective(
            profile
        ),
        has_key=bool(
            os.getenv("XAI_API_KEY", "").strip()
        ),
        entry_count=len(
            profile.get("entries", [])
        ),
    )


@app.route("/dashboard")
@login_required
def dashboard():

    with page_timing("home_profile"):

        record = active_display_profile(
            validated=True,
            count_entries=True,
        )

    if record is None:
        return redirect(url_for("index"))

    from home_display import load_home_journal

    with page_timing("home_journal"):

        home_journal = load_home_journal(
            record["id"],
            current_user.id,
        )

    from home_identity_display import build_home_identity_display

    home_identity = build_home_identity_display(
        record["id"],
        current_user.id,
        app.logger,
    )

    with page_timing("home_render"):

        return render_template(
            "dashboard.html",
            home_identity=home_identity,
            journal=home_journal,
            subject=record["display_name"],
            entry_count=record["entry_count"],
            consent=record["consent"],
            has_key=bool(
                os.getenv("XAI_API_KEY", "").strip()
            ),
            categories=list(QUESTIONS.keys()),
        )


@app.get("/api/discover/home")
@login_required
def home_discover():
    from flask import jsonify
    record = active_display_profile()
    if record is None:
        abort(403)
    try:
        from discover_reader import load_home_carousels, rotation_bucket
        from discover_video_mix import video_feed
        with page_timing("home_discover"):
            feeds = load_home_carousels(current_user.id)
            try:
                feeds["videos"], _ = video_feed(current_user.id, record["id"], feeds["videos"],
                                                rotation_bucket(), shorts_only=True)
            except Exception as exc:
                app.logger.warning("Discover video mix unavailable: %s", type(exc).__name__)
                feeds["videos"] = []
            # Never return private matching inputs, profile text or scores.
            cards = {category: [
                {"title": item["title"], "thumbnail_url": item.get("thumbnail_url"),
                 "personalized": item["personalized"]}
                for item in feeds.get(category, ())
            ] for category in ("videos", "articles")}
            for card, item in zip(cards["videos"], feeds.get("videos", ())):
                card["youtube_id"] = item["youtube_id"]
    except Exception as exc:
        app.logger.warning("Discover previews unavailable: %s", type(exc).__name__)
        return jsonify(available=False), 503
    if __name__ == "__main__":
        # Local diagnostics only. Counts precede browser image quality checks.
        from collections import Counter
        sample = feeds["videos"][:10]
        lanes = Counter(row.get("video_lane", "other") for row in sample)
        print(f"[Discover] First {len(sample)} Shorts | interests {lanes['interest']} | "
              f"pop culture {lanes['culture']} | model {lanes['model']} | variety {lanes['variety']}",
              flush=True)
        counts = [f"{sum(bool(x['personalized']) for x in group)}/{len(group)} {name}"
                  for name, group in cards.items()]
        print("[Discover] Home | personalized candidates | " + " | ".join(counts), flush=True)
    response = jsonify(available=True, profile=record["id"], feeds=cards)
    response.headers["Cache-Control"] = "private, no-store"
    return response


@app.post("/discover/videos/interests")
@login_required
def video_interests():
    from discover_video_mix import TOPICS, save_preferences
    record = active_display_profile()
    if not record or request.form.get("profile") != record["id"]:
        abort(403)
    choices = {}
    for key in TOPICS:
        values = request.form.getlist("video_" + key)
        if len(values) != 1 or values[0] not in ("more", "auto", "hide"):
            abort(400)
        choices[key] = values[0]
    try:
        save_preferences(current_user.id, record["id"], choices)
    except PermissionError:
        abort(403)
    return redirect(url_for("discover_page", category="videos", saved=1), code=303)


@app.route("/discover/<category>")
@login_required
def discover_page(category):
    from flask import abort, request
    from discover_reader import (
        CATEGORIES,
        PAGE_SIZE,
        read_recommendations,
        rotation_bucket,
    )

    if category not in CATEGORIES:
        abort(404)

    profile = active_display_profile()
    if profile is None:
        return redirect(url_for("index"))

    rotation = rotation_bucket(request.args.get("rotation"))
    after = request.args.get("after", "0")

    try:
        after = int(after)
        if after < 0 or (category != 'videos' and after > 100):
            raise ValueError()
    except ValueError:
        abort(400)

    video_topics, choices = {}, None
    try:
        if category == "videos":
            from discover_reader import load_home_carousels
            from discover_video_mix import TOPICS, video_feed
            catalog = load_home_carousels(current_user.id, full_videos=True)["videos"]
            mixed, choices = video_feed(current_user.id, profile["id"], catalog,
                                        rotation, shorts_only=False)
            video_topics = TOPICS
            rows = [dict(item, position=i) for i,item in
                    enumerate(mixed[after:after + PAGE_SIZE + 1], start=after + 1)]
        else:
            rows = read_recommendations(current_user.id, category, after, rotation=rotation)
    except Exception as exc:
        app.logger.warning("Discover feed unavailable: %s", type(exc).__name__)
        rows = []

    items = rows[:PAGE_SIZE]

    next_position = (
        items[-1]["position"]
        if len(rows) > PAGE_SIZE and items
        else None
    )

    return render_template(
        "discover.html",
        category=category,
        category_name=CATEGORIES[category],
        discover_categories=CATEGORIES,
        video_topics=video_topics, video_choices=choices, video_profile=profile["id"],
        interests_saved=(category == "videos" and request.args.get("saved") == "1"),
        items=items,
        next_position=next_position,
        rotation=rotation,
        active_page="dashboard",
    )




@app.route("/identity/cognitive")
@login_required
def cognitive_assessment_page():
    return redirect("/identity/iq")

    


@app.route("/identity/iq")
@login_required
def cognitive_iq_page():
    record = active_profile()
    if record is None:
        return redirect(url_for("index"))
    return render_template(
        "cognitive_iq.html",
        profile_id=record["id"],
    )


@app.route("/identity/assessment")
@login_required
def personality_baseline_page():

    record = active_profile()

    if record is None:
        return redirect(url_for("index"))

    profile = load_or_create(record)

    if not local_processing_allowed(profile):
        flash(
            "Enable local processing consent before "
            "starting your personality assessment."
        )
        return redirect(url_for("settings"))

    return render_template(
        "personality_baseline.html",
        subject=record["display_name"],
    )


# --------------------------------------------------
# Consent management
# --------------------------------------------------

@app.route("/set-consent", methods=["POST"])
@login_required
def set_consent():

    record = active_profile()

    if record is None:
        return redirect(url_for("index"))

    profile = load_or_create(record)

    has_consent = (
        request.form.get("has_consent") == "on"
    )

    allow_remote = (
        has_consent
        and request.form.get(
            "allow_remote_processing"
        ) == "on"
    )

    profile["consent"].update({
        "has_consent": has_consent,
        "consent_utc": (
            utc_now() if has_consent else None
        ),
        "allow_remote_processing": allow_remote,
        "remote_consent_utc": (
            utc_now() if allow_remote else None
        ),
    })

    # Invalidate previously generated identity summaries.
    profile["core_summary"] = ""
    profile["core_summary_meta"] = {}

    save_profile(record, profile)

    from journal_privacy import synchronize_profile_journals
    from journal_routes import index_pending_journal_entries

    try:
        synchronize_profile_journals(
            record["id"],
            current_user.id,
        )

        if has_consent and allow_remote:
            from threading import Thread

            profile_id = record["id"]
            owner_id = current_user.id

            def restore_journal_learning():
                try:
                    while True:
                        result = index_pending_journal_entries(
                            profile_id,
                            owner_id,
                            limit=10,
                        )

                        items = result.get("results", [])

                        if not items:
                            break

                        if not all(
                            item.get("status") == "indexed"
                            for item in items
                        ):
                            break

                        if len(items) < 10:
                            break

                except Exception:
                    app.logger.exception(
                        "Journal learning restoration failed."
                    )

            Thread(
                target=restore_journal_learning,
                daemon=True,
            ).start()

        flash("Consent settings saved.")

    except Exception:
        app.logger.exception(
            "Journal consent synchronization failed."
        )

        flash(
            "Consent settings saved, but journal "
            "synchronization needs attention."
        )

    return redirect(url_for("settings"))


# --------------------------------------------------
# Core summary
# --------------------------------------------------

@app.route(
    "/update-core-summary",
    methods=["POST"],
)
@login_required
def update_core_summary_route():

    record = active_profile()

    if record is None:
        return redirect(url_for("index"))

    profile = load_or_create(record)

    if not remote_allowed(profile):

        flash(
            "Local and remote processing consent "
            "are required."
        )

        return redirect(url_for("dashboard"))

    try:

        profile = update_core_summary(
            profile,
            force=True,
        )

        save_profile(record, profile)

        flash("Core summary refresh completed.")

    except Exception:

        app.logger.exception(
            "Core summary refresh failed."
        )

        flash("Unable to refresh core summary.")

    return redirect(url_for("dashboard"))


# --------------------------------------------------
# Interview utilities
# --------------------------------------------------

def question_index(prompts):

    try:

        idx = int(
            request.args.get("i", "0") or "0"
        )

    except ValueError:

        idx = 0

    return max(
        0,
        min(idx, len(prompts) - 1),
    )


# --------------------------------------------------
# Interview system
# --------------------------------------------------

@app.route(
    "/interview/<category>",
    methods=["GET", "POST"],
)
@login_required
def interview(category):

    record = active_profile()

    if record is None:
        return redirect(url_for("index"))

    if category not in QUESTIONS:

        flash("Unknown interview category.")

        return redirect(url_for("dashboard"))

    profile = load_or_create(record)

    if not local_processing_allowed(profile):

        flash(
            "Consent is required before "
            "recording responses."
        )

        return redirect(url_for("dashboard"))

    prompts = QUESTIONS[category]

    if not prompts:
        return redirect(url_for("dashboard"))

    idx = question_index(prompts)

    prompt_text = prompts[idx]

    if request.method == "POST":

        answer = (
            request.form.get("answer") or ""
        ).strip()

        tags_raw = (
            request.form.get("tags") or ""
        ).strip()

        if not answer or len(answer) > 20000:

            flash(
                "Enter an answer between "
                "1 and 20,000 characters."
            )

            return redirect(
                url_for(
                    "interview",
                    category=category,
                    i=idx,
                )
            )

        tags = [
            tag.strip().lower()[:100]
            for tag in tags_raw.split(",")
            if tag.strip()
        ][:30]

        entry = {
            "timestamp_utc": utc_now(),
            "category": category,
            "prompt": prompt_text,
            "answer": answer,
            "tags": tags,
        }

        profile.setdefault(
            "entries",
            [],
        ).append(entry)

        save_profile(record, profile)

        nxt = idx + 1

        if nxt >= len(prompts):

            flash(
                f"Finished category '{category}'."
            )

            return redirect(url_for("dashboard"))

        return redirect(
            url_for(
                "interview",
                category=category,
                i=nxt,
            )
        )

    return render_template(
        "interview.html",
        subject=record["display_name"],
        category=category,
        idx=idx,
        total=len(prompts),
        prompt_text=prompt_text,
    )


# --------------------------------------------------
# Skip interview question
# --------------------------------------------------

@app.route("/interview/<category>/skip")
@login_required
def interview_skip(category):

    record = active_profile()

    if record is None:
        return redirect(url_for("index"))

    if category not in QUESTIONS:
        return redirect(url_for("dashboard"))

    profile = load_or_create(record)

    if not local_processing_allowed(profile):
        return redirect(url_for("dashboard"))

    prompts = QUESTIONS[category]

    if not prompts:
        return redirect(url_for("dashboard"))

    nxt = question_index(prompts) + 1

    if nxt >= len(prompts):
        return redirect(url_for("dashboard"))

    return redirect(
        url_for(
            "interview",
            category=category,
            i=nxt,
        )
    )


# --------------------------------------------------
# AI guidance with semantic retrieval
# --------------------------------------------------



@app.post("/api/guidance/jobs")
@login_required
def submit_guidance_job():
    from flask import jsonify
    from guidance_jobs import enqueue_guidance_job
    from guidance_worker import wake_guidance_worker

    record = active_profile()

    if record is None:
        return jsonify({
            "success": False,
            "error": "Profile access denied.",
        }), 403

    question = (
        request.form.get("question") or ""
    ).strip()

    if not question or len(question) > 4000:
        return jsonify({
            "success": False,
            "error": "Enter a valid question.",
        }), 400

    profile = load_or_create(record)

    if not remote_allowed(profile):
        return jsonify({
            "success": False,
            "error": "Remote AI processing is unavailable.",
        }), 403

    if not os.getenv("XAI_API_KEY", "").strip():
        return jsonify({
            "success": False,
            "error": "AI provider unavailable.",
        }), 503

    job = enqueue_guidance_job(
        current_user.id,
        record["id"],
        question,
    )

    wake_guidance_worker()

    return jsonify({
        "success": True,
        "job_id": job["id"],
        "status": job["status"],
        "message": (
            "Your request has been received. "
            "You can continue using Legacy."
        ),
    }), 202


@app.get("/api/notifications/summary")
@login_required
def navigation_summary():
    """One authenticated initial request. Each section keeps its own permissions."""
    from flask import jsonify
    from psycopg import Error as DatabaseError
    from social_notifications import read_social_notifications
    from memory_tags_db import get_incoming_tag_counts
    from guidance_jobs import list_guidance_jobs

    owner = current_user.id
    sections = {}
    try:
        sections["social"] = read_social_notifications(owner)
    except DatabaseError:
        pass  # Only a missing section falls back to its existing endpoint.
    try:
        sections["tags"] = get_incoming_tag_counts(owner)
    except DatabaseError:
        pass
    if request.args.get("guidance") == "1":
        try:
            record = active_display_profile()
            if record:
                sections["jobs"] = list_guidance_jobs(owner, record["id"], summary_only=True)
        except DatabaseError:
            pass
    return jsonify(sections)


@app.get("/api/guidance/jobs")
@login_required
def guidance_job_status():
    from flask import jsonify
    from guidance_jobs import list_guidance_jobs

    record = active_display_profile()

    if record is None:
        return jsonify({
            "success": False,
            "error": "Profile access denied.",
        }), 403

    jobs = list_guidance_jobs(
        current_user.id,
        record["id"],
        summary_only=request.args.get("summary") == "1",
    )

    response = jsonify({
        "success": True,
        "jobs": jobs,
    })

    response.headers["Cache-Control"] = "no-store"

    return response


@app.get("/api/guidance/history")
@login_required
def owner_guidance_history():

    from flask import jsonify
    from owner_guidance_conversation import list_owner_guidance_history

    record = active_display_profile()

    if record is None:
        return jsonify({
            "success": False,
            "error": "Profile access denied.",
        }), 403

    try:
        page = list_owner_guidance_history(
            current_user.id,
            record["id"],
            limit=int(request.args.get("limit", "20")),
            before=request.args.get("before"),
        )
    except ValueError:
        return jsonify({
            "success": False,
            "error": "Invalid conversation page.",
        }), 400

    response = jsonify({"success": True, **page})
    response.headers["Cache-Control"] = "private, no-store"
    return response


@app.get("/api/guidance/jobs/<job_id>")
@login_required
def owner_guidance_job_detail(job_id):

    from flask import jsonify
    from guidance_jobs import get_guidance_job
    from owner_guidance_conversation import public_owner_job

    record = active_display_profile(validated=True)

    if record is None:
        return jsonify({
            "success": False,
            "error": "Profile access denied.",
        }), 403

    if len(job_id) > 64:
        return jsonify({"success": False}), 404

    job = get_guidance_job(job_id, current_user.id, record["id"])
    if job is None:
        return jsonify({
            "success": False,
            "error": "Conversation request not found.",
        }), 404

    answer = job.get("answer")

    response = jsonify({
        "success": True,
        "job": public_owner_job(job),
        "answer": answer,
    })
    response.headers["Cache-Control"] = "private, no-store"
    return response


@app.post("/api/guidance/jobs/<job_id>/acknowledge")
@login_required
def acknowledge_completed_guidance_job(job_id):
    from flask import jsonify
    from guidance_jobs import acknowledge_guidance_job

    record = active_profile()

    if record is None:
        return jsonify({"success": False}), 403

    acknowledged = acknowledge_guidance_job(
        job_id,
        current_user.id,
        record["id"],
    )

    return jsonify({
        "success": acknowledged,
    }), 200 if acknowledged else 404



@app.post("/api/friends/<friend_id>/guidance/jobs")
@login_required
def submit_friend_guidance_job(friend_id):

    from flask import jsonify
    from guidance_jobs import enqueue_friend_guidance_job
    from guidance_worker import wake_guidance_worker

    record = active_profile()

    if record is None or len(friend_id) > 64:
        return jsonify({
            "success": False,
            "error": "Friend Guidance is unavailable.",
        }), 403

    question = (
        request.form.get("question") or ""
    ).strip()

    if not question or len(question) > 4000:
        return jsonify({
            "success": False,
            "error": "Enter a valid question.",
        }), 400

    if not os.getenv("XAI_API_KEY", "").strip():
        return jsonify({
            "success": False,
            "error": "AI provider unavailable.",
        }), 503

    try:
        job = enqueue_friend_guidance_job(
            current_user.id,
            record["id"],
            friend_id,
            question,
        )
    except PermissionError:
        return jsonify({
            "success": False,
            "error": "Friend Guidance is unavailable.",
        }), 403
    except ValueError:
        return jsonify({
            "success": False,
            "error": "Enter a valid question.",
        }), 400

    wake_guidance_worker()

    response = jsonify({
        "success": True,
        "job_id": job["id"],
        "status": job["status"],
    })

    response.headers["Cache-Control"] = "no-store"

    return response, 202


@app.get("/api/friends/<friend_id>/guidance/jobs/<job_id>")
@login_required
def friend_guidance_job_status(friend_id, job_id):

    from flask import jsonify
    from guidance_jobs import get_friend_guidance_job

    record = active_display_profile()

    if (
        record is None
        or len(friend_id) > 64
        or len(job_id) > 64
    ):
        return jsonify({
            "success": False,
            "error": "Conversation unavailable.",
        }), 403

    try:
        job = get_friend_guidance_job(
            job_id,
            current_user.id,
            record["id"],
            friend_id,
        )
    except PermissionError:
        return jsonify({
            "success": False,
            "error": "Friend Guidance is unavailable.",
        }), 403

    if job is None:
        return jsonify({
            "success": False,
            "error": "Conversation request not found.",
        }), 404

    response = jsonify({
        "success": True,
        "job": job,
    })

    response.headers["Cache-Control"] = "no-store"

    return response


@app.get("/api/friends/<friend_id>/guidance/history")
@login_required
def friend_guidance_history(friend_id):

    from flask import jsonify
    from guidance_jobs import list_friend_guidance_jobs

    record = active_display_profile()

    if record is None or len(friend_id) > 64:
        return jsonify({
            "success": False,
            "error": "Conversation unavailable.",
        }), 403

    before = request.args.get("before")

    try:
        limit = int(request.args.get("limit", "20"))

        page = list_friend_guidance_jobs(
            current_user.id,
            record["id"],
            friend_id,
            limit=limit,
            before=before,
        )
    except PermissionError:
        return jsonify({
            "success": False,
            "error": "Friend Guidance is unavailable.",
        }), 403
    except ValueError:
        return jsonify({
            "success": False,
            "error": "Invalid conversation page.",
        }), 400

    response = jsonify({
        "success": True,
        "jobs": page["jobs"],
        "has_more": page["has_more"],
        "next_cursor": page["next_cursor"],
    })

    response.headers["Cache-Control"] = "no-store"

    return response





def initialize_background_guidance():
    from database import database_connection
    from guidance_jobs import initialize_guidance_jobs
    from memory_collections import initialize_memory_collections
    from guidance_worker import start_guidance_worker

    with database_connection() as connection:
        with connection.transaction():
            with connection.cursor() as cursor:

                initialize_guidance_jobs(cursor)
                initialize_memory_collections(cursor)

                cursor.execute("""
                    UPDATE guidance_jobs
                    SET status = 'failed',
                        error_message = %s,
                        completed_utc = NOW()
                    WHERE status = 'running'
                """, (
                    "Guidance was interrupted by a server restart. "
                    "Check your journals before retrying.",
                ))

    start_guidance_worker(
        process_background_guidance
    )

    app.logger.info(
        "Guidance background processing initialized."
    )


def process_background_guidance(job):
    from database import database_connection, save_profile_data
    from copy import deepcopy

    owner_id = job["owner_id"]
    profile_id = job["profile_id"]

    friend_id = job.get("friend_id")

    if friend_id is not None:

        from friend_guidance_context import (
            generate_friend_guidance_response,
        )
        from guidance_jobs import (
            load_friend_conversation_context,
        )
        from friend_guidance_consent import (
            load_guidance_accounts,
        )

        def validate_friend_job():

            with database_connection() as connection:
                with connection.cursor() as cursor:

                    cursor.execute(
                        "SET TRANSACTION READ ONLY"
                    )

                    accounts = load_guidance_accounts(
                        cursor,
                        owner_id,
                        friend_id,
                    )

                    if (
                        accounts is None
                        or accounts["viewer_profile_id"]
                            != profile_id
                    ):
                        raise PermissionError(
                            "Friend Guidance is not authorized."
                        )

                    return accounts

        with app.app_context():

            accounts = validate_friend_job()

            if not os.getenv("XAI_API_KEY", "").strip():
                raise RuntimeError(
                    "AI provider unavailable."
                )

            conversation_history = load_friend_conversation_context(
                job_id=job["id"],
                viewer_id=owner_id,
                profile_id=profile_id,
                friend_id=friend_id,
            )

            generated = generate_friend_guidance_response(
                viewer_id=owner_id,
                friend_id=friend_id,
                question=job["question"],
                conversation_history=conversation_history,
            )

            answer = generated.get("answer")

            if not isinstance(answer, str) or not answer.strip():
                raise RuntimeError(
                    "Guidance returned no answer."
                )

            if validate_friend_job() != accounts:
                raise PermissionError(
                    "Friend Guidance authorization changed."
                )

            return {
                "answer": answer.strip(),
                "action_result": None,
            }

    def validate_profile(record):
        if record is None:
            raise PermissionError("Profile access denied.")

        profile = record["profile_data"]

        if not isinstance(profile, dict) or not profile:
            raise RuntimeError("Profile data unavailable.")

        meta = profile.get("meta", {})

        if (
            meta.get("owner_id") != owner_id
            or meta.get("profile_id") != profile_id
        ):
            raise PermissionError("Profile identity mismatch.")

        if not remote_allowed(profile):
            raise PermissionError(
                "Remote AI processing is unavailable."
            )

        return profile

    with app.app_context():

        with database_connection() as connection:
            with connection.cursor() as cursor:
                cursor.execute("""
                    SELECT profile_data
                    FROM profiles
                    WHERE id = %s
                      AND owner_id = %s
                """, (profile_id, owner_id))

                profile = deepcopy(
                    validate_profile(cursor.fetchone())
                )

        if not os.getenv("XAI_API_KEY", "").strip():
            raise RuntimeError("AI provider unavailable.")

        original_entries = deepcopy(
            profile.get("entries", [])
        )

        original_summary_meta = deepcopy(
            profile.get("core_summary_meta", {})
        )

        original_summary = profile.get("core_summary")

        from owner_guidance_conversation import (
            load_owner_conversation_context,
        )

        conversation_history = load_owner_conversation_context(
            job_id=job["id"],
            owner_id=owner_id,
            profile_id=profile_id,
        )

        generated = generate_guidance_response(
            audience=OWNER_CONTEXT,
            profile=profile,
            question=job["question"],
            k=3,
            profile_id=profile_id,
            owner_id=owner_id,
            conversation_history=conversation_history,
        )

        answer = generated.get("answer")

        if not isinstance(answer, str) or not answer.strip():
            raise RuntimeError("Guidance returned no answer.")

        with database_connection() as connection:
            with connection.transaction():
                with connection.cursor() as cursor:

                    cursor.execute("""
                        SELECT profile_data
                        FROM profiles
                        WHERE id = %s
                          AND owner_id = %s
                        FOR UPDATE
                    """, (profile_id, owner_id))

                    latest_profile = validate_profile(
                        cursor.fetchone()
                    )

                    if (
                        latest_profile.get("entries", [])
                        == original_entries
                        and latest_profile.get(
                            "core_summary_meta", {}
                        ) == original_summary_meta
                        and latest_profile.get("core_summary")
                        == original_summary
                    ):
                        for key in (
                            "core_summary",
                            "core_summary_meta",
                        ):
                            if key in profile:
                                latest_profile[key] = deepcopy(
                                    profile[key]
                                )

                    latest_profile.setdefault(
                        "entries", []
                    ).append(generated)


                    save_profile_data(
                        profile_id,
                        owner_id,
                        latest_profile,
                        connection=connection,
                    )

        return {
            "answer": answer,
            "action_result": generated.get("action_result"),
        }


@app.route("/guidance", methods=["GET", "POST"])
@login_required
def guidance():

    record = active_profile()

    if record is None:
        return redirect(url_for("index"))

    profile = load_or_create(record)

    job_id = request.args.get("job", "").strip()

    if request.method == "GET" and job_id:
        from guidance_jobs import (
            get_guidance_job,
            acknowledge_guidance_job,
        )

        job = get_guidance_job(
            job_id,
            current_user.id,
            record["id"],
        )

        if job is None:
            abort(404)

        if job["status"] in ("queued", "running"):
            flash("Guidance is still working on your request.")
            return redirect(url_for("guidance"))

        if job["status"] == "failed":
            acknowledge_guidance_job(
                job_id,
                current_user.id,
                record["id"],
            )

            flash(
                job["error_message"]
                or "Guidance could not complete your request."
            )

            return redirect(url_for("guidance"))

        answer = job["answer"]
        response = render_template(
            "guidance.html",
            subject=record["display_name"],
            answer=answer,
            question=job["question"],
        )

        acknowledge_guidance_job(
            job_id,
            current_user.id,
            record["id"],
        )

        return response

    if request.method == "POST":

        question = (
            request.form.get("question") or ""
        ).strip()

        if not question or len(question) > 4000:

            flash(
                "Enter a question between "
                "1 and 4,000 characters."
            )

            return redirect(url_for("guidance"))

        if not remote_allowed(profile):

            flash(
                "Local and remote consent "
                "are required for AI guidance."
            )

            return redirect(url_for("guidance"))

        if not os.getenv("XAI_API_KEY", "").strip():

            flash("XAI_API_KEY is not configured.")

            return redirect(url_for("guidance"))

        try:

            from recall_store import current as current_recall
            if not current_recall(current_user.id, record["id"], audience=OWNER_CONTEXT):
                profile = update_core_summary(profile,force=False)

            generated = generate_guidance_response(
                audience=OWNER_CONTEXT,
                profile=profile,
                question=question,
                k=3,
                profile_id=record["id"],
                owner_id=current_user.id,
            )

            profile.setdefault(
                "entries",
                [],
            ).append(generated)

            save_profile(record, profile)

            return render_template(
                "guidance.html",
                subject=record["display_name"],
                answer=generated["answer"],
                question=question,
            )

        except Exception:

            app.logger.exception(
                "Guidance generation failed."
            )

            flash(
                "Unable to generate guidance. "
                "Please try again."
            )

            return redirect(url_for("guidance"))

    return render_template(
        "guidance.html",
        subject=record["display_name"],
        answer=None,
        question=None,
    )


# --------------------------------------------------
# Visitor voice playback. Never accepts client-supplied speech text.
# --------------------------------------------------

@app.post("/api/friends/<friend_id>/guidance/jobs/<job_id>/speak")
@login_required
def friend_guidance_speak(friend_id, job_id):

    from flask import jsonify
    from voice_credits import ListenerCreditsExceeded
    from voice_profiles import VoiceAllowanceExceeded

    def error(message, status, *, refresh_credits=False):
        response = jsonify({"success": False, "error": message})
        response.headers["Cache-Control"] = "private, no-store"
        if refresh_credits:
            try:
                from database import database_connection
                from voice_credits import listener_credit_balance
                with database_connection() as connection:
                    remaining = listener_credit_balance(connection, current_user.id)
                response.headers["X-Legacy-Voice-Credits-Remaining"] = str(remaining)
            except Exception:
                pass  # Preserve the original error; no automatic retry.
        return response, status

    record = active_display_profile(validated=True)
    if record is None or request.form.get("voice_consent") != "yes":
        return error("Voice access denied.", 403)

    try:
        audio, credits = play_friend_guidance(
            current_user.id, record["id"], friend_id, job_id,
        )
    except ListenerCreditsExceeded:
        return error("Not enough of your voice credits.", 402, refresh_credits=True)
    except VoiceAllowanceExceeded:
        return error("This voice has reached its monthly playback limit.", 429)
    except PermissionError:
        return error("Voice access denied.", 403)
    except ValueError:
        return error("This response cannot be played aloud.", 400)
    except Exception:
        app.logger.warning("Friend voice synthesis unavailable.")
        return error("Audio unavailable. An attempted generation may have used credits.",
                     502, refresh_credits=True)

    response = send_file(
        BytesIO(audio),
        mimetype="audio/mpeg",
        as_attachment=False,
        download_name="legacy-guidance.mp3",
        max_age=0,
    )
    response.headers["Cache-Control"] = "private, no-store"
    response.headers["X-Legacy-Voice-Credits-Remaining"] = str(credits)
    return response


# --------------------------------------------------
# Private profile export
# --------------------------------------------------

@app.route("/export", methods=["POST"])
@login_required
def export():

    record = active_profile()

    if record is None:
        return redirect(url_for("index"))

    profile = load_or_create(record)

    markdown = render_summary_md(profile)

    output = BytesIO(
        markdown.encode("utf-8")
    )

    return send_file(
        output,
        mimetype="text/markdown",
        as_attachment=True,
        download_name=(
            f"legacy_{record['id']}.md"
        ),
    )


# --------------------------------------------------
# Document ingestion with semantic indexing
# --------------------------------------------------

@app.route(
    "/upload-summary",
    methods=["POST"],
)
@login_required
def upload_summary():

    record = active_profile()

    if record is None:
        return redirect(url_for("index"))

    profile = load_or_create(record)

    # Local consent is sufficient for local indexing.
    # Remote processing consent is checked separately
    # before any document content is sent to Grok.
    if not local_processing_allowed(profile):

        flash(
            "Consent is required before "
            "uploading documents."
        )

        return redirect(url_for("dashboard"))

    file = request.files.get("file")

    if file is None or not file.filename:

        flash("No file selected.")

        return redirect(url_for("dashboard"))

    original_filename = Path(
        file.filename
    ).name

    path = None

    try:

        # Save to a temporary application upload path.
        # The existing storage module validates extensions.
        path = save_upload(
            record["id"],
            file,
        )

        # Extract the complete available text.
        # No character-based truncation.
        original_text = extract_upload_text(
            path
        )

        # Recheck current consent before indexing.
        latest_record = get_profile(
            record["id"],
            current_user.id,
        )

        if latest_record is None:
            abort(403)

        latest_profile = latest_record[
            "profile_data"
        ]

        if not local_processing_allowed(
            latest_profile
        ):
            abort(403)

        # Store the original text and its searchable
        # embeddings in PostgreSQL atomically.
        result = index_document(
            profile_id=record["id"],
            owner_id=current_user.id,
            title=original_filename,
            original_text=original_text,
            source_type="document",
            metadata={
                "original_filename": original_filename,
                "file_extension": path.suffix.lower(),
                "ingestion_method": "web_upload",
            },
            processing_authorized=True,
        )

        # Extract memories automatically after successful indexing.
        # Run separately so the upload request does not wait for Grok.
        from threading import Thread
        from memory_extraction import (
            extract_document_memories,
            find_document,
        )

        uploaded_document = find_document(
            record["id"],
            original_filename,
        )

        if uploaded_document is None:

            app.logger.error(
                "Indexed document could not be found for extraction."
            )

        elif remote_allowed(latest_profile):

            extraction_profile_id = record["id"]
            extraction_owner_id = current_user.id
            extraction_document_id = uploaded_document["id"]
            extraction_chunk_count = result["chunk_count"]

            def process_uploaded_memories():

                try:

                    extract_document_memories(
                        profile_id=extraction_profile_id,
                        owner_id=extraction_owner_id,
                        document_id=extraction_document_id,
                        max_chunks=extraction_chunk_count,
                    )

                except Exception:

                    app.logger.exception(
                        "Automatic memory extraction failed."
                    )

            Thread(
                target=process_uploaded_memories,
                daemon=True,
            ).start()

        else:

            app.logger.info(
                "Document indexed locally; remote extraction disabled."
            )

        # Do not duplicate the complete document
        # inside profile_data JSONB.
        #
        # The document and all searchable chunks
        # now live in PostgreSQL.
        #
        # Core summaries can be refreshed separately
        # through the existing dashboard action.

        flash(
            "Document indexed successfully. "
            f"{result['chunk_count']} searchable "
            "chunks created."
        )

    except ValueError as error:

        flash(f"Upload error: {error}")

    except PermissionError:

        abort(403)

    except Exception:

        app.logger.exception(
            "Document ingestion failed."
        )

        flash(
            "Unable to process or index "
            "the document."
        )

    finally:

        # Remove the temporary uploaded file.
        # The extracted text is preserved in PostgreSQL.
        if path is not None:
            path.unlink(missing_ok=True)

    return redirect(url_for("dashboard"))


# --------------------------------------------------
# Health check
# --------------------------------------------------

@app.route("/health")
def health():

    return {"status": "ok"}, 200


# --------------------------------------------------
# Local development server
# --------------------------------------------------

from personality_view import build_personality_view
from personality_service import start_background_service

start_background_service()
initialize_background_guidance()

from display_score_mirror import start_display_score_publisher
start_display_score_publisher()


# Gunicorn imports webapp. Start after the app and its other services are ready.
if __name__ == "__main__" or os.getenv("RENDER") == "true":
    from discover_refresh import start_discover_refresh
    start_discover_refresh()
    from discover_video_trends import start as start_public_video_feeds
    start_public_video_feeds()


if __name__ == "__main__":
    app.run(
        host="127.0.0.1",
        port=5030,
        debug=False,
    )
