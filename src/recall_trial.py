"""Legacy 3.0 direct PostgreSQL connections.

The Mac trial uses its own local database and key file. The approved Render
deployment requires an explicitly configured key and a completed migration.
"""
import hashlib
import json
import logging
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys


class Stop(RuntimeError):
    pass


def config(src, dotenv_values, parse):
    if os.getenv("RENDER_SERVICE_ID") or os.getenv("RENDER", "").lower() == "true":
        raise Stop("Render detected. Run only on your Mac.")
    files = [p for p in (src / ".env", src.parent / ".env") if p.is_file()]
    logging.getLogger("dotenv").disabled = True
    logging.getLogger("dotenv.main").disabled = True
    vals = dotenv_values(files[0], interpolate=False) if files else {}
    def get(name, default=""):
        return os.environ.get(name, vals.get(name) or default)
    raw = get("DATABASE_URL")
    if len(files) > 1:
        print("Config | Two .env files found. Using src/.env for file settings.")
    if os.environ.get("DATABASE_URL") and vals.get("DATABASE_URL") and vals["DATABASE_URL"] != raw:
        raise Stop("The shell and project specify different databases. No connection attempted.")
    if not raw or "$" + "{" in raw:
        raise Stop("No explicit, resolved DATABASE_URL in this shell or project .env. No connection attempted.")
    if any(get(n) for n in ("PGHOSTADDR","PGSERVICE","PGSERVICEFILE","PGOPTIONS")):
        raise Stop("PostgreSQL routing override detected. No connection attempted.")
    try:
        c = parse(raw)
    except Exception:
        raise Stop("Invalid DATABASE_URL. No connection attempted.") from None
    if set(c) - {"dbname","user","password","host","port","sslmode","connect_timeout","application_name","client_encoding"}:
        raise Stop("Unsupported database routing options. No connection attempted.")
    db = c.get("dbname") or ""
    if not re.fullmatch(r"[A-Za-z0-9_.-]+", db) or db.lower() == "legacy_bk4e":
        raise Stop("Ambiguous or production database name. No connection attempted.")
    host = c.get("host") or get("PGHOST")
    port = c.get("port") or get("PGPORT") or "5432"
    if not re.fullmatch(r"[0-9]{1,5}", port) or not 1 <= int(port) <= 65535:
        raise Stop("Invalid database port. No connection attempted.")
    if host in ("localhost", "127.0.0.1", "::1"):
        c.update(host=host, hostaddr="::1" if host == "::1" else "127.0.0.1")
        # Resolve and run the same executable even with a minimal environment.
        lsof = None
        if sys.platform == "darwin":
            lsof = shutil.which("lsof", path="/usr/sbin:/usr/bin:/sbin:/bin") or shutil.which("lsof")
        if lsof:
            names = subprocess.run([os.path.abspath(lsof),"-nP","-iTCP:"+port,"-sTCP:LISTEN","-Fc"],
                                   text=True, capture_output=True, timeout=3).stdout
            if re.search(r"^c(?:ssh|autossh|socat|kubectl|cloudflar|stunnel|ngrok|render)", names, re.I|re.M):
                raise Stop("Port forwarding detected. No connection attempted.")
    elif host in ("","/tmp","/private/tmp","/var/run/postgresql","/run/postgresql"):
        c["host"] = host or ("/tmp" if sys.platform == "darwin" else "/var/run/postgresql")
    else:
        raise Stop("Database host is not local. No connection attempted.")
    c.update(port=port, connect_timeout="4", application_name="legacy30_local_trial",
             options="-c lock_timeout=4000 -c search_path=public")
    return c

GUARDS = """
SELECT current_database() AS db, host(inet_server_addr()) AS server_addr,
       host(inet_client_addr()) AS client_addr,
       current_setting('transaction_read_only') AS ro,
       current_setting('server_version_num')::int AS version
"""



def local_source(src):
    from dotenv import dotenv_values
    from psycopg.conninfo import conninfo_to_dict
    opts=config(src,dotenv_values,conninfo_to_dict)
    if opts['dbname'].startswith("legacy30_test_"):
        raise Stop("The project's .env must retain its original local database name.")
    return opts


def record_path(src,opts):
    scope=[str(src.resolve()),opts["host"],opts["port"],opts["dbname"],opts.get("user","")]
    tag=hashlib.sha256(json.dumps(scope).encode()).hexdigest()[:24]
    return Path.home()/".config"/"legacy30"/("trial-"+tag+".json")


def read_record(path):
    if path.is_symlink() or not path.is_file() or path.stat().st_uid!=os.getuid() or (path.stat().st_mode & 0o077):
        raise Stop("Local trial key unavailable. Run the installer for this checkout.")
    data=json.loads(path.read_text())
    if not re.fullmatch("legacy30_test_[a-f0-9]{16}",data["name"]) or not re.fullmatch("[a-f0-9]{64}",data["key"]):
        raise Stop("Invalid local trial configuration.")
    return data


def verify_local(conn,dbname):
    from psycopg.rows import tuple_row
    with conn.cursor(row_factory=tuple_row) as cur:
        cur.execute(GUARDS)
        actual,server,client,readonly,version=cur.fetchone()
    if actual!=dbname or {server,client}-{None,"::1","127.0.0.1"} or version<150000:
        raise Stop("Wrong database or non-local PostgreSQL server.")
    return version//10000


_conninfo=None
_key=None
_target=None



# Hosted startup never creates tables or generates a key. Both the application
# pool and Discover call configure_trial_connection for each physical session.
HOSTED_DATABASE = "legacy_30"
_hosted_target = None
_schema_checked = False


def _render_options(env):
    from psycopg.conninfo import conninfo_to_dict
    if (env.get("RENDER") != "true"
            or env.get("RENDER_SERVICE_ID") != "srv-d7gltujbc2fs73fpfdd0"
            or env.get("RENDER_GIT_BRANCH") != "legacy-3.0"
            or env.get("IS_PULL_REQUEST") != "false"):
        raise Stop("Legacy 3.0 requires the approved Render service and branch.")
    key = env.get("LEGACY_30_KEY", "")
    if not re.fullmatch(r"[0-9a-f]{64}", key):
        raise Stop("A dedicated LEGACY_30_KEY is required.")
    if not env.get("LEGACY_FLASK_SECRET", "").strip() or key == env["LEGACY_FLASK_SECRET"]:
        raise Stop("Set a separate, persistent LEGACY_FLASK_SECRET.")
    if any(env.get(k) for k in ("PGSERVICE", "PGSERVICEFILE", "PGHOSTADDR", "PGOPTIONS", "PGHOST")):
        raise Stop("Unexpected PostgreSQL routing settings.")
    try:
        opts = conninfo_to_dict(env["DATABASE_URL"])
    except Exception:
        raise Stop("A valid Render DATABASE_URL is required.") from None
    allowed = {"user", "password", "host", "port", "dbname", "sslmode", "connect_timeout",
               "application_name", "client_encoding"}
    if set(opts) - allowed or not opts.get("user") or not opts.get("password"):
        raise Stop("Use the direct Render PostgreSQL connection URL.")
    host = opts.get("host", "").lower()
    instance = "dpg-dc42r1ec6qcc73cbdkmg-a"
    if (host != instance or opts.get("port", "5432") != "5432"
            or opts.get("dbname") != "legacy_bk4e"):
        raise Stop("Use the approved Legacy database's direct internal URL.")
    if opts.get("sslmode", "require") not in ("prefer", "require"):
        raise Stop("Check the TLS settings for the internal Render URL.")
    opts.update(host=host, port="5432", sslmode="require", gssencmode="disable",
                application_name="legacy_30", connect_timeout="6", options="-c search_path=public")
    return opts, key


def connect_options():
    from psycopg.conninfo import make_conninfo
    global _conninfo, _key, _target, _hosted_target
    if _conninfo is not None:
        return _conninfo
    if os.getenv("RENDER_SERVICE_ID") or os.getenv("RENDER", "").lower() == "true":
        opts, key = _render_options(os.environ)
        # Keep the service's original DATABASE_URL as a rollback reference.
        # Only this branch connects to the prepared copy. No fallback or DDL.
        opts["dbname"] = HOSTED_DATABASE
        _hosted_target = (opts["host"], int(opts["port"]))
    else:
        if "LEGACY_30_KEY" in os.environ:
            raise Stop("Do not use a hosting key for the local trial.")
        src = Path(__file__).resolve().parent
        opts = local_source(src)
        data = read_record(record_path(src, opts))
        opts.update(dbname=data["name"])
        key = data["key"]
    _target = opts["dbname"]
    _key = key
    _conninfo = make_conninfo(**opts)
    os.environ["DATABASE_URL"] = _conninfo
    return _conninfo


def _check_schema(cur):
    """Reject an unconverted or incomplete database before worker startup."""
    from recall_storage import FIELDS
    views = [v for v, _, _ in FIELDS.values()]
    cur.execute("""SELECT c.relname, c.relkind FROM pg_catalog.pg_class c
                   WHERE c.relnamespace='public'::regnamespace AND c.relname=ANY(%s)""",
                (views + ["legacy30_check", "legacy30_recall"],))
    kinds = dict(cur.fetchall())
    if any(kinds.get(v) != "v" for v in views) or any(
            kinds.get(t) != "r" for t in ("legacy30_check", "legacy30_recall")):
        raise Stop("The 3.0 schema is missing. The app does not run migrations.")
    cur.execute("""SELECT c.relname, t.tgname
                   FROM pg_catalog.pg_trigger t JOIN pg_catalog.pg_class c ON c.oid=t.tgrelid
                   WHERE c.relnamespace='public'::regnamespace AND t.tgenabled IN ('O','A')
                   AND NOT t.tgisinternal AND c.relname=ANY(%s)""", (list(FIELDS),))
    enabled = set(cur.fetchall())
    if any((t, "l30_"+t+"_"+f) not in enabled
           for t,(_,_,fields) in FIELDS.items() for f in fields):
        raise Stop("One or more 3.0 storage triggers are missing or disabled.")
    cur.execute("""SELECT DISTINCT c.relname
                   FROM pg_catalog.pg_rewrite r
                   JOIN pg_catalog.pg_depend d ON d.objid=r.oid AND d.classid='pg_rewrite'::regclass
                   JOIN pg_catalog.pg_class c ON c.oid=d.refobjid AND d.refclassid='pg_class'::regclass
                   WHERE r.ev_class='public.archive_match_sources'::regclass
                   AND c.relnamespace='public'::regnamespace""")
    sources = {r[0] for r in cur.fetchall()}
    if any(FIELDS[t][0] not in sources or t in sources
           for t in ("structured_memories", "knowledge_documents", "journal_entries")):
        raise Stop("The archive is missing migrated sources.")


def _check_hosted_session(conn, cur):
    if (conn.info.host, conn.info.port) != _hosted_target or conn.info.server_version // 10000 != 17:
        raise Stop("Unexpected PostgreSQL server.")
    cur.execute("""SELECT current_database(), current_user, ssl, pg_is_in_recovery()
                   FROM pg_catalog.pg_stat_ssl WHERE pid=pg_backend_pid()""")
    if cur.fetchone() != (_target, conn.info.user, True, False):
        raise Stop("Expected a direct TLS session on the Legacy primary.")


def configure_trial_connection(conn):
    from recall_storage import attach
    from psycopg.rows import tuple_row
    global _schema_checked
    if not _target or conn.info.dbname != _target:
        raise Stop("Unexpected Legacy database.")
    try:
        with conn.cursor(row_factory=tuple_row) as cur:
            if _hosted_target is None:
                verify_local(conn, _target)
            else:
                _check_hosted_session(conn, cur)
                if _target != HOSTED_DATABASE:
                    raise Stop("Unprepared hosted database.")
                if not _schema_checked:
                    cur.execute("SELECT to_regclass('public.legacy30_release') IS NOT NULL")
                    if cur.fetchone() != (True,):
                        raise Stop("The 3.0 copy has not been prepared.")
                    _check_schema(cur)
            attach(conn, _key)
            cur.execute("SELECT public.legacy30_read(v,'check') FROM public.legacy30_check LIMIT 2")
            if cur.fetchall() != [("legacy30",)]:
                raise Stop("The database key check failed.")
        conn.commit()
        if _hosted_target is not None:
            _schema_checked = True
    except Stop:
        raise
    except Exception:
        raise Stop("Unable to validate the database schema or key.") from None
