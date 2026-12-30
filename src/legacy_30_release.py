"""Legacy 3.0 one-time preparation on Render. Never run at import.

Invoke explicitly for the approved release commit after the old service has
stopped. Copy within the same PostgreSQL cluster and migrate only that copy.
The existing database must stay quiescent throughout. No table in the source
is updated. An interrupted copy is held for review, never overwritten.
"""
from collections import Counter
from contextlib import contextmanager
import hashlib
import os
import re
import sys

import psycopg
from psycopg import sql
import recall_storage as storage
import recall_trial as trial

TARGET = trial.HOSTED_DATABASE
STAGE = 'legacy_30_pending'
EXPECTED = set('account_blocks archive_assets archive_embedding_cache archive_match_jobs archive_relationships cognitive_administration_events cognitive_assessment_items cognitive_assessment_results cognitive_assessments cognitive_preferences cognitive_responses discover_categories discover_content discover_content_embeddings discover_content_topics discover_feed_cache discover_interactions discover_preferences discover_settings discover_sources discover_topics friendships guidance_jobs journal_artwork_images journal_artwork_jobs journal_entries journal_philosophy_conversations journal_philosophy_guides journal_philosophy_turns journal_shares journals knowledge_chunks knowledge_documents knowledge_embeddings knowledge_entries legacy_philosopher_catalog_imports memory_collection_items memory_collections memory_extraction_progress memory_perspectives memory_shares memory_tags message_conversations message_participants personality_api_usage personality_baseline_assessments personality_formulations personality_jobs personality_memory_assessments personality_models personality_synthesis_checkpoints personality_trait_evidence personality_trait_profiles philosopher_aliases philosopher_assets philosopher_catalog philosopher_paid_turns philosopher_questions philosopher_turn_credits private_messages profiles psychological_analysis_progress psychological_characteristics psychological_evidence psychological_identity_history structured_memories users voice_journals voice_listener_credits voice_monthly_usage voice_profiles'.split())
LOCK = 7146150089215
PHASE = 'validation'


class Stop(RuntimeError):
    pass


def need(ok, message):
    if not ok:
        raise Stop(message)


def step(message):
    global PHASE
    PHASE = message
    print('Legacy 3.0 | '+message, flush=True)


@contextmanager
def session(opts, db, readonly=False):
    kw = dict(opts, dbname=db, sslmode='require', application_name='legacy_30_release')
    if readonly:
        kw['options']='-c default_transaction_read_only=on -c search_path=public'
    with psycopg.connect(**kw, autocommit=True) as c:
        need(c.info.dbname==db and c.info.host==opts['host'] and c.info.server_version//10000==17,
             'Unexpected PostgreSQL server.')
        ok=c.execute("""SELECT current_database()=%s AND current_user=%s AND s.ssl
           AND NOT pg_is_in_recovery() AND NOT r.rolsuper AND r.rolcreatedb
           AND (current_setting('transaction_read_only')='on')=%s
           FROM pg_stat_ssl s JOIN pg_roles r ON r.rolname=current_user
           WHERE s.pid=pg_backend_pid()""",(db,opts['user'],readonly)).fetchone()
        need(ok==(True,),'Unexpected server, TLS, role or transaction settings.')
        c.execute("SET search_path=public")
        c.execute("SET statement_timeout='4min'")
        c.execute("SET lock_timeout='5s'")
        c.execute("SET TIME ZONE 'UTC'")
        c.execute("SET DateStyle TO 'ISO, MDY'")
        c.execute('SET row_security=off')
        yield c


def check_target(c):
    need(c.info.dbname==STAGE and
         c.execute('SELECT current_database()').fetchone()==(STAGE,),
         'Encryption is allowed only on the newly created pending copy.')


def signature(state):
    # Stable under row reordering and includes duplicate multiplicities.
    result=hashlib.sha256()
    for table,value in sorted(state.items()):
        result.update(table.encode('utf-8')+b'\0')
        if isinstance(value,Counter):
            for digest,count in sorted(value.items()):
                result.update(digest+count.to_bytes(8,'big'))
        else:
            result.update(repr(value).encode('ascii'))
    return result.hexdigest()


def no_clients(admin,db):
    need(admin.execute("""SELECT NOT EXISTS(SELECT 1 FROM pg_stat_activity
        WHERE datname=%s AND backend_type='client backend')
        AND NOT EXISTS (SELECT 1 FROM pg_prepared_xacts WHERE database=%s)""",
        (db,db)).fetchone()==(True,),
        'Database still in use. Wait for a quiet release window. No connections were killed.')


def db_info(admin,db):
    return admin.execute("""SELECT d.oid, d.datdba=(SELECT oid FROM pg_roles WHERE rolname=current_user),
        d.datallowconn,d.datistemplate,d.datacl IS NULL,d.datconnlimit,
        d.datcollversion IS NOT DISTINCT FROM pg_database_collation_actual_version(d.oid)
        FROM pg_database d WHERE d.datname=%s""",(db,)).fetchone()


def original(opts):
    with session(opts,opts['dbname'],readonly=True) as c, c.transaction():
        c.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY')
        spec=layout(c)
        need(set(spec)==EXPECTED,'Unexpected source schema. Review the table list.')
        need(not any(k.startswith('l30_') for cs in spec.values() for k in cs),
             'This source was already converted.')
        need(c.execute("""SELECT NOT EXISTS(SELECT 1 FROM guidance_jobs WHERE status='running')
              AND NOT EXISTS(SELECT 1 FROM personality_jobs WHERE status='processing')
              AND NOT EXISTS(SELECT 1 FROM philosopher_paid_turns WHERE state IN ('reserved','running'))
              AND NOT EXISTS(SELECT 1 FROM voice_journals WHERE status='transcribing')""").fetchone()==(True,),
             'Unfinished application work. Review before migration.')
        need(c.execute("""SELECT EXISTS(SELECT 1 FROM pg_available_extensions WHERE name='pgcrypto')
              AND NOT EXISTS(SELECT 1 FROM pg_tables WHERE schemaname='public' AND tableowner<>current_user)
              AND NOT EXISTS(SELECT 1 FROM pg_foreign_table)
              AND NOT EXISTS(SELECT 1 FROM pg_publication)
              AND NOT EXISTS(SELECT 1 FROM pg_constraint WHERE connamespace='public'::regnamespace
                  AND contype='f' AND NOT convalidated)""").fetchone()==(True,),
             'Check extension support, ownership, replication or constraints.')
        triggers=trigger_states(c)
        state=snapshot(c,spec)
        need(all(state[t] for t in ('users','profiles','journal_entries','personality_models','structured_memories')),
             'Expected source records missing.')
        return spec,triggers,state


def name(x):
    need(re.fullmatch(r'[a-z_][a-z0-9_]*',x),'Unexpected schema identifier.')
    return '"'+x+'"'


def layout(c):
    cols={}
    for tbl,col,typ in c.execute("""SELECT cl.relname, a.attname,format_type(a.atttypid,a.atttypmod)
             FROM pg_class cl JOIN pg_namespace n ON n.oid=cl.relnamespace
             JOIN pg_attribute a ON a.attrelid=cl.oid AND a.attnum>0 AND NOT a.attisdropped
             WHERE n.nspname='public' AND cl.relkind IN ('r','p')
             ORDER BY cl.relname,a.attnum"""):
        cols.setdefault(tbl,{})[col]=typ
    return cols


def rows(c, relation, cols):
    # COPY escapes embedded newlines. Keep only an unordered multiset of
    # fingerprints in memory. No values, hashes, database keys or SQL on stdout.
    counts=Counter()
    q='COPY (SELECT '+','.join(name(x) for x in cols)+' FROM public.'+name(relation)+') TO STDOUT'
    with c.cursor() as cur,cur.copy(q) as cp:
        for block in cp:
            counts[hashlib.sha256(block).digest()]+=1
    return counts


def trigger_states(c):
    return list(c.execute("""SELECT cl.relname,t.tgname,t.tgenabled,t.tgtype,pg_get_triggerdef(t.oid)
          FROM pg_trigger t JOIN pg_class cl ON cl.oid=t.tgrelid
          JOIN pg_namespace n ON n.oid=cl.relnamespace
          WHERE n.nspname='public' AND NOT t.tgisinternal ORDER BY 1,2"""))


def snapshot(c, spec, encrypted=None):
    encrypted=encrypted or {}
    out={}
    for tbl,cols in spec.items():
        reading=encrypted[tbl][0] if tbl in encrypted else tbl
        out[tbl]=rows(c,reading,cols)
    out['archive_match_sources']=rows(c,'archive_match_sources',
        ['profile_id','target_type','target_id','title','event_date','text'])
    for seq, in c.execute("SELECT sequencename FROM pg_sequences WHERE schemaname='public'"):
        out['sequence_'+seq]=c.execute('SELECT last_value,is_called FROM public.'+name(seq)).fetchone()
    return out


def same(expected,actual):
    need(expected.keys()==actual.keys(),'The list of compared objects changed.')
    for key in expected:
        if expected[key]!=actual[key]:
            raise Stop('Record mismatch in '+(key if key in EXPECTED or key=='archive_match_sources' else 'a database object')+'.')


def migrate(c, storage, key, spec, before_triggers):
    # DDL is allowed only in the brand-new private pending copy.
    check_target(c)
    need(c.info.transaction_status.name=='INTRANS','The transaction guard is missing.')
    fields=storage.FIELDS
    c.execute('LOCK TABLE '+','.join('public.'+name(t) for t in sorted(fields))+' IN ACCESS EXCLUSIVE MODE NOWAIT')
    c.execute('SET LOCAL search_path=public')
    storage.attach(c,key)
    c.execute(storage.BASE)
    archive=c.execute("SELECT pg_get_viewdef('public.archive_match_sources'::regclass,false)").fetchone()[0]
    # Skip only ordinary UPDATE hooks for this one-time encoding. Never
    # disable FK constraints. Restore each hook's exact mode in the transaction.
    allowed_hooks={'archive_match_document','archive_match_journal','archive_match_memory',
                   'personality_assessment_invalidation','personality_evidence_invalidation'}
    restore=[]
    for table,hook,mode,bits,_ in before_triggers:
        if table not in fields or not (bits & 16) or mode not in ('O','A'):
            continue
        need(hook in allowed_hooks,'Unexpected UPDATE trigger. Review the source schema.')
        alter='ALTER TABLE public.'+name(table)
        c.execute(alter+' DISABLE TRIGGER '+name(hook))
        restore.append(alter+(' ENABLE ALWAYS TRIGGER ' if mode=='A' else ' ENABLE TRIGGER ')+name(hook))

    for table,(view,ids,protected) in fields.items():
        original=spec[table]

        need(set(ids+protected)<=set(original),'Missing column in '+table+'.')
        need(not any(n.startswith('l30_') for n in original),'Unexpected pre-existing encryption columns.')
        checks=[]
        names=[]
        select=[]
        for col,typ in original.items():
            if col not in protected:
                select.append('x.'+name(col))
                continue
            is_json=typ=='jsonb'
            need(is_json or typ=='text' or typ.startswith('character varying'),'Incompatible field in '+table+'.')
            enc=name('l30_'+col)
            raw=name(col)
            marker="'[]'::jsonb" if is_json else "'[sealed]'"
            trigger=name('l30_'+table+'_'+col)
            need(len(trigger)-2<=63,'Unexpectedly long trigger name.')
            def scope(alias):
                return "'"+table+"/"+col+"/'||"+"||'/'||".join(alias+'.'+name(i)+'::text' for i in ids)
            c.execute(f"""ALTER TABLE public.{name(table)} ADD COLUMN {enc} bytea;
                CREATE FUNCTION public.{trigger}() RETURNS trigger LANGUAGE plpgsql AS $body$
                BEGIN
                  NEW.{enc}:=public.legacy30_seal(NEW.{raw}::text,{scope('NEW')});
                  IF NEW.{raw} IS NOT NULL THEN NEW.{raw}:={marker}; END IF;
                  RETURN NEW;
                END; $body$;
                CREATE TRIGGER {trigger} BEFORE INSERT OR UPDATE OF {raw} ON public.{name(table)}
                    FOR EACH ROW EXECUTE FUNCTION public.{trigger}();""")
            select.append('public.legacy30_read(x.'+enc+','+scope('x')+')'+('::jsonb' if is_json else '')+' AS '+raw)
            names.append(raw+'='+raw)
            checks.append('('+raw+' IS NULL) <> ('+enc+' IS NULL) OR ('+raw+' IS NOT NULL AND '+raw+' <> '+marker+')')
        # Each field-specific trigger runs exactly once on its original value.
        c.execute('UPDATE public.'+name(table)+' SET '+','.join(names))
        need(not c.execute('SELECT EXISTS(SELECT 1 FROM public.'+name(table)+' WHERE '+' OR '.join(checks)+')').fetchone()[0],
             'Storage check failed in '+table+'.')
        c.execute('CREATE VIEW public.'+name(view)+' AS SELECT '+', '.join(select)+' FROM public.'+name(table)+' x')
    for statement in restore:
        c.execute(statement)
    need([r for r in trigger_states(c) if not r[1].startswith('l30_')]==before_triggers,
         'Existing trigger state changed.')
    # Preserve the actual exported archive filters and ordering, changing
    # only source references to the corresponding views. Test the result.
    for tbl in ('structured_memories','knowledge_documents','journal_entries'):
        archive=re.sub(r'\b'+tbl+r'\b',fields[tbl][0],archive)
    c.execute('CREATE OR REPLACE VIEW public.archive_match_sources AS '+archive)
    need(c.execute("SELECT public.legacy30_read(v,'check') FROM public.legacy30_check").fetchall()==[('legacy30',)],
         'Key verification failed.')


def validate_key(c,key):
    storage.attach(c,key)
    with c.cursor() as cur:
        trial._check_schema(cur)
    need(c.execute("SELECT public.legacy30_read(v,'check') FROM public.legacy30_check LIMIT 2").fetchall()==[('legacy30',)],
         'Key mismatch.')


def check_copy(opts,key,db,token,spec,state=None):
    with session(opts,db,readonly=True) as c,c.transaction():
        validate_key(c,key)
        need(c.execute("""SELECT legacy30_read(source_id,'release')
                            FROM public.legacy30_release LIMIT 2""").fetchall()==[(token,)],
             'Existing destination differs from this source. No automatic replacement.')
        if state is not None:
            same(state,snapshot(c,spec,storage.FIELDS))
            need(c.execute('SELECT count(*) FROM legacy30_recall').fetchone()==(0,),
                 'Unexpected initial recall settings.')


def create_pending(admin,source):
    # CREATE DATABASE is a separate operation. Keep the pending copy inaccessible
    # until its connection permissions and time zone have been set explicitly.
    admin.execute(sql.SQL('CREATE DATABASE {} WITH TEMPLATE {} ALLOW_CONNECTIONS false')
                   .format(sql.Identifier(STAGE),sql.Identifier(source)))
    with admin.transaction():
        admin.execute('REVOKE ALL ON DATABASE legacy_30_pending FROM PUBLIC')
        admin.execute("ALTER DATABASE legacy_30_pending SET TimeZone TO 'UTC'")
        admin.execute('ALTER DATABASE legacy_30_pending ALLOW_CONNECTIONS true')


def run(opts,key):
    source=opts['dbname']
    need(TARGET=='legacy_30' and source not in ('postgres',TARGET,STAGE,'template0','template1'),
         'Source and destination must be different.')
    with session(opts,'postgres') as admin:
        need(admin.execute('SELECT pg_try_advisory_lock(%s)',(LOCK,)).fetchone()==(True,),
             'Another copy check is active.')
        info=db_info(admin,source)
        need(info and info[1:]==(True,True,False,True,-1,True),
             'Unexpected source ownership, privileges or collation.')
        need(not db_info(admin,STAGE),'A pending copy needs review. Nothing was overwritten.')
        settings=admin.execute("""SELECT setrole,unnest(setconfig) FROM pg_db_role_setting
                                  WHERE setdatabase=%s""",(info[0],)).fetchall()
        need(all(role==0 and opt.lower()=='timezone=utc' for role,opt in settings),
             'Source database has additional settings that require review.')
        no_clients(admin,source)
        step('Reading original in a read-only transaction')
        spec,triggers,state=original(opts)
        token=str(info[0])+'/'+signature(state)
        no_clients(admin,source)
        existing=db_info(admin,TARGET)
        if existing:
            need(existing[1:3]==(True,True),'Unexpected destination owner or availability.')
            check_copy(opts,key,TARGET,token,spec)
            print('PASS | Verified prior release. No copy or migration repeated.',flush=True)
            return 'existing'
        step('Creating private pending copy on the existing instance')
        create_pending(admin,source)
        pending=db_info(admin,STAGE)
        need(pending and pending[0]!=info[0] and pending[1:3]==(True,True),
             'Copy identity check failed.')
        step('Comparing the copy before migration')
        with session(opts,STAGE) as c,c.transaction():
            check_target(c)
            need(layout(c)==spec and trigger_states(c)==triggers,'Copy schema or trigger mismatch.')
            same(state,snapshot(c,spec))
            step('Encrypting only the pending copy')
            migrate(c,storage,key,spec,triggers)
            validate_key(c,key)
            same(state,snapshot(c,spec,storage.FIELDS))
            c.execute("CREATE TABLE public.legacy30_release (source_id bytea NOT NULL)")
            c.execute("INSERT INTO public.legacy30_release VALUES (legacy30_seal(%s,'release'))",(token,))
        step('Rechecking records, archive and key in a fresh session')
        check_copy(opts,key,STAGE,token,spec,state)
        no_clients(admin,source)
        spec2,triggers2,state2=original(opts)
        need(spec==spec2 and triggers==triggers2,'Source schema changed during preparation.')
        same(state,state2)
        no_clients(admin,source)
        no_clients(admin,STAGE)
        need(db_info(admin,source)==info and db_info(admin,STAGE)==pending and not db_info(admin,TARGET),
             'Database identity changed. Copy held for review.')
        step('Promoting verified copy to legacy_30')
        admin.execute('ALTER DATABASE legacy_30_pending RENAME TO legacy_30')
        need(db_info(admin,TARGET)[0]==pending[0],'Unexpected destination after rename.')
        check_copy(opts,key,TARGET,token,spec)
        print('PASS | Verified %d original tables and %d rows | original unchanged' %
              (len(spec),sum(sum(state[t].values()) for t in spec)),flush=True)
        return 'created'


def main():
    need(len(sys.argv)==3 and sys.argv[1]=='--prepare-copy'
         and re.fullmatch('[a-f0-9]{40}',sys.argv[2])
         and sys.argv[2]==os.getenv('RENDER_GIT_COMMIT')
         and os.getenv('RENDER_SERVICE_TYPE')=='web',
         'Explicit release command must match the Render commit.')
    opts,key=trial._render_options(os.environ)
    need(opts['dbname']=='legacy_bk4e','Unexpected production source.')
    run(opts,key)


if __name__=='__main__':
    try:
        main()
    except (Stop,trial.Stop) as exc:
        sys.exit('STOP | '+PHASE+' | '+str(exc))
    except Exception as exc:
        state=getattr(exc,'sqlstate',None)
        sys.exit('STOP | '+PHASE+' | '+type(exc).__name__+(' | SQLSTATE '+state if state else '')
                 +' | Inspect any pending copy before retrying. Private information withheld.')
