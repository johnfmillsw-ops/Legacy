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


def experimental_iq(weighted, total=25):
    """Uncalibrated IQ-scale performance index."""
    if total <= 0:
        raise ValueError("No assessment items.")

    performance = max(0.0, min(1.0, weighted / total))

    # Assumed midpoint: 50% adjusted performance.
    # Assumed scale: 20 percentage points per 15 IQ points.
    return round(100 + 15 * ((performance - 0.5) / 0.2), 2)


def score_batch(items):
    if not items:
        raise ValueError("No assessment items.")

    raw_correct = 0
    weighted_sum = 0.0
    domain_raw = {}

    for item in items:
        domain = item["domain"]
        correct = item.get("correct") is True

        response = float(item["response_seconds"])
        target = float(item["target_seconds"])

        if not 0 <= response <= 30 or target <= 0:
            raise ValueError("Invalid response timing.")

        data = domain_raw.setdefault(
            domain, {"total": 0, "weighted": 0.0}
        )

        data["total"] += 1

        if correct:
            raw_correct += 1
            weight = timing_weight(response, target)
        else:
            weight = -1.0 / 3.0

        weighted_sum += weight
        data["weighted"] += weight

    weighted = max(0.0, weighted_sum)

    domain_scores = {
        domain: round(max(0.0, data["weighted"]), 2)
        for domain, data in domain_raw.items()
    }

    return {
        "raw_correct": raw_correct,
        "corrected": round(
            guessing_correction(raw_correct, len(items)), 2
        ),
        "weighted": round(weighted, 2),
        "domain_scores": domain_scores,
        "item_count": len(items),
        "experimental_iq": experimental_iq(
            weighted, len(items)
        ),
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
    """Average completed assessments from the new batch system."""

    from database import database_connection

    with database_connection() as connection:
        with connection.cursor() as cursor:
            cursor.execute("""
                SELECT
                    r.domain_results,
                    r.scoring_methodology
                FROM cognitive_assessment_results r
                JOIN cognitive_assessments a
                  ON a.id = r.assessment_id
                 AND a.profile_id = r.profile_id
                JOIN profiles p
                  ON p.id = a.profile_id
                WHERE a.profile_id = %s
                  AND p.owner_id = %s
                  AND a.status = 'completed'
                  AND a.instrument_id = 'legacy_cognitive_batch'
                  AND r.reporting_status = 'experimental_raw'
                  AND r.scoring_version = 2
                  AND a.form_id IN ('form_a', 'form_b')
                ORDER BY a.completed_utc ASC
            """, (profile_id, owner_id))

            rows = cursor.fetchall()

    if not rows:
        return None

    batch_results = []

    for row in rows:
        methodology = row["scoring_methodology"]
        domains = row["domain_results"]

        batch_results.append({
            "corrected": float(methodology["corrected"]),
            "weighted": float(methodology["weighted"]),
            "domain_scores": {
                domain: round(
                    100 * float(value["raw_score"])
                    / value["item_count"], 2
                )
                for domain, value in domains.items()
                if value["item_count"] > 0
            },
        })

    return average_batches(batch_results)
