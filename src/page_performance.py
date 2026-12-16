"""Observational request timing. No application data is recorded."""

from contextlib import contextmanager
from time import perf_counter
from flask import g, request, has_request_context


@contextmanager
def page_timing(name):

    started = perf_counter()

    try:
        yield

    finally:
        if has_request_context():

            spans = getattr(
                g, "legacy_page_timings", None
            )

            if spans is not None:
                spans.append((
                    name,
                    (perf_counter() - started) * 1000
                ))


def install_page_performance(app):

    @app.before_request
    def start_page_timer():

        g.legacy_request_started = perf_counter()
        g.legacy_page_timings = []

    @app.after_request
    def record_page_timer(response):

        started = getattr(
            g, "legacy_request_started", None
        )

        if started is None:
            return response

        elapsed_ms = (perf_counter() - started) * 1000

        response.headers.add(
            "Server-Timing",
            f"app;dur={elapsed_ms:.1f}"
        )

        spans = getattr(
            g, "legacy_page_timings", []
        )

        for name, duration in spans:

            response.headers.add(
                "Server-Timing",
                f"{name};dur={duration:.1f}"
            )

        if elapsed_ms >= 500 and request.endpoint != "static":

            breakdown = " ".join(
                f"{name}={duration:.1f}"
                for name, duration in spans
            )

            app.logger.warning(
                "SLOW_REQUEST endpoint=%s status=%s app_ms=%.1f %s",
                request.endpoint or "unmatched",
                response.status_code,
                elapsed_ms,
                breakdown,
            )

        return response
