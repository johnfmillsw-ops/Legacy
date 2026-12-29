"""On-demand historical catalog and shared assets. No user memories enter this module's providers.

The catalog is resolved by verified public metadata, not a model's guess.
Existing single-writer leases remain the sole generation entitlement. Requests
are committed before dispatch; ambiguous/failed attempts are never retried.
The daily limit conservatively includes all asset changes, even manual seeds.
"""
import base64
import json
import logging
import unicodedata
import os
import re
from difflib import SequenceMatcher
from datetime import datetime, timezone
from hashlib import sha256
from io import BytesIO
from pathlib import Path
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from psycopg.rows import dict_row
from philosopher_catalog import (
    CatalogUnavailable, _approved, normalize_alias, find_philosopher, asset_key,
    claim_asset, fail_asset, finish_questions, finish_portrait, review_asset,
    validate_question_bank,
)

NAME_LIMIT = 160
MAX_BANK = 100
MIN_AUTO_APPROVED_BANK = 50
LOGGER = logging.getLogger(__name__)
PACKAGED_BANKS = {"wd-q859": "plato_questions.txt", "wd-q1430": "marcus_aurelius_questions.txt"}
IMAGE_MODEL = "grok-imagine-image"
AUTO_REVIEWER = "Automated initial format checks; quality audit pending"
SOURCE = "https://www.wikidata.org/w/api.php"
# Common spelling hints only. Eligibility is still checked independently.
NAME_HINTS=("Plato","Aristotle","Socrates","Marcus Aurelius","Seneca","Epictetus",
            "Miyamoto Musashi","Confucius","Laozi","Zhuangzi","Mencius","Epicurus",
            "Diogenes","Heraclitus","Pythagoras","Cicero","Plotinus","Hypatia",
            "Immanuel Kant","René Descartes","David Hume","John Locke","Baruch Spinoza",
            "Friedrich Nietzsche","Arthur Schopenhauer","Søren Kierkegaard",
            "Mary Wollstonecraft","Thomas Aquinas","Augustine of Hippo",
            "Ibn Sina","Al-Farabi","Ibn Rushd","Al-Ghazali","Nagarjuna","Adi Shankara")
PLATO_REF = "https://plato.stanford.edu/entries/plato/ ; https://www.wikidata.org/wiki/Q859"
PLATO = {
    "id": "wd-q859", "display_name": "Plato", "death_year": -347,
    "aliases": ("plato", "platon", "plátōn", "plato of athens"),
    "historical_reference": PLATO_REF,
    "framework": (
        "Plato-inspired reflective dialogue: examine the distinction between appearance "
        "and reality, belief and knowledge, justice, the good, and the relationship "
        "between reason, desire, and character. Ask the writer to examine assumptions "
        "through specific experiences and alternative explanations. Do not claim to "
        "be the historical person, quote invented texts, diagnose, or assert the "
        "writer's beliefs. Respect their agency and uncertainty."
    ),
}


def clean_name(value):
    value = " ".join(value.split()) if isinstance(value, str) else ""
    if not 1 <= len(value) <= NAME_LIMIT or not any(c.isalpha() for c in value):
        raise ValueError("Enter a historical philosopher's name.")
    # Names only: no URLs, markup, free-form instructions or arbitrary prompts.
    if not all(c.isalpha() or c.isdigit() or c in " -.'’·" for c in value):
        raise ValueError("Enter a philosopher's name using letters and ordinary name punctuation.")
    return value


def _wikidata(**params):
    request = Request(
        SOURCE + "?" + urlencode({"format":"json", "formatversion":2, **params}),
        headers={"User-Agent":"LegacyPhilosophers/1.0 (historical philosopher catalog; https://legacy-4hsm.onrender.com)"},
    )
    try:
        with urlopen(request, timeout=8) as response:
            raw = response.read(2_000_001)
        if len(raw) > 2_000_000:
            raise ValueError("Oversized response")
        data = json.loads(raw)
        if not isinstance(data, dict) or data.get("error"):
            raise ValueError("Invalid metadata response")
        return data
    except (OSError, ValueError, TypeError) as exc:
        raise CatalogUnavailable("Historical catalog lookup is unavailable. No AI request was made.") from exc


def _claims(entity, key, referenced=False):
    result = []
    for claim in entity.get("claims", {}).get(key, []):
        if claim.get("rank") == "deprecated" or (referenced and not claim.get("references")):
            continue
        snak = claim.get("mainsnak", {})
        if snak.get("snaktype") == "value":
            result.append(snak.get("datavalue", {}).get("value"))
    return result


def _entity_id(value):
    return value.get("id") if isinstance(value, dict) else None


def historical_figure(entity, requested):
    """Require exact public name/alias, human, philosopher occupation, referenced
    historical death date and an English encyclopedia entry. Fail closed."""
    qid = entity.get("id", "")
    if not re.fullmatch(r"Q[1-9][0-9]{0,12}", qid):
        return None
    label = entity.get("labels", {}).get("en", {}).get("value", "")
    aliases = [x.get("value","") for x in entity.get("aliases", {}).get("en", [])]
    try:
        label = clean_name(label)
    except ValueError:
        return None
    names = {normalize_alias(label)}
    for candidate in aliases:
        try:
            names.add(normalize_alias(clean_name(candidate)))
        except ValueError:
            continue
    if normalize_alias(requested) not in names:
        return None
    if "Q5" not in {_entity_id(v) for v in _claims(entity,"P31")}:
        return None
    if "Q4964182" not in {_entity_id(v) for v in _claims(entity,"P106")}:
        return None
    if not entity.get("sitelinks",{}).get("enwiki",{}).get("title"):
        return None
    years = []
    # All known precise dates must be safely old; at least one must carry a reference.
    for value in _claims(entity,"P570"):
        if not isinstance(value,dict) or value.get("precision",0)<9:
            continue
        m = re.fullmatch(r"([+-])([0-9]+)-[0-9]{2}-[0-9]{2}T00:00:00Z",value.get("time",""))
        if m:
            year=int(m[2])*(-1 if m[1]=="-" else 1)
            if year: years.append(year)
    if not years or not _claims(entity,"P570",referenced=True):
        return None
    year=max(years)
    if not -10000<=year<=datetime.now(timezone.utc).year-101:
        return None
    return {
        "id":"wd-"+qid.lower(), "display_name":label, "death_year":year,
        "aliases":tuple(sorted(names)), "historical_reference":"https://www.wikidata.org/wiki/"+qid,
        "framework":(
            "Reflective dialogue inspired by the publicly documented philosophy of "+label+
            ". Emphasize its established philosophical methods and themes, but do not invent "
            "teachings, historical quotations, diagnoses or claims about the writer. Ask specific "
            "open questions grounded in the writer's own experiences, values and choices. "
            "Distinguish historical inspiration from the voice of the actual person. "
            "Maintain the writer's agency, privacy and uncertainty."
        ),
    }


class NameSuggestions(CatalogUnavailable):
    def __init__(self, names):
        super().__init__("Did you mean one of these historical philosophers?")
        self.names=list(dict.fromkeys(names))[:5]


def nearby_names(name, pairs):
    key=normalize_alias(name)
    scored={}
    for candidate,label in pairs:
        ratio=SequenceMatcher(None,key,normalize_alias(candidate),autojunk=False).ratio()
        if ratio>=0.62:
            scored[label]=max(ratio,scored.get(label,0))
    return sorted(scored,key=lambda value:(-scored[value],value.casefold()))[:5]


def resolve_public(name, lookup=_wikidata):
    name=clean_name(name)
    if normalize_alias(name) in PLATO["aliases"]:
        return dict(PLATO)
    data=lookup(action="wbsearchentities", search=name, language="en", type="item", limit=8)
    hits=[x for x in data.get("search",[])
          if re.fullmatch(r"Q[1-9][0-9]{0,12}",x.get("id",""))]
    key=normalize_alias(name)
    def exact_hit(hit):
        for value in (hit.get("label"),(hit.get("match") or {}).get("text")):
            if isinstance(value,str) and value.strip() and len(value)<=200:
                if normalize_alias(value)==key:
                    return True
        return False
    exact=[hit for hit in hits if exact_hit(hit)]
    ids=list(dict.fromkeys(hit["id"] for hit in (exact or hits[:4])))
    if not ids:
        raise CatalogUnavailable("No verified eligible historical philosopher matches that name. Try the full name.")
    details=lookup(action="wbgetentities", ids="|".join(ids), props="labels|aliases|claims|sitelinks", languages="en", sitefilter="enwiki")
    matches=[f for entity in details.get("entities",{}).values()
             if (f:=historical_figure(entity,name)) is not None]
    if len(matches)==1:
        return matches[0]
    candidates=[]
    for entity in details.get("entities",{}).values():
        label=entity.get("labels",{}).get("en",{}).get("value","")
        if label:
            verified=historical_figure(entity,label)
            if verified:
                candidates.append(verified["display_name"])
    if candidates:
        raise NameSuggestions(candidates)
    raise CatalogUnavailable("No unique verified historical philosopher matches that name. Try an exact full name.")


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


def register_verified(conn, figure, requested):
    """Serialize canonical aliases so variants cannot generate duplicate assets.
    Only server-verified metadata reaches this function, never client JSON."""
    with conn.transaction(), conn.cursor(row_factory=dict_row) as cur:
        cur.execute("SELECT pg_advisory_xact_lock(hashtext(%s))",("legacy-philosopher-catalog-registration",))
        # The seed predates the external IDs. Match its canonical name and its
        # registered aliases, as well as new figures' stable external IDs.
        canonical=normalize_alias(figure["display_name"])
        aliases={canonical,normalize_alias(requested)}
        cur.execute(
            """SELECT DISTINCT p.id,p.review_state,p.death_year FROM philosopher_catalog p
               LEFT JOIN philosopher_aliases a ON a.philosopher_id=p.id
               WHERE p.id=%s OR lower(p.display_name)=%s
                  OR a.alias_key=ANY(%s)""",
            (figure["id"],canonical,list(aliases)),
        )
        matches=cur.fetchall()
        if len(matches)>1 or (matches and matches[0]["review_state"]!="approved"):
            raise CatalogUnavailable("Historical identity requires manual review.")
        if matches:
            identifier=matches[0]["id"]
            if (identifier.startswith("wd-") and identifier!=figure["id"]) or abs(matches[0]["death_year"]-figure["death_year"])>2:
                raise CatalogUnavailable("Similar names refer to different historical people. Manual verification required.")
        else:
            identifier=figure["id"]
            cur.execute(
                """INSERT INTO philosopher_catalog
                   (id,display_name,death_year,historical_reference,review_state,reviewed_utc,reviewed_by,framework)
                   VALUES (%s,%s,%s,%s,'approved',NOW(),%s,%s)""",
                (identifier,figure["display_name"],figure["death_year"],figure["historical_reference"],
                 "Historical metadata verification",figure["framework"]),
            )
        for alias in sorted(aliases):
            cur.execute("INSERT INTO philosopher_aliases(alias_key,philosopher_id) VALUES (%s,%s) ON CONFLICT DO NOTHING",(alias,identifier))
            cur.execute("SELECT philosopher_id FROM philosopher_aliases WHERE alias_key=%s",(alias,))
            if cur.fetchone()["philosopher_id"]!=identifier:
                raise CatalogUnavailable("Historical name conflicts with another philosopher.")
    return figure_status(conn,identifier)


def resolve_figure(factory, name, authorize):
    """Exact catalog hit is free and does not contact external APIs."""
    name=clean_name(name)
    with factory() as conn:
        authorize(conn)
        existing=find_philosopher(conn,name)
        if existing:
            return figure_status(conn,existing["id"])
        with conn.cursor(row_factory=dict_row) as cur:
            cur.execute("""SELECT p.display_name,COALESCE(a.alias_key,p.display_name) AS alias
                           FROM philosopher_catalog p LEFT JOIN philosopher_aliases a ON a.philosopher_id=p.id
                           WHERE p.review_state='approved' ORDER BY p.id LIMIT 5000""")
            pairs=[(r["alias"],r["display_name"]) for r in cur.fetchall()]
        pairs.extend((alias,PLATO["display_name"]) for alias in PLATO["aliases"])
        pairs.extend((hint,hint) for hint in NAME_HINTS if normalize_alias(hint)!=normalize_alias(name))
        # Exact known catalog name has priority over fuzzy suggestions.
        if normalize_alias(name) not in PLATO["aliases"]:
            suggestions=nearby_names(name,pairs)
        else:
            suggestions=[]
    # No database connection held during public lookup.
    try:
        figure=resolve_public(name)
    except NameSuggestions as exc:
        raise NameSuggestions(suggestions+exc.names) from exc
    except CatalogUnavailable:
        if suggestions:
            raise NameSuggestions(suggestions)
        raise
    with factory() as conn:
        authorize(conn)
        return register_verified(conn,figure,name)


def generation_enabled():
    return os.environ.get("LEGACY_PHILOSOPHER_ASSET_GENERATION_ENABLED","").lower()=="true"


def daily_limit():
    raw=os.environ.get("LEGACY_PHILOSOPHER_ASSET_DAILY_LIMIT","6")
    if not raw.isdigit() or not 1<=int(raw)<=120:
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
                {"role":"user","content":"Historical philosopher: "+name+"\nReflective approach: "+figure["framework"]+"\nCreate an English question bank."},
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
                ". One mature historical philosopher, period-appropriate attire, dignified expression, "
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
