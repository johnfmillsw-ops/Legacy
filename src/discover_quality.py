"""Independent content quality validation for Discover."""

import re
from html import unescape
from html.parser import HTMLParser
from urllib.parse import urlsplit


class TextExtractor(HTMLParser):

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts = []

    def handle_data(self, data):
        self.parts.append(data)


def clean_text(value):

    if not isinstance(value, str):
        return ""

    parser = TextExtractor()
    parser.feed(unescape(value))
    parser.close()

    return " ".join(" ".join(parser.parts).split())


def valid_url(value):

    if not isinstance(value, str):
        return False

    try:
        parsed = urlsplit(value)

        return (
            parsed.scheme == "https"
            and bool(parsed.hostname)
            and parsed.username is None
            and parsed.password is None
            and parsed.port in (None, 443)
            and not any(char.isspace() for char in value)
        )

    except ValueError:
        return False


PROMOTIONAL_PATTERNS = (
    r"\bpaid content\b",
    r"\bpaid partnership\b",
    r"\bsponsored content\b",
    r"\bsponsored by\b",
    r"^presented by\b",
    r"^advertisement\b",
    r"^advertorial\b",
    r"#ad\b",
    r"#sponsored\b",
)


def validate_content(item):

    title = clean_text(item.get("title"))
    description = clean_text(item.get("description"))

    if item.get("content_type") not in ("article", "video"):
        return False, "unsupported_content_type"

    if len(title) < 8:
        return False, "insufficient_title"

    if not valid_url(item.get("canonical_url")):
        return False, "invalid_url"

    for pattern in PROMOTIONAL_PATTERNS:

        if re.search(pattern, title, re.IGNORECASE):
            return False, "promotional_content"

        if re.search(pattern, description[:300], re.IGNORECASE):
            return False, "promotional_content"

    if len(title.split()) < 3 and len(description) < 30:
        return False, "insufficient_metadata"

    return True, "eligible"


def prepare_content(item):

    eligible, reason = validate_content(item)

    if not eligible:
        return None, reason

    result = dict(item)

    result["title"] = clean_text(item.get("title"))[:500]
    result["description"] = clean_text(
        item.get("description")
    )[:2000]

    if not valid_url(result.get("thumbnail_url")):
        result["thumbnail_url"] = None

    return result, "eligible"
