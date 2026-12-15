"""Independent Discover RSS and Atom collector."""

from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from urllib.parse import urlparse
from xml.etree import ElementTree as ET

ATOM = "{http://www.w3.org/2005/Atom}"
MEDIA = "{http://search.yahoo.com/mrss/}"
YOUTUBE = "{http://www.youtube.com/xml/schemas/2015}"

MAX_ITEMS = 50
MAX_FEED_BYTES = 2_000_000


def valid_url(value):
    if not value:
        return None

    parsed = urlparse(value.strip())

    if parsed.scheme not in ("http", "https"):
        return None

    if not parsed.hostname:
        return None

    return value.strip()


def parse_date(value):
    if not value:
        return None

    try:
        result = datetime.fromisoformat(
            value.replace("Z", "+00:00")
        )
    except ValueError:
        try:
            result = parsedate_to_datetime(value)
        except (ValueError, TypeError, OverflowError):
            return None

    if result.tzinfo is None:
        result = result.replace(tzinfo=timezone.utc)

    return result.astimezone(timezone.utc)


def parse_feed(payload, source_id, content_type="article"):
    if content_type not in ("article", "video"):
        raise ValueError("Unsupported content type.")

    if len(payload) > MAX_FEED_BYTES:
        raise ValueError("Feed exceeds size limit.")

    upper = payload.upper()

    if b"<!DOCTYPE" in upper or b"<!ENTITY" in upper:
        raise ValueError("Unsupported XML declaration.")

    root = ET.fromstring(payload)

    if root.tag == ATOM + "feed":
        entries = root.findall(ATOM + "entry")
        atom = True
        language = root.get(
            "{http://www.w3.org/XML/1998/namespace}lang",
            "und",
        )
    elif root.tag == "rss":
        channel = root.find("channel")
        if channel is None:
            return []

        entries = channel.findall("item")
        atom = False
        language = channel.findtext("language") or "und"
    else:
        raise ValueError("Unsupported feed format.")

    results = []
    seen = set()

    for entry in entries[:MAX_ITEMS]:
        prefix = ATOM if atom else ""

        title = entry.findtext(prefix + "title") or ""

        if atom:
            url = None

            for link in entry.findall(ATOM + "link"):
                if link.get("rel", "alternate") == "alternate":
                    url = link.get("href")
                    break

            external_id = (
                entry.findtext(YOUTUBE + "videoId")
                or entry.findtext(ATOM + "id")
            )

            description = (
                entry.findtext(ATOM + "summary")
                or entry.findtext(ATOM + "content")
                or ""
            )

            published = (
                entry.findtext(ATOM + "published")
                or entry.findtext(ATOM + "updated")
            )
        else:
            url = entry.findtext("link")
            external_id = entry.findtext("guid")
            description = entry.findtext("description") or ""
            published = entry.findtext("pubDate")

        url = valid_url(url)

        if not title.strip() or not url or url in seen:
            continue

        thumbnail = entry.find(".//" + MEDIA + "thumbnail")

        thumbnail_url = (
            valid_url(thumbnail.get("url"))
            if thumbnail is not None
            else None
        )

        if not description:
            description = (
                entry.findtext(".//" + MEDIA + "description")
                or ""
            )

        seen.add(url)

        results.append({
            "source_id": source_id,
            "external_id": external_id or url,
            "content_type": content_type,
            "title": title.strip()[:500],
            "description": description.strip()[:2000],
            "canonical_url": url,
            "thumbnail_url": thumbnail_url,
            "language": language[:35],
            "published_utc": parse_date(published),
        })

    return results
