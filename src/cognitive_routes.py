"""
Legacy Phase VII: Cognitive assessment API.

Authenticated, profile-scoped assessment administration,
historical results and independent privacy controls.
"""

from functools import wraps
from datetime import datetime
from decimal import Decimal

from flask import (
    Blueprint,
    jsonify,
    request,
    session,
)

from flask_login import current_user

from database import get_profile

import cognitive_storage as storage
import cognitive_preferences as preferences

from cognitive_session import SessionStateError
from cognitive_session_state import StateIntegrityError


cognitive_bp = Blueprint(
    "cognitive",
    __name__,
    url_prefix="/api/cognitive",
)


@cognitive_bp.after_request
def prevent_cognitive_caching(response):
    response.headers["Cache-Control"] = "no-store, private"
    return response


def serialize(value):

    if isinstance(value, datetime):
        return value.isoformat()

    if isinstance(value, Decimal):
        return float(value)

    if isinstance(value, dict):
        return {
            key: serialize(item)
            for key, item in value.items()
        }

    if isinstance(value, (list, tuple)):
        return [
            serialize(item)
            for item in value
        ]

    return value


def authorized_profile(
    require_consent=True,
):

    def decorate(function):

        @wraps(function)
        def wrapped(*args, **kwargs):

            if not current_user.is_authenticated:
                return jsonify(
                    error="Authentication required."
                ), 401

            profile_id = session.get("profile_id")

            if not profile_id:
                return jsonify(
                    error="Select a profile first."
                ), 403

            profile = get_profile(
                profile_id,
                current_user.id,
            )

            if profile is None:
                return jsonify(
                    error="Profile access denied."
                ), 403

            data = profile.get("profile_data") or {}
            consent = data.get("consent") or {}

            if (
                require_consent
                and consent.get("has_consent") is not True
            ):
                return jsonify(
                    error="Local processing consent required."
                ), 403

            try:

                response = function(
                    profile_id,
                    current_user.id,
                    *args,
                    **kwargs,
                )

                return jsonify(
                    serialize(response)
                )

            except storage.CognitiveAccessDenied:
                return jsonify(
                    error="Profile or assessment access denied."
                ), 403

            except (
                storage.CognitiveConflict,
                SessionStateError,
            ) as error:
                return jsonify(
                    error=str(error)
                ), 409

            except StateIntegrityError:
                return jsonify(
                    error="Assessment integrity verification failed."
                ), 500

            except ValueError as error:
                return jsonify(
                    error=str(error)
                ), 400

        return wrapped

    return decorate


def boolean_field(name):

    value = request.form.get(name)

    if value not in ("true", "false"):
        raise ValueError(
            name + " must be true or false."
        )

    return value == "true"


def revision_field():

    value = request.form.get("revision")

    if (
        value is None
        or not value.isascii()
        or not value.isdecimal()
        or len(value) > 18
    ):
        raise ValueError(
            "Invalid assessment revision."
        )

    return int(value)


@cognitive_bp.post("/start")
@authorized_profile()
def start(profile_id, owner_id):

    return {
        "assessment": storage.create_assessment(
            profile_id,
            owner_id,
        )
    }


@cognitive_bp.get("/history")
@authorized_profile()
def history(profile_id, owner_id):

    return {
        "assessments": storage.assessment_history(
            profile_id,
            owner_id,
        )
    }


@cognitive_bp.get("/<assessment_id>/status")
@authorized_profile()
def status(
    profile_id,
    owner_id,
    assessment_id,
):

    return {
        "assessment": storage.assessment_status(
            profile_id,
            owner_id,
            assessment_id,
        )
    }


@cognitive_bp.post("/<assessment_id>/action")
@authorized_profile()
def action(
    profile_id,
    owner_id,
    assessment_id,
):

    action_name = request.form.get("action")

    if action_name not in {
        "begin_block",
        "finish_memory_exposure",
        "submit_response",
        "advance",
        "tick",
        "interrupt",
    }:
        raise ValueError(
            "Unknown assessment action."
        )

    result = storage.assessment_action(
        profile_id=profile_id,
        owner_id=owner_id,
        assessment_id=assessment_id,
        expected_revision=revision_field(),
        action=action_name,
        question_id=request.form.get("question_id"),
        selected_option_id=request.form.get(
            "selected_option_id"
        ),
        interruption_reason=request.form.get(
            "interruption_reason"
        ),
    )

    return {
        "assessment": result,
    }


@cognitive_bp.get("/<assessment_id>/results")
@authorized_profile()
def results(
    profile_id,
    owner_id,
    assessment_id,
):

    return {
        "results": storage.assessment_results(
            profile_id,
            owner_id,
            assessment_id,
        )
    }


@cognitive_bp.get("/preferences")
@authorized_profile()
def get_preferences(profile_id, owner_id):

    return {
        "preferences": preferences.get_preferences(
            profile_id,
            owner_id,
        )
    }


@cognitive_bp.post("/preferences/model")
@authorized_profile(require_consent=False)
def model_preferences(profile_id, owner_id):

    return {
        "preferences":
            preferences.set_model_integration(
                profile_id,
                owner_id,
                enabled=boolean_field("enabled"),
                assessment_id=request.form.get(
                    "assessment_id"
                ),
            )
    }


@cognitive_bp.post("/preferences/display")
@authorized_profile(require_consent=False)
def display_preferences(profile_id, owner_id):

    return {
        "preferences":
            preferences.set_display_preferences(
                profile_id,
                owner_id,
                display_on_home=boolean_field(
                    "display_on_home"
                ),
                display_on_cognitive_page=boolean_field(
                    "display_on_cognitive_page"
                ),
                assessment_id=request.form.get(
                    "assessment_id"
                ),
            )
    }


@cognitive_bp.post("/<assessment_id>/delete")
@authorized_profile(require_consent=False)
def delete(
    profile_id,
    owner_id,
    assessment_id,
):

    return preferences.delete_assessment(
        profile_id,
        owner_id,
        assessment_id,
    )


@cognitive_bp.route("/batch-items")
def batch_items():
    form = request.args.get("form", "form_a")

    bank = {
        "form_a": [
            {"id": "a1", "domain": "fluid_reasoning", "question": "Which number comes next: 2, 6, 12, 20, 30, ?", "options": [{"id": "a", "text": "40"}, {"id": "b", "text": "42"}, {"id": "c", "text": "44"}, {"id": "d", "text": "46"}], "correct_id": "b", "target_seconds": 30},
            {"id": "a2", "domain": "fluid_reasoning", "question": "If all Bloops are Razzies and all Razzies are Lazzies, are all Bloops definitely Lazzies?", "options": [{"id": "a", "text": "Yes"}, {"id": "b", "text": "No"}, {"id": "c", "text": "Only some"}, {"id": "d", "text": "Cannot tell"}], "correct_id": "a", "target_seconds": 25},
            {"id": "a3", "domain": "fluid_reasoning", "question": "Complete the pattern: triangle, circle, square, triangle, circle, ?", "options": [{"id": "a", "text": "Triangle"}, {"id": "b", "text": "Circle"}, {"id": "c", "text": "Square"}, {"id": "d", "text": "Diamond"}], "correct_id": "c", "target_seconds": 20},
            {"id": "a4", "domain": "fluid_reasoning", "question": "Which number is even: 3, 5, 7, 9, 11, 14", "options": [{"id": "a", "text": "3"}, {"id": "b", "text": "9"}, {"id": "c", "text": "11"}, {"id": "d", "text": "14"}], "correct_id": "d", "target_seconds": 20},
            {"id": "a5", "domain": "visual_spatial", "question": "A cube is painted on all sides then cut into 27 smaller cubes. How many small cubes have exactly 2 painted faces?", "options": [{"id": "a", "text": "6"}, {"id": "b", "text": "8"}, {"id": "c", "text": "12"}, {"id": "d", "text": "4"}], "correct_id": "c", "target_seconds": 25},
            {"id": "a6", "domain": "visual_spatial", "question": "Which shape has the most sides?", "options": [{"id": "a", "text": "Triangle"}, {"id": "b", "text": "Square"}, {"id": "c", "text": "Pentagon"}, {"id": "d", "text": "Hexagon"}], "correct_id": "d", "target_seconds": 15},
            {"id": "a7", "domain": "visual_spatial", "question": "If you rotate the letter b 180 degrees, what does it most closely resemble?", "options": [{"id": "a", "text": "d"}, {"id": "b", "text": "p"}, {"id": "c", "text": "q"}, {"id": "d", "text": "b"}], "correct_id": "c", "target_seconds": 20},
            {"id": "a8", "domain": "visual_spatial", "question": "How many corners does a rectangular box have?", "options": [{"id": "a", "text": "6"}, {"id": "b", "text": "8"}, {"id": "c", "text": "10"}, {"id": "d", "text": "12"}], "correct_id": "b", "target_seconds": 15},
            {"id": "a9", "domain": "verbal_comprehension", "question": "Book is to reading as fork is to:", "options": [{"id": "a", "text": "Drawing"}, {"id": "b", "text": "Writing"}, {"id": "c", "text": "Eating"}, {"id": "d", "text": "Cooking"}], "correct_id": "c", "target_seconds": 15},
            {"id": "a10", "domain": "verbal_comprehension", "question": "Which word is the opposite of scarce?", "options": [{"id": "a", "text": "Rare"}, {"id": "b", "text": "Abundant"}, {"id": "c", "text": "Limited"}, {"id": "d", "text": "Small"}], "correct_id": "b", "target_seconds": 15},
            {"id": "a11", "domain": "verbal_comprehension", "question": "Which word does not belong: apple, banana, carrot, grape", "options": [{"id": "a", "text": "Apple"}, {"id": "b", "text": "Banana"}, {"id": "c", "text": "Carrot"}, {"id": "d", "text": "Grape"}], "correct_id": "c", "target_seconds": 15},
            {"id": "a12", "domain": "verbal_comprehension", "question": "A benevolent person is best described as:", "options": [{"id": "a", "text": "Cruel"}, {"id": "b", "text": "Kind"}, {"id": "c", "text": "Careless"}, {"id": "d", "text": "Strict"}], "correct_id": "b", "target_seconds": 15},
            {"id": "a13", "domain": "quantitative_reasoning", "question": "What is 15 percent of 80?", "options": [{"id": "a", "text": "10"}, {"id": "b", "text": "12"}, {"id": "c", "text": "15"}, {"id": "d", "text": "8"}], "correct_id": "b", "target_seconds": 20},
            {"id": "a14", "domain": "quantitative_reasoning", "question": "A shirt costs 40 dollars after a 20 percent discount. What was the original price?", "options": [{"id": "a", "text": "48"}, {"id": "b", "text": "50"}, {"id": "c", "text": "60"}, {"id": "d", "text": "45"}], "correct_id": "b", "target_seconds": 25},
            {"id": "a15", "domain": "quantitative_reasoning", "question": "Which is larger: 3/4 or 5/8?", "options": [{"id": "a", "text": "3/4"}, {"id": "b", "text": "5/8"}, {"id": "c", "text": "Equal"}, {"id": "d", "text": "Cannot tell"}], "correct_id": "a", "target_seconds": 20},
            {"id": "a16", "domain": "quantitative_reasoning", "question": "A car travels 60 miles in 1.5 hours. What is its average speed in miles per hour?", "options": [{"id": "a", "text": "30"}, {"id": "b", "text": "40"}, {"id": "c", "text": "45"}, {"id": "d", "text": "50"}], "correct_id": "b", "target_seconds": 20},
            {"id": "a17", "domain": "working_memory", "question": "What is this sequence reversed: 7, 2, 9, 4", "options": [{"id": "a", "text": "4, 9, 2, 7"}, {"id": "b", "text": "7, 2, 9, 4"}, {"id": "c", "text": "9, 4, 7, 2"}, {"id": "d", "text": "2, 7, 4, 9"}], "correct_id": "a", "target_seconds": 20},
            {"id": "a18", "domain": "working_memory", "question": "The colors are red, blue, green. What was the second color?", "options": [{"id": "a", "text": "Red"}, {"id": "b", "text": "Blue"}, {"id": "c", "text": "Green"}, {"id": "d", "text": "Yellow"}], "correct_id": "b", "target_seconds": 15},
            {"id": "a19", "domain": "working_memory", "question": "Start with 5 and 8. Add 3 to the first and subtract 1 from the second. What do you get?", "options": [{"id": "a", "text": "8, 7"}, {"id": "b", "text": "8, 9"}, {"id": "c", "text": "2, 7"}, {"id": "d", "text": "5, 7"}], "correct_id": "a", "target_seconds": 20},
            {"id": "a20", "domain": "working_memory", "question": "The letters are K, M, P, T. Which comes third?", "options": [{"id": "a", "text": "K"}, {"id": "b", "text": "M"}, {"id": "c", "text": "P"}, {"id": "d", "text": "T"}], "correct_id": "c", "target_seconds": 15},
            {"id": "a21", "domain": "processing_speed", "question": "Which pair is identical: 4829 and 4829, or 4829 and 4929?", "options": [{"id": "a", "text": "First pair"}, {"id": "b", "text": "Second pair"}, {"id": "c", "text": "Both"}, {"id": "d", "text": "Neither"}], "correct_id": "a", "target_seconds": 10},
            {"id": "a22", "domain": "processing_speed", "question": "How many times does the letter e appear in: The quick brown fox", "options": [{"id": "a", "text": "1"}, {"id": "b", "text": "2"}, {"id": "c", "text": "3"}, {"id": "d", "text": "4"}], "correct_id": "a", "target_seconds": 15},
            {"id": "a23", "domain": "processing_speed", "question": "Which number appears twice: 3, 7, 2, 7, 5, 1", "options": [{"id": "a", "text": "3"}, {"id": "b", "text": "5"}, {"id": "c", "text": "7"}, {"id": "d", "text": "2"}], "correct_id": "c", "target_seconds": 10},
            {"id": "a24", "domain": "processing_speed", "question": "Are these spelled the same: colour and color?", "options": [{"id": "a", "text": "Yes"}, {"id": "b", "text": "No"}, {"id": "c", "text": "Only in some countries"}, {"id": "d", "text": "Cannot tell"}], "correct_id": "b", "target_seconds": 10},
            {"id": "a25", "domain": "fluid_reasoning", "question": "If the 1st is a Monday, what day of the week is the 15th?", "options": [{"id": "a", "text": "Monday"}, {"id": "b", "text": "Tuesday"}, {"id": "c", "text": "Sunday"}, {"id": "d", "text": "Wednesday"}], "correct_id": "a", "target_seconds": 20},
        ],
        "form_b": [
            {"id": "b1", "domain": "fluid_reasoning", "question": "Which number comes next: 1, 4, 9, 16, 25, ?", "options": [{"id": "a", "text": "30"}, {"id": "b", "text": "36"}, {"id": "c", "text": "49"}, {"id": "d", "text": "32"}], "correct_id": "b", "target_seconds": 25},
            {"id": "b2", "domain": "fluid_reasoning", "question": "All cats are animals. Some animals are pets. Based only on these statements, are any cats necessarily pets?", "options": [{"id": "a", "text": "Yes"}, {"id": "b", "text": "None are pets"}, {"id": "c", "text": "All are pets"}, {"id": "d", "text": "Cannot tell"}], "correct_id": "d", "target_seconds": 25},
            {"id": "b3", "domain": "fluid_reasoning", "question": "Complete the sequence: 5, 10, 20, 40, ?", "options": [{"id": "a", "text": "60"}, {"id": "b", "text": "80"}, {"id": "c", "text": "70"}, {"id": "d", "text": "50"}], "correct_id": "b", "target_seconds": 20},
            {"id": "b4", "domain": "fluid_reasoning", "question": "Which shape is three-dimensional: square, circle, triangle, sphere", "options": [{"id": "a", "text": "Square"}, {"id": "b", "text": "Circle"}, {"id": "c", "text": "Triangle"}, {"id": "d", "text": "Sphere"}], "correct_id": "d", "target_seconds": 15},
            {"id": "b5", "domain": "visual_spatial", "question": "How many faces does a cube have?", "options": [{"id": "a", "text": "4"}, {"id": "b", "text": "6"}, {"id": "c", "text": "8"}, {"id": "d", "text": "12"}], "correct_id": "b", "target_seconds": 10},
            {"id": "b6", "domain": "visual_spatial", "question": "If you fold a piece of paper in half twice, how many layers do you have?", "options": [{"id": "a", "text": "2"}, {"id": "b", "text": "3"}, {"id": "c", "text": "4"}, {"id": "d", "text": "6"}], "correct_id": "c", "target_seconds": 15},
            {"id": "b7", "domain": "visual_spatial", "question": "Which of these is a right angle?", "options": [{"id": "a", "text": "45 degrees"}, {"id": "b", "text": "90 degrees"}, {"id": "c", "text": "180 degrees"}, {"id": "d", "text": "360 degrees"}], "correct_id": "b", "target_seconds": 10},
            {"id": "b8", "domain": "visual_spatial", "question": "How many sides does a triangle have?", "options": [{"id": "a", "text": "2"}, {"id": "b", "text": "3"}, {"id": "c", "text": "4"}, {"id": "d", "text": "5"}], "correct_id": "b", "target_seconds": 5},
            {"id": "b9", "domain": "verbal_comprehension", "question": "Hot is to cold as up is to:", "options": [{"id": "a", "text": "Down"}, {"id": "b", "text": "Left"}, {"id": "c", "text": "High"}, {"id": "d", "text": "Over"}], "correct_id": "a", "target_seconds": 10},
            {"id": "b10", "domain": "verbal_comprehension", "question": "Which word means the same as rapid?", "options": [{"id": "a", "text": "Slow"}, {"id": "b", "text": "Fast"}, {"id": "c", "text": "Careful"}, {"id": "d", "text": "Heavy"}], "correct_id": "b", "target_seconds": 10},
            {"id": "b11", "domain": "verbal_comprehension", "question": "Which does not belong: dog, cat, fish, car", "options": [{"id": "a", "text": "Dog"}, {"id": "b", "text": "Cat"}, {"id": "c", "text": "Fish"}, {"id": "d", "text": "Car"}], "correct_id": "d", "target_seconds": 10},
            {"id": "b12", "domain": "verbal_comprehension", "question": "A verbose person tends to use:", "options": [{"id": "a", "text": "Few words"}, {"id": "b", "text": "Many words"}, {"id": "c", "text": "No words"}, {"id": "d", "text": "Wrong words"}], "correct_id": "b", "target_seconds": 15},
            {"id": "b13", "domain": "quantitative_reasoning", "question": "What is 25 percent of 200?", "options": [{"id": "a", "text": "25"}, {"id": "b", "text": "50"}, {"id": "c", "text": "75"}, {"id": "d", "text": "100"}], "correct_id": "b", "target_seconds": 15},
            {"id": "b14", "domain": "quantitative_reasoning", "question": "If 3 apples cost 1.50 dollars, how much do 5 apples cost?", "options": [{"id": "a", "text": "2.00"}, {"id": "b", "text": "2.50"}, {"id": "c", "text": "3.00"}, {"id": "d", "text": "1.50"}], "correct_id": "b", "target_seconds": 20},
            {"id": "b15", "domain": "quantitative_reasoning", "question": "Which is smaller: 1/3 or 1/4?", "options": [{"id": "a", "text": "1/3"}, {"id": "b", "text": "1/4"}, {"id": "c", "text": "Equal"}, {"id": "d", "text": "Cannot tell"}], "correct_id": "b", "target_seconds": 10},
            {"id": "b16", "domain": "quantitative_reasoning", "question": "A train travels 120 miles in 2 hours. What is its speed in miles per hour?", "options": [{"id": "a", "text": "40"}, {"id": "b", "text": "50"}, {"id": "c", "text": "60"}, {"id": "d", "text": "70"}], "correct_id": "c", "target_seconds": 15},
            {"id": "b17", "domain": "working_memory", "question": "What is this sequence reversed: 3, 8, 1, 6", "options": [{"id": "a", "text": "6, 1, 8, 3"}, {"id": "b", "text": "3, 8, 1, 6"}, {"id": "c", "text": "1, 6, 3, 8"}, {"id": "d", "text": "8, 3, 6, 1"}], "correct_id": "a", "target_seconds": 15},
            {"id": "b18", "domain": "working_memory", "question": "The trees are oak, pine, maple. What was first?", "options": [{"id": "a", "text": "Pine"}, {"id": "b", "text": "Maple"}, {"id": "c", "text": "Oak"}, {"id": "d", "text": "Birch"}], "correct_id": "c", "target_seconds": 10},
            {"id": "b19", "domain": "working_memory", "question": "Add 2 to each of these numbers: 4, 7. What is the result?", "options": [{"id": "a", "text": "6, 9"}, {"id": "b", "text": "2, 5"}, {"id": "c", "text": "4, 7"}, {"id": "d", "text": "8, 14"}], "correct_id": "a", "target_seconds": 15},
            {"id": "b20", "domain": "working_memory", "question": "The letters are X, Y, Z, W. Which is second?", "options": [{"id": "a", "text": "X"}, {"id": "b", "text": "Y"}, {"id": "c", "text": "Z"}, {"id": "d", "text": "W"}], "correct_id": "b", "target_seconds": 10},
            {"id": "b21", "domain": "processing_speed", "question": "Which pair matches: 7391 and 7391, or 7391 and 7931?", "options": [{"id": "a", "text": "First"}, {"id": "b", "text": "Second"}, {"id": "c", "text": "Both"}, {"id": "d", "text": "Neither"}], "correct_id": "a", "target_seconds": 8},
            {"id": "b22", "domain": "processing_speed", "question": "How many times does the letter s appear in success?", "options": [{"id": "a", "text": "2"}, {"id": "b", "text": "3"}, {"id": "c", "text": "4"}, {"id": "d", "text": "1"}], "correct_id": "b", "target_seconds": 10},
            {"id": "b23", "domain": "processing_speed", "question": "Which number is repeated: 4, 9, 2, 9, 6", "options": [{"id": "a", "text": "4"}, {"id": "b", "text": "2"}, {"id": "c", "text": "9"}, {"id": "d", "text": "6"}], "correct_id": "c", "target_seconds": 8},
            {"id": "b24", "domain": "processing_speed", "question": "Are these words spelled identically: their and there?", "options": [{"id": "a", "text": "Same"}, {"id": "b", "text": "Different"}, {"id": "c", "text": "Identical except capitalization"}, {"id": "d", "text": "Unclear"}], "correct_id": "b", "target_seconds": 8},
            {"id": "b25", "domain": "quantitative_reasoning", "question": "What is half of 86?", "options": [{"id": "a", "text": "42"}, {"id": "b", "text": "43"}, {"id": "c", "text": "44"}, {"id": "d", "text": "41"}], "correct_id": "b", "target_seconds": 10},
        ],
    }

    items = bank.get(form, bank["form_a"])
    return jsonify({"success": True, "items": items})


@cognitive_bp.route("/batch-progress", methods=["GET"])
def batch_progress():
    from database import database_connection
    from cognitive_batch_scoring import (
        load_and_average_for_profile,
        experimental_iq,
    )

    profile_id = session.get("profile_id")
    owner_id = current_user.id if current_user.is_authenticated else None

    if not profile_id or not owner_id:
        return jsonify({"success": False}), 401

    with database_connection() as conn:
        with conn.cursor() as cur:
            cur.execute("""
                SELECT DISTINCT a.form_id
                FROM cognitive_assessments a
                JOIN cognitive_assessment_results r
                  ON r.assessment_id = a.id
                 AND r.profile_id = a.profile_id
                JOIN profiles p ON p.id = a.profile_id
                WHERE a.profile_id = %s
                  AND p.owner_id = %s
                  AND a.instrument_id = 'legacy_cognitive_batch'
                  AND a.status = 'completed'
                  AND r.scoring_version = 2
                  AND r.reporting_status = 'experimental_raw'
            """, (profile_id, owner_id))

            completed = [
                row["form_id"] for row in cur.fetchall()
            ]

    averaged = load_and_average_for_profile(
        profile_id, owner_id
    )

    return jsonify({
        "success": True,
        "completed_forms": completed,
        "batch_count": averaged["batch_count"] if averaged else 0,
        "experimental_iq": experimental_iq(
            averaged["weighted"]
        ) if averaged else None,
        "domain_scores": averaged["domain_scores"] if averaged else {},
        "next_form": (
            "form_a" if "form_a" not in completed
            else "form_b" if "form_b" not in completed
            else None
        ),
    })


@cognitive_bp.route("/batch-complete", methods=["POST"])
def batch_complete():
    data = request.get_json(force=True)
    form_id = data.get("form_id", "form_a")
    items = data.get("items", [])

    from cognitive_batch_scoring import (
        score_batch,
        load_and_average_for_profile,
        experimental_iq,
    )
    from cognitive_storage import store_batch_result

    scored = score_batch(items)

    profile_id = session.get("profile_id")
    owner_id = current_user.id if current_user.is_authenticated else None

    if not profile_id or not owner_id:
        return jsonify({"success": False, "error": "Authentication required."}), 401

    averaged = None
    if profile_id and owner_id:
        store_batch_result(
            assessment_id=f"batch_{form_id}_{profile_id[:8]}",
            profile_id=profile_id,
            owner_id=owner_id,
            form_id=form_id,
            items=items,
        )
        averaged = load_and_average_for_profile(
            profile_id, owner_id
        )

    return jsonify({
        "success": True,
        "weighted": averaged["weighted"] if averaged else scored["weighted"],
        "corrected": averaged["corrected"] if averaged else scored["corrected"],
        "domain_scores": averaged["domain_scores"] if averaged else {},
        "batch_count": averaged["batch_count"] if averaged else 1,
        "experimental_iq": experimental_iq(
            averaged["weighted"] if averaged
            else scored["weighted"]
        ),
        "individual_iq": scored["experimental_iq"],
    })