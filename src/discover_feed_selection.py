"""Personalized Discover feed selection."""

CATEGORY_IDS = (
    "articles",
    "videos",
    "science_technology",
    "culture_history",
)

MAX_FEED_ITEMS = 100
SUBJECT_CANDIDATE_LIMIT = 50


def select_feeds(ranked, classifications):

    content_by_id = {
        item["content_id"]: item
        for item in ranked
    }

    if len(content_by_id) != len(ranked):
        raise ValueError("Duplicate ranked content IDs.")

    feeds = {}

    for category in CATEGORY_IDS:

        if category in ("articles", "videos"):

            expected_type = (
                "article" if category == "articles"
                else "video"
            )

            selected = [
                item
                for item in ranked
                if item["content_type"] == expected_type
            ]

        else:

            candidates = []

            for content_id, item in content_by_id.items():

                classification = classifications.get(content_id)

                if classification is None:
                    raise ValueError("Missing classification.")

                score = classification["topic_scores"][category]

                candidates.append((score, content_id))

            candidates.sort(
                key=lambda value: value[0],
                reverse=True,
            )

            eligible = {
                content_id
                for _, content_id in candidates[
                    :SUBJECT_CANDIDATE_LIMIT
                ]
            }

            selected = [
                item
                for item in ranked
                if item["content_id"] in eligible
            ]

        feeds[category] = selected[:MAX_FEED_ITEMS]

    return feeds
