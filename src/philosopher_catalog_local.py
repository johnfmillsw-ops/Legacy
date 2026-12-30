"""Rollback-only integration checks against the isolated local philosopher database."""
from contextlib import contextmanager
from pathlib import Path
from importlib.util import find_spec
from unittest.mock import patch
from uuid import uuid4
import os
from psycopg.rows import dict_row
from philosopher_journals_local import guard, target_conn, counts
import philosopher_catalog_preparation as prep
from philosopher_catalog import find_philosopher
HERE=Path(__file__).resolve().parent

def main():
    guard()
    with target_conn() as conn:
        with conn.cursor() as cur:
            before=counts(cur)
        conn.rollback()
        with conn.transaction(force_rollback=True):
            @contextmanager
            def factory():
                # All nested transactions remain inside this rollback fixture.
                with conn.transaction():
                    yield conn
            suffix=uuid4().hex[:10]
            identifier="test-"+suffix
            name="Fixture Philosopher "+suffix
            with conn.cursor() as cur:
                cur.execute("""INSERT INTO philosopher_catalog
                       (id,display_name,review_state,reviewed_utc,reviewed_by,framework)
                       VALUES (%s,%s,'approved',NOW(),'test','Reflection')""", (identifier,name))
                alias="Fixture Alias "+suffix
                cur.execute("INSERT INTO philosopher_aliases VALUES (%s,%s)", (alias.lower(),identifier))
            assert find_philosopher(conn,alias)["id"]==identifier
            assert find_philosopher(conn,name)["id"]==identifier
            print("PASS: Owner selection and alias share the same record.")
            calls=[]
            def fake(kind,figure):
                assert figure["id"]==identifier
                calls.append(kind)
                if kind=="questions":
                    return [f"What did example {i} teach you?" for i in range(100)]
                return (HERE/"philosopher_seed/nietzsche.webp").read_bytes()
            def authorize(c):pass
            def prepare(kind,confirmed=True):
                return prep.prepare_asset(factory,identifier,kind,authorize,confirmed,provider=fake)
            with patch.dict(os.environ,{"LEGACY_PHILOSOPHER_ASSET_GENERATION_ENABLED":"false","XAI_API_KEY":"mock-only"}):
                try:prepare("questions")
                except PermissionError:pass
                else:raise AssertionError("Generation did not fail closed.")
            assert calls==[]
            print("PASS: Disabled assets cannot initiate a provider request.")
            if find_spec("PIL") is None:
                raise SystemExit("STOP: Pillow is needed to test image storage. Fixture rolled back.")
            with patch.dict(os.environ,{"LEGACY_PHILOSOPHER_ASSET_GENERATION_ENABLED":"true","XAI_API_KEY":"mock-only"}),patch.object(prep,"daily_limit",return_value=1000000):
                assert prepare("questions")["figure"]["guided_ready"] is True
                assert prepare("questions")["status"]=="available"
                assert prepare("portrait")["figure"]["portrait_ready"] is True
                assert prepare("portrait")["status"]=="available"
            assert calls==["questions","portrait"]
            with conn.cursor(row_factory=dict_row) as cur:
                cur.execute("""SELECT COUNT(*) AS n FROM philosopher_questions WHERE philosopher_id=%s""",(identifier,))
                assert cur.fetchone()["n"]==100
                cur.execute("""SELECT portrait_data,sha256,byte_size FROM philosopher_assets
                               WHERE philosopher_id=%s AND kind='portrait'""",(identifier,))
                row=cur.fetchone()
                assert len(row["portrait_data"])==row["byte_size"]
                assert prep.sha256(bytes(row["portrait_data"])).hexdigest()==row["sha256"]
            print("PASS: Exactly 100 questions and one valid stored portrait; repeated preparation reuses both.")
        with conn.cursor() as cur:
            assert counts(cur)==before
        conn.rollback()
    print("Catalog SQL checks passed; all fixture records rolled back. No actual provider calls.")

if __name__=="__main__":main()
