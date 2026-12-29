"""Prepare shared portraits and question banks for the agreed roster.

Run on the designated Render service. Status mode is read-only. Generation is
explicit, uses the existing asset leases and daily cap, and never retries a
failed or ambiguous provider request automatically.
"""
import argparse
import os
import sys

from database import database_connection
from philosopher_catalog import CatalogUnavailable, find_philosopher
from philosopher_catalog_bootstrap import RENDER_SERVICE_ID, initialize_curated_catalog
from philosopher_catalog_preparation import daily_limit, figure_status, prepare_asset
from philosopher_curated_roster import ROSTER


def _figures():
    figures = []
    with database_connection() as conn:
        for name, qid, _aliases, _guidance in ROSTER:
            figure = find_philosopher(conn, name) or find_philosopher(conn, "wd-" + qid.lower())
            if not figure:
                raise CatalogUnavailable("Agreed philosopher missing from the catalog: " + name)
            figures.append((name, figure["id"]))
    return figures


def _status(figures):
    with database_connection() as conn:
        return [(name, identifier, figure_status(conn, identifier)) for name, identifier in figures]


def _authorize_admin(_conn):
    # This module has no HTTP route. The Render shell is the admin boundary.
    return None


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--generate", action="store_true",
                        help="Authorize paid generation of missing shared assets.")
    parser.add_argument("--daily-limit", type=int,
                        help="Process-only global daily cap, between 1 and 120.")
    parser.add_argument("--image-model", default="grok-imagine-image-2.0",
                        help="Image model for this run only.")
    parser.add_argument("--question-model", help="Override the existing Legacy text model for this run.")
    args = parser.parse_args()
    if os.environ.get("RENDER_SERVICE_ID") != RENDER_SERVICE_ID or not os.environ.get("DATABASE_URL"):
        parser.error("Run in the designated Legacy Render service shell with DATABASE_URL set.")
    if args.daily_limit is not None and not 1 <= args.daily_limit <= 120:
        parser.error("--daily-limit must be between 1 and 120.")
    if not args.generate and args.daily_limit is not None:
        parser.error("--daily-limit requires --generate.")

    if args.generate:
        if not os.environ.get("XAI_API_KEY"):
            parser.error("XAI_API_KEY is missing. No generation was started.")
        try:
            from PIL import Image  # noqa: F401
            from llm import _get_client
            _get_client()
        except (ImportError, RuntimeError) as exc:
            parser.error("Provider or image dependency unavailable: " + type(exc).__name__)
        os.environ["LEGACY_PHILOSOPHER_ASSET_GENERATION_ENABLED"] = "true"
        os.environ["LEGACY_PHILOSOPHER_IMAGE_MODEL"] = args.image_model
        os.environ["LEGACY_PHILOSOPHER_API_BASE_URL"] = "https://api.grok.com/v1"
        if args.question_model:
            os.environ["LEGACY_PHILOSOPHER_QUESTION_MODEL"] = args.question_model
        if args.daily_limit is not None:
            os.environ["LEGACY_PHILOSOPHER_ASSET_DAILY_LIMIT"] = str(args.daily_limit)
        try:
            limit = daily_limit()
        except PermissionError as exc:
            parser.error(str(exc))
        if not initialize_curated_catalog(allow_write=True):
            raise SystemExit("Catalog setup failed. No generation was started.")

    figures = _figures()
    rows = _status(figures)
    print("Portraits ready:", sum(bool(s["portrait_ready"]) for _, _, s in rows), "/", len(rows), flush=True)
    print("Question banks ready:", sum(bool(s["guided_ready"]) for _, _, s in rows), "/", len(rows), flush=True)
    if not args.generate:
        for name, _, status in rows:
            missing = [kind for kind, key in (("portrait", "portrait_ready"),
                                               ("questions", "guided_ready")) if not status[key]]
            if missing:
                print(name + ": " + ", ".join(missing))
        print("Read-only status. Use --generate to prepare missing assets.")
        return 0

    print("Paid generation enabled. Shared daily cap:", limit, "Image model:", args.image_model, flush=True)
    # Prepare every portrait first so the visible catalog gains thumbnails promptly.
    for kind, ready_key in (("portrait", "portrait_ready"), ("questions", "guided_ready")):
        for name, identifier, status in _status(figures):
            if status[ready_key]:
                continue
            print("Preparing", kind, "for", name, flush=True)
            try:
                result = prepare_asset(database_connection, identifier, kind, _authorize_admin, True)
            except (CatalogUnavailable, PermissionError, ValueError) as exc:
                print("Stopped:", str(exc), flush=True)
                print("Check the asset state before resuming. Failed or ambiguous requests are not retried.",
                      flush=True)
                return 1
            if result["status"] != "available":
                print("Stopped:", name, kind, result["status"], flush=True)
                print("Review the existing asset state before resuming.", flush=True)
                return 1

    rows = _status(figures)
    incomplete = [name for name, _, status in rows
                  if not status["portrait_ready"] or not status["guided_ready"]]
    if incomplete:
        print("Still incomplete:", ", ".join(incomplete), flush=True)
        return 1
    print("All", len(rows), "portraits and question banks are ready and shared globally.", flush=True)
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        print("Stopped. Existing saved assets are preserved. Check in-progress assets before resuming.",
              file=sys.stderr)
        sys.exit(130)
