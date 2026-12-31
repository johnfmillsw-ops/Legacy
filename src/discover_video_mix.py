"""Compose video recommendations, independently of what the profile learns."""
from collections import Counter, defaultdict, deque
from datetime import datetime
import re

from database import database_connection
from discover_feed_cache import VIEWER_SQL
from discover_video_trends import snapshot

# Only an explicit selection counts as a viewing interest.
TOPICS = {
    "history": "History", "science": "Science", "animals": "Animals & nature",
    "travel": "Travel", "culture": "Pop culture", "tech": "Technology",
    "sports": "Sports", "food": "Food", "arts": "Arts & design",
    "business": "Business & money", "psychology": "Psychology",
    "relationships": "Dating & relationships",
}
PREFIX = "legacy-video:"
STEPS = ("interest", "culture", "interest", "model", "interest",
         "culture", "interest", "model", "culture", "interest")
_PUBLISHERS = {
    "history matters": "history", "the history guy": "history",
    "bbc earth": "animals", "rick steves": "travel",
    "3blue1brown": "science", "veritasium": "science", "kurzgesagt": "science",
    "engineering explained": "tech", "practical engineering": "tech",
    "marques brownlee": "tech", "mark rober": "science", "rick beato": "culture",
    "proko": "arts", "peter mckinnon": "arts", "food wishes": "food",
    "bon appetit": "food", "joshua weissman": "food", "psych2go": "psychology",
    "the school of life": "psychology", "the plain bagel": "business",
    "economics explained": "business",
}
_KEYWORDS = {
    "relationships": r"relationships?|dating|break[ -]?ups?|romance|romantic|fall(?:ing)? in love|marriage|married|divorc\w*|husband|wife|exes|your ex|ex[- ]partner|boyfriend|girlfriend|couples?|soulmates?|heartbr(?:eak|ok)\w*|lovers?|intimacy|love life|in love|finding love|togetherness|infidelity|attachment styles?|soul mates?|moving on from|toxic love|fall for you|online dating|love languages?|speed dating|courtship|flirting|situationship|unrequited love|toxic partner|cheating|narcissist|red flags|attracted to you|crush on|signs (?:he|she|they|someone) (?:likes?|loves?)",
    "history": r"history|historical|ancient|medieval|empires?|archaeolog\w*|pharaohs?|roman|ww[i12]+|world war|civil war|century|battle of|renaissance|dynasty|historians?",
    "animals": r"wildlife|predators?|animals?|pets?|zoo|birds?|dogs?|cats?|pupp\w+|kittens?|whales?|owls?|sharks?|tigers?|elephants?|lions?|dolphins?|reptiles?",
    "travel": r"travel\w*|destination\w*|touris\w+|road trip|backpacking|visit\w*|itinerar\w+|sightseeing|hidden gems|vacation\w*",
    "science": r"science|scientist\w*|physics|quantum|space|galaxy|astronom\w*|astronaut\w*|chemistry|biology|engineering|experiments?|universe|black holes?|theorem|atoms?|evolution|dna|math\w*",
    "culture": r"celebrity|celebrities|hollywood|actors?|actress\w*|red carpet|oscars?|emmys?|grammy\w*|movies?|films?|tv show|box office|netflix|comedy|comedians?|pop culture|musicians?|concert|albums?|songs?|music|marvel|fashion",
    "tech": r"software|coding|python|robots?|robotics|artificial intelligence|ai|digital|technology|tech|gadgets?|comput\w*|smartphone\w*|electric cars?",
    "sports": r"nba|mlb|nfl|nhl|soccer|tennis|basketball|football|baseball|olympic\w*|sports?|ufc|boxing",
    "food": r"cook\w*|recipes?|food|chefs?|culinary|kitchen|pasta|dinner|dessert\w*",
    "arts": r"design|draw\w*|painting\w*|photograph\w*|artist\w*|art|architecture",
    "business": r"money|econom\w*|invest\w*|business|entrepreneur\w*|finance|stocks?|wall street",
    "psychology": r"psycholog\w*|mental health|emotions?|stress|anxiety|depress\w*|habits?|self esteem",
}
_PATTERNS = {k: re.compile(r"\b(?:" + pattern + r")\b", re.I) for k, pattern in _KEYWORDS.items()}


def topic_for(row):
    # Only use public video metadata. The first sentences carry less channel
    # boilerplate than the tail of a long description.
    title = row["title"].replace("_", " ")
    desc = (row.get("description") or "")[:180]
    if _PATTERNS["relationships"].search(title + " " + desc):
        return "relationships"
    topic = row.get("public_topic")
    if topic in TOPICS:
        return topic
    for key, pattern in _PATTERNS.items():
        if pattern.search(title):
            return key
    channel = (row.get("source_name") or "").strip().casefold()
    if channel in _PUBLISHERS:
        return _PUBLISHERS[channel]
    return next((key for key, pattern in _PATTERNS.items() if pattern.search(desc)), "other")


def save_preferences(owner, profile, choices):
    """Scope writes to these video controls. Never change tracking or consent."""
    if set(choices) != set(TOPICS) or any(v not in ("more","auto","hide") for v in choices.values()):
        raise ValueError("Invalid video choices.")
    with database_connection() as conn, conn.cursor() as cur:
        cur.execute("SELECT id FROM profiles WHERE id=%s AND owner_id=%s FOR UPDATE", (profile,owner))
        if not cur.fetchone():
            raise PermissionError()
        cur.execute(VIEWER_SQL, (owner,))
        if (cur.fetchone() or {}).get("id") != profile:
            raise PermissionError()
        cur.execute("""DELETE FROM discover_preferences
                       WHERE owner_id=%s AND topic_id=ANY(%s)""",
                    (owner, [PREFIX+k for k in TOPICS]))
        for key, label in TOPICS.items():
            if choices[key] == "auto":
                continue
            cur.execute("""INSERT INTO discover_topics(id,name,language)
                           VALUES (%s,%s,'en') ON CONFLICT(id) DO NOTHING""",
                        (PREFIX+key, "Videos / "+label))
            cur.execute("""INSERT INTO discover_preferences(owner_id,topic_id,weight)
                           VALUES (%s,%s,%s)""",
                        (owner, PREFIX+key, 1 if choices[key] == "more" else 0))


def _sort_key(row):
    stamp = row.get("published_utc")
    stamp = stamp.timestamp() if isinstance(stamp, datetime) else 0
    rate = row.get("velocity") or 0
    return (-rate, -stamp, row["id"])


def mix(catalog, fresh, choices):
    """Interleave three independent queues. Journal frequency has no vote
    in the topic or pop-culture queues. Return each selected video once.
    """
    fav = [k for k in TOPICS if choices.get(k)=="more"]
    hidden = {k for k in TOPICS if choices.get(k)=="hide"}
    model, public, by_topic = [], [], defaultdict(deque)
    titles, ids = set(), set()
    for row in [*catalog, *fresh]:
        topic = topic_for(row)
        title = " ".join(row["title"].casefold().split())
        vid = row.get("youtube_id") or row.get("canonical_url") or row["id"]
        if topic in hidden or title in titles or vid in ids:
            continue
        titles.add(title)
        ids.add(vid)
        card = (topic, row)
        public.append(card)
        if row.get("personalized"):
            model.append(card)
    for card in sorted(public, key=lambda c: _sort_key(c[1])):
        by_topic[card[0]].append(card)

    picks, used, recent, counts = [], set(), [], Counter()
    last_model = None
    while len(used) < len(public):
        # An unselected relationship topic gets at most one slot per ten,
        # even at the end of the list. Never fill the tail with repetitions.
        def ok(t):
            return t != "relationships" or t in fav or t not in recent[-9:]

        available = {}
        for t, queue in by_topic.items():
            while queue and queue[0][1]["id"] in used:
                queue.popleft()
            if queue and ok(t):
                available[t] = queue[0]
        if not available:
            break
        lane = STEPS[len(picks) % len(STEPS)]
        choice = None
        if lane == "interest" and fav:
            options = [t for t in fav if t in available]
            if options:
                t = min(options, key=lambda k: (counts[k], k in recent[-1:],
                                                _sort_key(available[k][1])))
                choice = available[t]
        elif lane == "culture":
            choice = available.get("culture")
        elif lane == "model":
            # Keep the exact Discover model order inside this lane, rotating
            # topics when there are alternatives to the previous model pick.
            spare = None
            for t,row in model:
                if row["id"] in used or not ok(t):
                    continue
                if spare is None:
                    spare = (t,row)
                if t != last_model and t not in recent[-1:]:
                    choice = (t,row)
                    break
            choice = choice or spare
        if not choice:
            lane = "variety"
            options = [t for t in available if t not in ("culture","relationships")]
            if not options:
                options = [t for t in available if t != "relationships"]
            if not options:
                if "relationships" not in fav:
                    break
                options = list(available)
            t = min(options, key=lambda k: (k in recent[-1:], recent[-9:].count(k),
                                            _sort_key(available[k][1])))
            choice = available[t]
        topic,row = choice
        if lane == "model":
            last_model = topic
        if lane == "interest":
            counts[topic] += 1
        used.add(row["id"])
        recent.append(topic)
        picks.append(dict(row, personalized=lane in ("interest","model"), video_lane=lane))
    return picks


def video_feed(owner, profile, catalog, bucket, *, shorts_only):
    with database_connection() as conn, conn.cursor() as cur:
        cur.execute("SET TRANSACTION READ ONLY")
        cur.execute("SET LOCAL statement_timeout = '5s'")
        cur.execute("WITH viewer AS (" + VIEWER_SQL + """)
            SELECT dc.enabled, v.id AS profile_id, v.revision, v.cutoff, dp.topic_id, dp.weight
            FROM discover_categories dc
            LEFT JOIN viewer v ON v.id=%s
            LEFT JOIN discover_preferences dp ON dp.owner_id=v.owner_id AND dp.topic_id=ANY(%s)
            WHERE dc.id='videos'
        """, (owner, profile, [PREFIX+k for k in TOPICS]))
        state = cur.fetchall()
        if not state or not state[0]["enabled"]:
            return [], None
        current = state[0]
        choices = None
        if current["profile_id"] == profile:
            choices = {r["topic_id"][len(PREFIX):]: "more" if r["weight"] > 0.5 else "hide"
                       for r in state if r.get("topic_id")}
        fresh = snapshot(cur, bucket, shorts_only)
    # If permissions changed between reads, discard the old personal order.
    valid = (choices is not None and all(
        r.get("profile_id") == profile and r.get("revision") == current["revision"]
        and r.get("generated_utc") and r["generated_utc"] > current["cutoff"]
        for r in catalog if r.get("personalized")))
    if not valid:
        catalog = [dict(r,personalized=False) for r in sorted(catalog, key=_sort_key)]
    rows = mix(catalog, fresh, choices or {})
    return rows, choices
