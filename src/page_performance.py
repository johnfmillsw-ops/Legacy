"""Observational request timing. No application data is recorded."""

from time import perf_counter
from flask import g, request


def install_page_performance(app):

    @app.before_request
    def start_page_timer():
        g.legacy_request_started = perf_counter()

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

        if elapsed_ms >= 500 and request.endpoint != "static":
            app.logger.warning(
                "SLOW_REQUEST endpoint=%s status=%s app_ms=%.1f",
                request.endpoint or "unmatched",
                response.status_code,
                elapsed_ms,
            )

        return response
