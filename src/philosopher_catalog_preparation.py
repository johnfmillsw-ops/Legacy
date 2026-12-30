"""Shared assets for selected catalog entries. No public registration or lookup.

Only trusted server-side tools can request preparation. The web picker only
reads released records. Existing leases and provider spending limits apply.
"""
import base64
import json
import logging
import unicodedata
import os
import re
from hashlib import sha256
from io import BytesIO
from pathlib import Path

from psycopg.rows import dict_row
from philosopher_catalog import (
    CatalogUnavailable, _approved, asset_key,
    claim_asset, fail_asset, finish_questions, finish_portrait, review_asset,
    validate_question_bank,
)

MAX_BANK = 100
MIN_AUTO_APPROVED_BANK = 50
LOGGER = logging.getLogger(__name__)
PACKAGED_BANKS = {
    "wd-q859": "plato_questions.txt",
    "wd-q1430": "marcus_aurelius_questions.txt",
    "wd-q9358": "nietzsche_questions.txt",
    "wd-q9215": "freud_questions.txt",
    "wd-q991": "dostoevsky_questions.txt",
    "wd-q1399": "machiavelli_questions.txt",
}
IMAGE_MODEL = "grok-imagine-image"
AUTO_REVIEWER = "Automated initial format checks; quality audit pending"

FIGURE_SQL = """SELECT p.id,p.display_name,p.death_year,
    (btrim(p.framework)<>'') AS conversational_ready,
    EXISTS (SELECT 1 FROM philosopher_assets a WHERE a.philosopher_id=p.id
      AND a.kind='questions' AND a.language='en' AND a.state='ready'
      AND a.review_state='approved') AS guided_ready,
    EXISTS (SELECT 1 FROM philosopher_assets a WHERE a.philosopher_id=p.id
      AND a.kind='portrait' AND a.language='und' AND a.state='ready'
      AND a.review_state='approved' AND a.portrait_data IS NOT NULL) AS portrait_ready
    FROM philosopher_catalog p WHERE p.id=%s AND p.review_state='approved'"""


def figure_status(conn, figure_id):
    with conn.cursor(row_factory=dict_row) as cur:
        cur.execute(FIGURE_SQL,(figure_id,))
        row=cur.fetchone()
        if not row:
            raise CatalogUnavailable("Philosopher is not available.")
        return row


def generation_enabled():
    return os.environ.get("LEGACY_PHILOSOPHER_ASSET_GENERATION_ENABLED","").lower()=="true"


def daily_limit():
    raw=os.environ.get("LEGACY_PHILOSOPHER_ASSET_DAILY_LIMIT","6")
    if not raw.isdigit() or not 1<=int(raw)<=20:
        raise PermissionError("Catalog generation limit is not valid.")
    return int(raw)


def _existing_state(cur, identifier, kind, language):
    cur.execute("""SELECT state,review_state,portrait_data IS NOT NULL AS has_bytes,
                   COALESCE(lease_expires_utc<=NOW(),FALSE) AS expired
                   FROM philosopher_assets WHERE philosopher_id=%s AND kind=%s AND language=%s""",
                (identifier,kind,language))
    return cur.fetchone()


def _bank_for(identifier):
    filename=PACKAGED_BANKS.get(identifier)
    if filename is None:
        return None
    return validate_questions((Path(__file__).parent/"philosopher_seed"/filename).read_text(encoding="utf-8").splitlines())


def usable_questions(value):
    """Retain only complete, distinct, format-valid questions; never invent replacements."""
    if not isinstance(value,(list,tuple)):
        raise ValueError("Question payload is not a list.")
    clean=[]
    seen=set()
    for item in value[:200]:
        if not isinstance(item,str):
            continue
        item=item.strip()
        key=" ".join(unicodedata.normalize("NFKC",item).casefold().split())
        if not 3<=len(item)<=220 or not item.endswith("?") or key in seen:
            continue
        if any(unicodedata.category(c).startswith("C") or c in "\r\n" for c in item):
            continue
        seen.add(key)
        clean.append(item)
        if len(clean)==MAX_BANK:
            break
    return validate_question_bank(clean) if clean else []


def parse_questions(content, finish_reason):
    """Recover fully decoded array elements only if the provider reports truncation."""
    if not isinstance(content,str) or len(content)>150000:
        raise ValueError("Invalid question response.")
    try:
        data=json.loads(content)
    except json.JSONDecodeError:
        if finish_reason!="length":
            raise
        match=re.match(r'^\s*\{\s*"questions"\s*:\s*\[',content)
        if not match:
            raise ValueError("Truncated response does not begin with a question array.")
        decoder=json.JSONDecoder()
        pos=match.end()
        data={"questions":[]}
        while len(data["questions"])<MAX_BANK:
            pos+=len(content[pos:])-len(content[pos:].lstrip())
            try:
                item,end=decoder.raw_decode(content,pos)
            except json.JSONDecodeError:
                break
            if not isinstance(item,str):
                break
            data["questions"].append(item)
            pos=end+len(content[end:])-len(content[end:].lstrip())
            if content[pos:pos+1]!=",":
                break
            pos+=1
    if not isinstance(data,dict):
        raise ValueError("Invalid question object.")
    return usable_questions(data.get("questions"))


def _recover_packaged_bank(cur, identifier, language, row, bank):
    """Only a failed, empty bank with a trusted packaged replacement may reopen.
    No paid retry can result: the caller must already have loaded the curated bank.
    Called under the catalog figure lock and global generation lock.
    """
    if bank is None or not row or row["state"]!="failed" or row["review_state"]!="pending":
        return row
    cur.execute("""SELECT EXISTS (SELECT 1 FROM philosopher_questions
                   WHERE philosopher_id=%s AND language=%s) AS has_questions""",
                (identifier,language))
    if cur.fetchone()["has_questions"]:
        return row
    cur.execute("""UPDATE philosopher_assets SET state='missing',updated_utc=NOW()
                   WHERE philosopher_id=%s AND kind='questions' AND language=%s
                   AND state='failed' AND review_state='pending'""",(identifier,language))
    return _existing_state(cur,identifier,"questions",language)


def _provider(kind, figure):
    """Exactly one configured Grok request, no SDK retries, no user content."""
    from llm import _get_client, DEFAULT_MODEL
    client=_get_client().with_options(max_retries=0,timeout=65.0)
    name=figure["display_name"]
    if kind=="questions":
        result=client.chat.completions.create(
            model=DEFAULT_MODEL,
            messages=[
                {"role":"system","content":"Write original philosophical reflection questions. Output only a JSON object with key questions containing 100 distinct, concise questions. Aim for 100; prioritize complete questions over count if the response limit approaches. No quotations, fabricated history, diagnoses, intrusive requests for identifying information, instructions for harm or leading claims about the reader. Ask about concrete decisions, experiences, assumptions, relationships, values and personal growth. Each question must be one line, end in a question mark, and be at most 220 characters. Aim for 8 to 18 words each."},
                {"role":"user","content":"Selected thinker: "+name+"\nReflective approach: "+figure["framework"]+"\nCreate an English question bank."},
            ],
            response_format={"type":"json_schema","json_schema":{
                "name":"reflection_bank","strict":True,
                "schema":{"type":"object","additionalProperties":False,
                          "properties":{"questions":{"type":"array","items":{"type":"string"}}},
                          "required":["questions"]}}},
            temperature=0.55,max_completion_tokens=5000,
        )
        choice=result.choices[0]
        msg=choice.message
        if getattr(msg,"tool_calls",None) or not isinstance(msg.content,str):
            raise ValueError("Unexpected question response")
        reason=getattr(choice,"finish_reason",None)
        questions=parse_questions(msg.content,reason)
        LOGGER.info("PHILOSOPHER_QUESTION_RESULT id=%s finish=%s valid_count=%d",
                    figure["id"],reason if reason in ("stop","length","content_filter") else "other",len(questions))
        return questions
    result=client.images.generate(
        model=IMAGE_MODEL,n=1,response_format="b64_json",
        prompt=("Original fine-art portrait inspired by historical representations of "+name+
                ". One person, period-appropriate attire, dignified expression, "
                "classical chiaroscuro, subdued parchment brown and charcoal, square crop centered head and shoulders. "
                "An artistic interpretation, not a modern photograph. No typography, frame, border, signature, "
                "logos, watermarks or extra figures."),
    )
    encoded=result.data[0].b64_json
    if not isinstance(encoded,str) or len(encoded)>14_000_000:
        raise ValueError("Invalid image response")
    return base64.b64decode(encoded,validate=True)


def validate_questions(value):
    result=validate_question_bank(value)
    if len(result)!=100 or any(len(q)>220 or not q.endswith("?") for q in result):
        raise ValueError("Bank must contain 100 distinct concise reflective questions.")
    return result


def normalize_portrait(data):
    from PIL import Image
    if not isinstance(data,bytes) or not 0<len(data)<=10_000_000:
        raise ValueError("Invalid portrait size.")
    with Image.open(BytesIO(data)) as image:
        if image.format not in ("JPEG","PNG","WEBP") or getattr(image,"is_animated",False) or not all(128<=n<=4096 for n in image.size):
            raise ValueError("Invalid portrait format or dimensions.")
        image.verify()
    with Image.open(BytesIO(data)) as image:
        image.thumbnail((768,768))
        output=BytesIO()
        image.convert("RGB").save(output,format="WEBP",quality=83,method=4)
        return output.getvalue()


def prepare_asset(factory, identifier, kind, authorize, confirmed, provider=_provider):
    """A cached/leased/rejected asset never reaches the provider. Claim before
    calling; release connection during calls. The limit is global and conservative."""
    language="en" if kind=="questions" else "und"
    asset_key(kind,language)
    if not re.fullmatch(r"[a-z0-9]+(?:-[a-z0-9]+)*",identifier) or len(identifier)>160:
        raise ValueError("Invalid philosopher.")
    if confirmed is not True:
        raise PermissionError("Explicit preparation confirmation is required.")
    with factory() as conn:
        with conn.transaction(),conn.cursor(row_factory=dict_row) as cur:
            authorize(conn)
            cur.execute("SELECT pg_advisory_xact_lock(hashtext(%s))",("legacy-philosopher-asset-daily-cap",))
            figure=_approved(cur,identifier,lock=True)
            row=_existing_state(cur,identifier,kind,language)
            bank=_bank_for(identifier) if kind=="questions" and (not row or row["state"] in ("missing","failed")) else None
            if kind=="questions":
                row=_recover_packaged_bank(cur,identifier,language,row,bank)
            if row and row["state"]!="missing":
                if row["state"]=="ready" and row["review_state"]=="approved" and (kind!="portrait" or row["has_bytes"]):
                    return {"status":"available","figure":figure_status(conn,identifier)}
                status="in_progress" if row["state"]=="generating" and not row["expired"] else "needs_review"
                return {"status":status,"figure":figure_status(conn,identifier)}
            if bank is None:
                if not generation_enabled():
                    raise PermissionError("New AI-generated assets are disabled. Existing assets remain available.")
                if not os.environ.get("XAI_API_KEY"):
                    raise PermissionError("AI provider configuration is missing.")
                if kind=="portrait":
                    # Check dependencies before spending.
                    try:
                        from PIL import Image  # noqa: F401
                    except ImportError as exc:
                        raise PermissionError("Portrait preparation requires the Pillow image library. No AI request made.") from exc
                cur.execute("""SELECT COUNT(*) AS n FROM philosopher_assets
                               WHERE state<>'missing' AND updated_utc>=date_trunc('day',NOW() AT TIME ZONE 'UTC') AT TIME ZONE 'UTC'""")
                if cur.fetchone()["n"]>=daily_limit():
                    raise PermissionError("Daily shared asset preparation limit reached. No AI request made.")
            lease=claim_asset(conn,identifier,kind,language)
            if lease["status"]!="claimed":
                return {"status":lease["status"],"figure":figure_status(conn,identifier)}
    # Lease transaction is committed and connection released before provider.
    try:
        if kind=="questions":
            result=validate_questions(bank) if bank is not None else usable_questions(provider(kind,figure))
            if not result:
                raise ValueError("No complete valid questions returned.")
        else:
            result=normalize_portrait(provider(kind,figure))
    except Exception as exc:
        status=getattr(exc,"status_code",None)
        LOGGER.warning("PHILOSOPHER_ASSET_FAILED id=%s kind=%s error=%s status=%s",
                       identifier,kind,type(exc).__name__,status if type(status) is int else "-")
        with factory() as conn:
            fail_asset(conn,identifier,kind,language,lease["lease_token"])
        raise CatalogUnavailable("Asset preparation failed; an upstream attempt may have been billed. Automatic retries are disabled.") from exc
    # If a database failure occurs after generation, keep the committed lease
    # for reconciliation rather than creating another paid request.
    with factory() as conn:
        with conn.transaction():
            if kind=="questions":
                finish_questions(conn,identifier,language,lease["lease_token"],result)
            else:
                digest=sha256(result).hexdigest()
                finish_portrait(conn,identifier,lease["lease_token"],"philosophers/"+identifier+"/"+digest+".webp","image/webp",digest,len(result))
                with conn.cursor() as cur:
                    cur.execute("UPDATE philosopher_assets SET portrait_data=%s WHERE philosopher_id=%s AND kind='portrait' AND language='und'",(result,identifier))
            approved=kind!="questions" or len(result)>=MIN_AUTO_APPROVED_BANK
            if approved:
                review_asset(conn,identifier,kind,language,True,
                             "Packaged original "+figure["display_name"]+" prompts" if bank is not None else AUTO_REVIEWER)
            if kind=="questions" and len(result)<MAX_BANK:
                LOGGER.warning("PHILOSOPHER_PARTIAL_BANK id=%s count=%d approved=%s",
                               identifier,len(result),approved)
        return {"status":"available" if approved else "needs_review","figure":figure_status(conn,identifier)}
