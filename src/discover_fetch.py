"""Bounded external feed retrieval for Discover."""

from urllib.parse import urlparse
from urllib.request import (
    Request,
    build_opener,
    HTTPRedirectHandler,
    ProxyHandler,
)

from discover_collector import MAX_FEED_BYTES


REQUEST_TIMEOUT = 10


class NoRedirect(HTTPRedirectHandler):

    def redirect_request(
        self, req, fp, code, msg, headers, newurl
    ):
        return None


def fetch_feed(url, approved_urls):
    """Retrieve a specifically approved HTTPS feed."""

    if url not in approved_urls:
        raise ValueError("Feed URL is not approved.")

    parsed = urlparse(url)

    if (
        parsed.scheme != "https"
        or not parsed.hostname
        or parsed.username
        or parsed.password
        or parsed.port not in (None, 443)
    ):
        raise ValueError("Invalid feed URL.")

    request = Request(
        url,
        headers={
            "User-Agent": "LegacyDiscover/1.0",
            "Accept": (
                "application/rss+xml, "
                "application/atom+xml, "
                "application/xml, text/xml"
            ),
            "Accept-Encoding": "identity",
        },
    )

    opener = build_opener(
        ProxyHandler({}),
        NoRedirect(),
    )

    with opener.open(
        request,
        timeout=REQUEST_TIMEOUT,
    ) as response:

        declared_size = response.headers.get(
            "Content-Length"
        )

        if declared_size:
            if int(declared_size) > MAX_FEED_BYTES:
                raise ValueError("Feed exceeds size limit.")

        payload = response.read(MAX_FEED_BYTES + 1)

        if len(payload) > MAX_FEED_BYTES:
            raise ValueError("Feed exceeds size limit.")

        return payload
