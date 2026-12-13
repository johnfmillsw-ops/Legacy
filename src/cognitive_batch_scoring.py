"""
Scoring for 25-item cognitive batches.

Applies accuracy, guessing correction (4 options),
and timing weight. No artificial ceiling.
"""

from cognitive_framework import ASSESSMENT_BLUEPRINT


def guessing_correction(correct, total, options=4):
    """
    Standard correction for multiple choice.
    Expected score for pure guessing is near zero.
    """
    if total <= 0:
        return 0.0
    penalty = 1.0 / (options - 1)
    corrected = correct - penalty * (total - correct)
    return max(0.0, corrected)


def timing_weight(response_seconds, target_seconds, floor=0.4):
    """
    Full weight if answered within target.
    Linear taper after that, down to floor.
    Wrong answers receive no credit regardless of speed.
    """
    if response_seconds <= target_seconds:
        return 1.0
    over = response_seconds - target_seconds
    taper = max(0.0, 1.0 - (over / (target_seconds * 2)))
    return max(floor, taper)


def score_item(correct, response_seconds, target_seconds, options=4):
    """
    Returns weighted score for a single item.
    Only correct answers receive credit.
    """
    if not correct:
        return 0.0
    weight = timing_weight(response_seconds, target_seconds)
    return weight


def score_batch(items):
    """
    items: list of dicts with keys:
        correct (bool),
        response_seconds (float),
        target_seconds (float),
        domain (str)

    Returns:
        {
            "raw_correct": int,
            "corrected": float,
            "weighted": float,
            "domain_scores": {domain: float},
            "item_count": int
        }
    """
    if not items:
        return {
            "raw_correct": 0,
            "corrected": 0.0,
            "weighted": 0.0,
            "domain_scores": {},
            "item_count": 0,
        }

    raw_correct = sum(1 for i in items if i.get("correct"))
    total = len(items)
    options = ASSESSMENT_BLUEPRINT.get("options_per_item", 4)

    corrected = guessing_correction(raw_correct, total, options)

    weighted_sum = 0.0
    domain_raw = {}

    for item in items:
        domain = item.get("domain", "unknown")
        domain_raw.setdefault(domain, {"correct": 0, "total": 0, "weighted": 0.0})
        domain_raw[domain]["total"] += 1

        if item.get("correct"):
            domain_raw[domain]["correct"] += 1
            w = timing_weight(
                item.get("response_seconds", 0),
                item.get("target_seconds", 30),
            )
            weighted_sum += w
            domain_raw[domain]["weighted"] += w

    domain_scores = {}
    for domain, data in domain_raw.items():
        domain_scores[domain] = guessing_correction(
            data["correct"], data["total"], options
        )

    return {
        "raw_correct": raw_correct,
        "corrected": round(corrected, 2),
        "weighted": round(weighted_sum, 2),
        "domain_scores": domain_scores,
        "item_count": total,
    }


def average_batches(batch_results):
    """
    Average multiple batch results.
    Does not replace prior results; only aggregates.
    """
    if not batch_results:
        return None

    n = len(batch_results)
    avg_corrected = sum(b.get("corrected", 0) for b in batch_results) / n
    avg_weighted = sum(b.get("weighted", 0) for b in batch_results) / n

    all_domains = set()
    for b in batch_results:
        all_domains.update(b.get("domain_scores", {}).keys())

    avg_domains = {}
    for domain in all_domains:
        vals = [
            b.get("domain_scores", {}).get(domain, 0)
            for b in batch_results
        ]
        avg_domains[domain] = round(sum(vals) / len(vals), 2)

    return {
        "batch_count": n,
        "corrected": round(avg_corrected, 2),
        "weighted": round(avg_weighted, 2),
        "domain_scores": avg_domains,
    }


def load_and_average_for_profile(profile_id, owner_id):
    """
    Load all completed batch results for a profile
    and return the averaged scores.
    Uses existing cognitive_assessment_results table.
    """
    from database import database_connection

    with database_connection() as connection:
        with connection.cursor() as cursor:
            cursor.execute("""
                SELECT
                    r.domain_results,
                    r.estimated_iq,
                    a.form_id,
                    a.completed_utc
                FROM cognitive_assessment_results r
                JOIN cognitive_assessments a
                  ON a.id = r.assessment_id
                WHERE a.profile_id = %s
                  AND a.status = 'completed'
                  AND a.form_id IN ('form_a', 'form_b')
                ORDER BY a.completed_utc ASC
            """, (profile_id,))

            rows = cursor.fetchall()

    if not rows:
        return None

    batch_results = []
    for row in rows:
        domain_scores = row["domain_results"] or {}
        batch_results.append({
            "corrected": float(row["estimated_iq"] or 0),
            "weighted": float(row["estimated_iq"] or 0),
            "domain_scores": domain_scores,
        })

    return average_batches(batch_results)