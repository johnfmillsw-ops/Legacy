"""Local-only guard and connection setup for the Legacy 3.0 recall trial.

No deployment fallback. Never point this build at a shared database.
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
        if sys.platform == "darwin" and shutil.which("lsof"):
            names = subprocess.run(["lsof","-nP","-iTCP:"+port,"-sTCP:LISTEN","-Fc"],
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


def connect_options():
    from psycopg.conninfo import make_conninfo
    global _conninfo,_key,_target
    if _conninfo is not None:
        return _conninfo
    src=Path(__file__).resolve().parent
    opts=local_source(src)
    data=read_record(record_path(src,opts))
    _target=data["name"]
    _key=data["key"]
    opts.update(dbname=_target)
    _conninfo=make_conninfo(**opts)
    os.environ["DATABASE_URL"]=_conninfo
    return _conninfo


def configure_trial_connection(conn):
    from recall_storage import attach
    from psycopg.rows import tuple_row
    if not _target or conn.info.dbname!=_target:
        raise Stop("Wrong test database.")
    verify_local(conn,_target)
    attach(conn,_key)
    with conn.cursor(row_factory=tuple_row) as cur:
        cur.execute("SELECT legacy30_read(v,'check') FROM legacy30_check")
        if cur.fetchone()!=("legacy30",):
            raise Stop("Wrong test key.")
    conn.commit()
