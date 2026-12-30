"""PostgreSQL trial only. Use a private local database. Never run on production.

Storage encryption protects selected at-rest fields from a database-only
copy. Legacy and PostgreSQL see plaintext during authorized operations.
"""
import re

# Table, read view, row identifier(s), text/json fields
FIELDS = {
    "journal_entries": ("legacy30_entries", ("id",), ("title","content")),
    "journal_philosophy_turns": ("legacy30_turns", ("entry_id","sequence"), ("content",)),
    "knowledge_chunks": ("legacy30_chunks", ("id",), ("chunk_text",)),
    "knowledge_documents": ("legacy30_documents", ("id",), ("title","original_text")),
    "structured_memories": ("legacy30_memories", ("id",), ("memory_text","source_excerpt")),
    "personality_trait_evidence": ("legacy30_traits", ("id",), ("source_excerpt","interpretation",
                                  "situational_context","alternative_explanation")),
    "personality_memory_assessments": ("legacy30_assessments", ("id",), ("psychological_interpretation",
                                      "emotional_context","behavioral_context","formulation_evidence")),
    "psychological_evidence": ("legacy30_psych", ("id",), ("source_excerpt","interpretation")),
}
BASE = """
CREATE EXTENSION IF NOT EXISTS pgcrypto;
CREATE FUNCTION legacy30_seal(v text, scope text) RETURNS bytea LANGUAGE plpgsql
STRICT VOLATILE AS $$
DECLARE k text:=current_setting('legacy30.key');
BEGIN
    IF k IS NULL OR length(k)<>64 THEN RAISE EXCEPTION 'Missing trial key'; END IF;
    RETURN pgp_sym_encrypt(json_build_array(scope,v)::text,k,'cipher-algo=aes256');
END; $$;
CREATE FUNCTION legacy30_read(b bytea, scope text) RETURNS text LANGUAGE plpgsql
STRICT STABLE AS $$
DECLARE contents json;
BEGIN
    contents:=pgp_sym_decrypt(b,current_setting('legacy30.key'))::json;
    IF contents->>0 IS DISTINCT FROM scope THEN RAISE EXCEPTION 'Protected record mismatch'; END IF;
    RETURN contents->>1;
END; $$;
CREATE TABLE legacy30_recall (
    profile_id text PRIMARY KEY REFERENCES profiles(id) ON DELETE CASCADE,
    revision bigint NOT NULL CHECK(revision>0),
    rules bytea NOT NULL,
    changed_utc timestamptz NOT NULL DEFAULT clock_timestamp()
);
CREATE TABLE legacy30_check (v bytea NOT NULL);
INSERT INTO legacy30_check VALUES(legacy30_seal('legacy30','check'));
"""


def attach(conn, key):
    if not re.fullmatch("[0-9a-f]{64}",key):
        raise ValueError("Missing local trial key.")
    conn.execute("SELECT set_config('legacy30.key',%s,false)",(key,))


def install(conn, key):
    """One-time setup on a newly created local schema with no user records."""
    if not conn.info.dbname.startswith("legacy30_test_"):
        raise ValueError("A dedicated test database is required.")
    if conn.execute("SELECT 1 FROM profiles LIMIT 1").fetchone():
        raise ValueError("Start with a schema containing no profiles.")
    attach(conn,key)
    conn.execute(BASE)
    for table,(view,ids,fields) in FIELDS.items():
        if conn.execute("SELECT 1 FROM "+table+" LIMIT 1").fetchone():
            raise ValueError("Expected an empty test table.")
        columns=dict(conn.execute("""SELECT column_name, data_type FROM information_schema.columns
                  WHERE table_schema='public' AND table_name=%s ORDER BY ordinal_position""",(table,)).fetchall())
        if not set(ids+fields).issubset(columns):
            raise ValueError("Check the schema for "+table+".")
        expressions=[]
        for field,kind in columns.items():
            if not re.fullmatch("[a-z_][a-z0-9_]*",field):
                raise ValueError("Unexpected column.")
            if field not in fields:
                expressions.append('x."'+field+'"')
                continue
            if kind not in ("text","character varying","jsonb"):
                raise ValueError("Unexpected field type.")
            enc="l30_"+field
            purpose="'"+table+"/"+field+"/'||"+"||'/'||".join("{alias}."+i+"::text" for i in ids)
            marker="'[]'::jsonb" if kind=="jsonb" else "'[sealed]'"
            function="l30_"+table+"_"+field
            conn.execute(f"""ALTER TABLE {table} ADD COLUMN {enc} bytea;
                CREATE FUNCTION {function}() RETURNS trigger LANGUAGE plpgsql AS $$
                BEGIN
                  NEW.{enc}:=legacy30_seal(NEW.{field}::text,{purpose.format(alias='NEW')});
                  IF NEW.{field} IS NOT NULL THEN NEW.{field}:={marker}; END IF;
                  RETURN NEW;
                END; $$;
                CREATE TRIGGER {function} BEFORE INSERT OR UPDATE OF {field} ON {table}
                    FOR EACH ROW EXECUTE FUNCTION {function}();""")
            cast="::jsonb" if kind=="jsonb" else ""
            expressions.append("legacy30_read(x."+enc+","+purpose.format(alias="x")+")"+cast+' AS "'+field+'"')
        conn.execute("CREATE VIEW "+view+" AS SELECT "+", ".join(expressions)+" FROM "+table+" x")
    if conn.execute("SELECT legacy30_read(v,'check') FROM legacy30_check").fetchone()[0]!="legacy30":
        raise ValueError("Database self-test failed.")
