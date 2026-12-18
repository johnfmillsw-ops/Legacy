"""Explicit local-only voice foundation operations.

No action is taken on import or web app startup. Tokens and voice IDs are
never printed. Preview is the only action that contacts ElevenLabs.
"""

import argparse
from contextlib import contextmanager
import os
from pathlib import Path
from uuid import uuid4

from dotenv import load_dotenv, find_dotenv
import psycopg
from psycopg.conninfo import conninfo_to_dict, make_conninfo
from psycopg.rows import dict_row

from voice_access import voice_playback_allowed
from voice_profiles import (
    VoiceAllowanceExceeded, disable_profile_voice, enroll_existing_voice,
    reserve_voice_usage, voice_profile_status,
)

HERE = Path(__file__).resolve().parent
LOCAL_DB = "legacy_intelligence"
PREVIEW_TEXT = (
    "Hello. This is a preview of my Legacy voice. "
    "My voice helps bring my stories and experiences to life."
)


@contextmanager
def verified_local_connection():
    load_dotenv(find_dotenv(usecwd=True))
    dsn = os.environ.get("DATABASE_URL", "")
    if not dsn:
        raise SystemExit("STOP: DATABASE_URL is not configured.")
    try:
        cfg = conninfo_to_dict(dsn)
    except (ValueError, psycopg.Error):
        raise SystemExit("STOP: Invalid database configuration.") from None
    # Accept the prior verified local socket-style configuration as well as TCP.
    # Never convert a remote host, service, options, or another database to local.
    if (
        cfg.get("dbname") != LOCAL_DB
        or cfg.get("host", "") not in ("", "127.0.0.1")
        or cfg.get("port", "5432") not in ("", "5432")
        or any(cfg.get(k) for k in ("hostaddr", "service", "options"))
        or any(os.environ.get(k) for k in ("PGHOSTADDR", "PGSERVICE", "PGOPTIONS"))
        or (not cfg.get("host") and os.environ.get("PGHOST") not in (None, "", "127.0.0.1"))
    ):
        raise SystemExit("STOP: Only local 127.0.0.1:5432 legacy_intelligence is allowed.")
    dsn = make_conninfo(dsn, host="127.0.0.1", port=5432)
    with psycopg.connect(dsn, row_factory=dict_row, connect_timeout=5) as conn:
        result = conn.execute("""
            SELECT current_database() AS db,
                   host(inet_server_addr()) AS host,
                   inet_server_port() AS port
        """).fetchone()
        if (result["db"], result["host"], result["port"]) != (
            LOCAL_DB, "127.0.0.1", 5432
        ):
            raise SystemExit("STOP: Database server identity did not match.")
        conn.execute("SET LOCAL search_path TO public, pg_catalog")
        conn.execute("SET LOCAL lock_timeout = '5s'")
        conn.execute("SET LOCAL statement_timeout = '30s'")
        yield conn


def _pilot_config():
    load_dotenv(find_dotenv(usecwd=True))
    owner = os.getenv("LEGACY_VOICE_OWNER_ID", "").strip()
    profile = os.getenv("LEGACY_VOICE_PROFILE_ID", "").strip()
    voice = os.getenv("ELEVENLABS_VOICE_ID", "").strip()
    if not voice or not voice_playback_allowed(owner, profile):
        raise SystemExit(
            "STOP: Existing restricted voice configuration is missing. "
            "Check LEGACY_VOICE_MODE, LEGACY_VOICE_OWNER_ID, "
            "LEGACY_VOICE_PROFILE_ID and ELEVENLABS_VOICE_ID in your local environment. "
            "No values are printed."
        )
    return owner, profile, voice


def migrate():
    with verified_local_connection() as conn:
        conn.execute((HERE / "voice_profiles_migration.sql").read_text())
        expected = {
            "voice_profiles": {
                "profile_id", "provider_voice_id", "enabled",
                "monthly_character_limit", "consent_utc", "updated_utc",
            },
            "voice_monthly_usage": {
                "profile_id", "month_utc", "reserved_characters", "generation_requests",
            },
        }
        for table, columns in expected.items():
            found = conn.execute("""
                SELECT column_name FROM information_schema.columns
                WHERE table_schema = 'public' AND table_name = %s
            """, (table,)).fetchall()
            if {r["column_name"] for r in found} != columns:
                raise RuntimeError("Unexpected voice schema; migration rolled back.")
    print("Local voice tables installed. No existing tables or model data altered.")


def verify():
    passed = 0

    def check(label, condition):
        nonlocal passed
        if not condition:
            raise AssertionError("FAIL: " + label)
        print("PASS: " + label)
        passed += 1

    def rejects(label, error, action):
        try:
            action()
        except error:
            check(label, True)
        else:
            check(label, False)

    with verified_local_connection() as conn:
        a, b, pa, pb = [uuid4().hex for _ in range(4)]
        voice_a, voice_b = "fixture_" + uuid4().hex, "fixture_" + uuid4().hex
        for owner, profile in ((a, pa), (b, pb)):
            conn.execute("""
                INSERT INTO users (id, email, password_hash)
                VALUES (%s, %s, 'disabled-voice-test-account')
            """, (owner, owner + "@example.invalid"))
            conn.execute("""
                INSERT INTO profiles (id, owner_id, display_name)
                VALUES (%s, %s, 'Voice fixture')
            """, (profile, owner))
        check("Unenrolled profile has no voice", voice_profile_status(conn, a, pa) is None)
        rejects("Unenrolled generation denied", PermissionError,
                lambda: reserve_voice_usage(conn, a, pa, "one"))
        rejects("Cross-account enrollment denied", PermissionError,
                lambda: enroll_existing_voice(conn, b, pa, voice_a, 10))
        rejects("Negative allowance denied", ValueError,
                lambda: enroll_existing_voice(conn, a, pa, voice_a, -1))
        rejects("Invalid provider ID denied", ValueError,
                lambda: enroll_existing_voice(conn, a, pa, "bad/voice", 10))
        enroll_existing_voice(conn, a, pa, voice_a, 10)
        enroll_existing_voice(conn, b, pb, voice_b, 20)
        status = voice_profile_status(conn, a, pa)
        check("Owner sees enabled voice and allowance",
              status["enabled"] and status["monthly_character_limit"] == 10)
        check("Private provider voice ID not in status", "provider_voice_id" not in status)
        check("Outsider sees no voice metadata", voice_profile_status(conn, b, pa) is None)
        rejects("Cross-account reservation denied", PermissionError,
                lambda: reserve_voice_usage(conn, b, pa, "one"))
        rejects("Mismatched expected pilot ID denied", PermissionError,
                lambda: reserve_voice_usage(conn, a, pa, "one", expected_voice_id=voice_b))
        rejects("Empty text denied", ValueError,
                lambda: reserve_voice_usage(conn, a, pa, " "))
        rejects("Oversized text denied", ValueError,
                lambda: reserve_voice_usage(conn, a, pa, "a" * 4001))
        check("Successful reservation uses only enrolled voice",
              reserve_voice_usage(conn, a, pa, "  1234  ") == (voice_a, "1234"))
        status = voice_profile_status(conn, a, pa)
        check("Trimmed characters and generation tracked",
              (status["reserved_characters"], status["generation_requests"]) == (4, 1))
        rejects("Request exceeding remaining allowance denied", VoiceAllowanceExceeded,
                lambda: reserve_voice_usage(conn, a, pa, "1234567"))
        check("Rejected request did not spend more",
              voice_profile_status(conn, a, pa)["reserved_characters"] == 4)
        reserve_voice_usage(conn, a, pa, "123456")
        check("Exact monthly cap allowed",
              voice_profile_status(conn, a, pa)["reserved_characters"] == 10)
        rejects("Further requests denied at cap", VoiceAllowanceExceeded,
                lambda: reserve_voice_usage(conn, a, pa, "1"))
        check("Other owner retains independent allowance",
              voice_profile_status(conn, b, pb)["reserved_characters"] == 0)
        enroll_existing_voice(conn, a, pa, voice_a, 11)
        check("Re-enrollment retains usage",
              voice_profile_status(conn, a, pa)["reserved_characters"] == 10)
        reserve_voice_usage(conn, a, pa, "1")
        rejects("Outsider cannot disable another voice", PermissionError,
                lambda: disable_profile_voice(conn, b, pa))
        disable_profile_voice(conn, a, pa)
        rejects("Disabled voice cannot reserve", PermissionError,
                lambda: reserve_voice_usage(conn, a, pa, "1"))
        enroll_existing_voice(conn, a, pa, voice_a, 12)
        check("Re-enable preserves previous usage",
              voice_profile_status(conn, a, pa)["reserved_characters"] == 11)
        conn.execute("""
            INSERT INTO voice_monthly_usage
            (profile_id, month_utc, reserved_characters, generation_requests)
            VALUES (%s, (date_trunc('month', NOW() AT TIME ZONE 'UTC')
                 - interval '1 month')::date, 100000, 9)
        """, (pa,))
        check("Previous month usage not charged to current month",
              voice_profile_status(conn, a, pa)["reserved_characters"] == 11)
        # Uniqueness violation contained in a nested savepoint.
        try:
            with conn.transaction():
                enroll_existing_voice(conn, b, pb, voice_a, 20)
        except psycopg.errors.UniqueViolation:
            check("One provider voice cannot be assigned to two profiles", True)
        else:
            check("One provider voice cannot be assigned to two profiles", False)
        conn.execute("DELETE FROM profiles WHERE id = %s", (pa,))
        check("Profile deletion cascades voice and usage",
              conn.execute("SELECT 1 FROM voice_profiles WHERE profile_id = %s",
                           (pa,)).fetchone() is None
              and conn.execute("SELECT 1 FROM voice_monthly_usage WHERE profile_id = %s",
                               (pa,)).fetchone() is None)
        conn.rollback()
    print(f"Voice foundation: {passed} checks passed. All fixtures rolled back.")
    print("No provider calls or existing account data changes.")


def show_status(owner, profile):
    with verified_local_connection() as conn:
        status = voice_profile_status(conn, owner, profile)
    if not status:
        print("Pilot voice not enrolled.")
        return
    print("Pilot voice enabled:", status["enabled"])
    print("Monthly character allowance:", status["monthly_character_limit"])
    print("Reserved characters:", status["reserved_characters"])
    print("Generation requests:", status["generation_requests"])
    print("UTC month:", status["month_utc"])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    actions = parser.add_mutually_exclusive_group(required=True)
    for name in ("migrate-local", "verify-local", "enroll-pilot", "status",
                 "disable-pilot", "preview-pilot"):
        actions.add_argument("--" + name, action="store_true")
    parser.add_argument("--monthly-characters", type=int, default=None)
    parser.add_argument("--confirm-own-voice", action="store_true")
    parser.add_argument("--accept-provider-charge", action="store_true")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    if args.migrate_local:
        migrate()
        return
    if args.verify_local:
        verify()
        return
    owner, profile, voice = _pilot_config()
    if args.enroll_pilot:
        if not args.confirm_own_voice or args.monthly_characters is None:
            parser.error("Enrollment requires --confirm-own-voice and --monthly-characters.")
        with verified_local_connection() as conn:
            enroll_existing_voice(conn, owner, profile, voice, args.monthly_characters)
        print("Existing pilot clone linked. No provider request or new clone created.")
        show_status(owner, profile)
    elif args.status:
        show_status(owner, profile)
    elif args.disable_pilot:
        with verified_local_connection() as conn:
            disable_profile_voice(conn, owner, profile)
        print("Pilot voice disabled. Provider clone and usage retained.")
    elif args.preview_pilot:
        if not args.accept_provider_charge or args.output is None:
            parser.error("Preview requires --accept-provider-charge and --output.")
        output = args.output.expanduser().resolve()
        if output.suffix.lower() != ".mp3" or not output.parent.is_dir() or output.exists():
            parser.error("Choose a new .mp3 file in an existing folder.")
        from voice_synthesis import synthesize_profile_voice
        # Reserve the output name first; do not overwrite an existing recording.
        with output.open("xb") as stream:
            try:
                audio = synthesize_profile_voice(
                    PREVIEW_TEXT, owner, profile,
                    connection_factory=verified_local_connection,
                    expected_voice_id=voice,
                )
                stream.write(audio)
            except BaseException:
                stream.close()
                output.unlink(missing_ok=True)
                raise
        print("Pilot audio preview written. Only fixed sample text was sent.")
        show_status(owner, profile)


if __name__ == "__main__":
    try:
        main()
    except (PermissionError, ValueError, VoiceAllowanceExceeded) as exc:
        raise SystemExit("STOP: " + str(exc)) from None
    except psycopg.Error:
        raise SystemExit("STOP: Local database operation failed or schema is missing.") from None
    except OSError:
        raise SystemExit(
            "STOP: Provider or output operation failed. A reserved attempt may remain counted."
        ) from None
