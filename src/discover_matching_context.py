"""Prepare existing intelligence for Discover matching."""

MAX_TEXT_LENGTH = 1200


def clean_text(value):

    if not isinstance(value, str):
        return ""

    return " ".join(value.split())[:MAX_TEXT_LENGTH]


def unique_texts(values):

    results = []
    seen = set()

    for value in values:

        text = clean_text(value)
        key = text.casefold()

        if text and key not in seen:
            seen.add(key)
            results.append(text)

    return results


def personality_texts(personality):

    values = []

    for group in personality.get("groups", []):

        for trait in group.get("traits", []):

            if trait.get("score") is None:
                continue

            interpretation = clean_text(
                trait.get("interpretation")
            )

            if interpretation:
                values.append(interpretation)
            # Baseline-only profiles can have scores without a narrative.
            score = trait["score"]
            if score < 40 or score > 60 or (not interpretation and score != 50):
                anchor = clean_text(trait.get("high" if score > 50 else "low"))
                if anchor:
                    values.append(anchor)

            patterns = trait.get("patterns") or []

            if isinstance(patterns, list):
                values.extend(patterns)

    for formulation in personality.get("formulations", []):

        for key, value in formulation.items():

            if key in (
                "id",
                "profile_id",
                "owner_id",
                "formulation_key",
                "framework_version",
                "label",
            ):
                continue

            if isinstance(value, str) and len(value) > 40:
                values.append(value)

    return unique_texts(values)


def guidance_texts(guidance):

    values = []

    for record in guidance:

        question = clean_text(record.get("question"))

        if question:
            values.append(question)

    return unique_texts(values)


def knowledge_texts(knowledge):

    return unique_texts(
        record.get("memory_text")
        for record in knowledge
    )


def build_matching_context(intelligence):

    return {
        "personality": personality_texts(
            intelligence.get("personality") or {}
        ),
        "guidance": guidance_texts(
            intelligence.get("guidance") or []
        ),
        "knowledge": knowledge_texts(
            intelligence.get("knowledge") or []
        ),
        # Reserved for future cognitive integration.
        "cognition": [],
    }
