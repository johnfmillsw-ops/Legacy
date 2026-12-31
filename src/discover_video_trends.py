"""Opt-in public YouTube metadata. No user input or account identifiers.

The same channels are read once per hour for the whole app. Nothing is added
to the catalog. Previously reviewed catalog items retain their database status.
"""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import os
import re
import threading
import time
from xml.etree import ElementTree

from discover_collector import MAX_FEED_BYTES, ATOM, MEDIA, YOUTUBE, parse_date
from discover_fetch import fetch_feed
from discover_quality import prepare_content

# Code-reviewed channel IDs. A database disable takes precedence.
CHANNELS = {
    "UC8-Th83bH_thdKZDJCrn88g": ("The Tonight Show", "culture"),
    "UCdtXPiqI2cLorKaPrfpKc4g": ("Entertainment Tonight", "culture"),
    "UCIsbLox_y9dCIMLd8tdC6qg": ("Vanity Fair", "culture"),
    "UC9MAhZQQd9egwWCxrwSIsJQ": ("HISTORY", "history"),
    "UCZwU2G-KVl-P-O-B35chZOQ": ("History Hit", "history"),
    "UCZYTClx2T1of7BRZ86-8fow": ("SciShow", "science"),
    "UC7_gcs09iThXybpVgjHZ_7g": ("PBS Space Time", "science"),
    "UCkEBDbzLyH-LbB2FgMoSMaQ": ("Animal Planet", "animals"),
    "UCINb0wqPz-A0dV9nARjJlOQ": ("The Dodo", "animals"),
    "UCPsil91i8gN0XLIbwl3vqsw": ("Lonely Planet", "travel"),
    "UC0Ize0RLIbGdH5x4wI45G-A": ("Drew Binsky", "travel"),
    "UCftwRNsjfRo08xYE31tkiyw": ("WIRED", "tech"),
    "UCiWLfSweyRNmLpgEHekhoAg": ("ESPN", "sports"),
}
FEEDS = {k: "https://www.youtube.com/feeds/videos.xml?channel_id=" + k for k in CHANNELS}
_LOCK = threading.Lock()
_snapshots = {}
_worker = None


def enabled():
    return os.getenv("LEGACY_VIDEO_TRENDS") == "1"


def allowed_channels(cur):
    cur.execute("""
        SELECT s.source_url FROM discover_sources s
        WHERE s.enabled IS FALSE
    """)
    denied = {key for row in cur.fetchall() for key in CHANNELS if key in row["source_url"]}
    return [key for key in CHANNELS if key not in denied]


def _parse(payload, key, now, prior):
    if len(payload) > MAX_FEED_BYTES or b"\x00" in payload:
        return []
    if b"<!DOCTYPE" in payload.upper() or b"<!ENTITY" in payload.upper():
        return []
    root = ElementTree.fromstring(payload)
    root_channel = root.findtext(YOUTUBE + "channelId")
    if root.tag != ATOM + "feed" or root_channel not in (key, None):
        return []
    source, topic = CHANNELS[key]
    result = []
    for node in root.findall(ATOM + "entry")[:30]:
        if node.findtext(YOUTUBE + "channelId", root_channel) != key:
            continue
        vid = node.findtext(YOUTUBE + "videoId") or ""
        if not re.fullmatch(r"[A-Za-z0-9_-]{11}", vid):
            continue
        links = {l.get("href", "") for l in node.findall(ATOM + "link")
                 if l.get("rel", "alternate") == "alternate"}
        stem = "https://www.youtube.com/"
        short = stem + "shorts/" + vid in links
        url = stem + ("shorts/" if short else "watch?v=") + vid
        if url not in links:
            continue
        published = parse_date(node.findtext(ATOM + "published"))
        if not published:
            continue
        age = (now - published).total_seconds() / 3600
        if not 0 <= age <= 14 * 24:
            continue
        title = node.findtext(ATOM + "title") or ""
        desc = node.findtext(".//" + MEDIA + "description") or ""
        item, _ = prepare_content(dict(
            id="yt:" + vid, title=title[:500], description=desc[:600], canonical_url=url,
            thumbnail_url="https://i.ytimg.com/vi/" + vid + "/hqdefault.jpg",
            content_type="video", category_id="videos", source_name=source, published_utc=published,
            youtube_id=vid, short=short, channel=key, public_topic=topic, personalized=False))
        if not item:
            continue
        stats = node.find(".//" + MEDIA + "statistics")
        value = stats.get("views", "") if stats is not None else ""
        views = int(value) if re.fullmatch(r"[0-9]{1,15}", value) else None
        previous = prior.get(vid)
        rate = None
        if views is not None:
            rate = views / max(2, age)
            if previous and previous.get("views") is not None:
                elapsed = (now - previous["observed"]).total_seconds() / 3600
                if elapsed >= 0.25:
                    rate = max(0, views - previous["views"]) / elapsed
        item.update(views=views, observed=now, velocity=rate)
        result.append(item)
    return result


def _refresh():
    from database import database_connection
    now = datetime.now(timezone.utc)
    bucket = int(now.timestamp() // 3600)
    with database_connection() as conn, conn.cursor() as cur:
        cur.execute("SET TRANSACTION READ ONLY")
        cur.execute("SELECT enabled FROM discover_categories WHERE id='videos'")
        if not (cur.fetchone() or {}).get("enabled"):
            return
        channels = allowed_channels(cur)
    with _LOCK:
        prior = {r["youtube_id"]: r for r in _snapshots.get(bucket - 1, ())}
    # No connection is held while waiting for a public feed.
    def fetch(key):
        try:
            data = fetch_feed(FEEDS[key], set(FEEDS.values()))
            return _parse(data, key, now, prior), None
        except Exception as exc:
            return [], type(exc).__name__
    with ThreadPoolExecutor(max_workers=3) as pool:
        results = list(pool.map(fetch, channels))
    rows = tuple(row for group, _ in results for row in group)
    errors = [err for _,err in results if err]
    with _LOCK:
        for stamp in list(_snapshots):
            if stamp < bucket - 1:
                _snapshots.pop(stamp)
        _snapshots[bucket] = rows
    measured = sum(row["velocity"] is not None for row in rows)
    shorts = sum(row["short"] for row in rows)
    summary = f" | first error {errors[0]}" if errors else ""
    print(f"[Discover] Public video feeds | {len(channels)-len(errors)}/{len(channels)} responding | "
          f"{len(rows)} recent | {shorts} Shorts | {measured} with view data{summary}", flush=True)


def _loop():
    while enabled():
        try:
            _refresh()
        except Exception as error:
            print("[Discover] Public feed refresh unavailable | " + type(error).__name__, flush=True)
        time.sleep(max(60, 3602 - time.time() % 3600))


def start():
    global _worker
    if enabled():
        with _LOCK:
            if _worker is None or not _worker.is_alive():
                _worker = threading.Thread(target=_loop, name="discover-public-videos", daemon=True)
                _worker.start()


def snapshot(cur, bucket, shorts_only):
    if not enabled():
        return []
    with _LOCK:
        rows = _snapshots.get(bucket) or _snapshots.get(bucket - 1, ())
    if not rows:
        return []
    channels = set(allowed_channels(cur))
    rows = [row for row in rows if row["channel"] in channels
            and (row["short"] or not shorts_only)]
    if not rows:
        return []
    # A public video already in the local catalog is handled only through
    # that catalog, including pending, blocked, disabled and expired results.
    ids = {row["youtube_id"] for row in rows}
    cur.execute("""
        SELECT external_id, canonical_url FROM discover_content
        WHERE content_type='video'
    """)
    known = set()
    for row in cur.fetchall():
        if row["external_id"] in ids:
            known.add(row["external_id"])
        known.update(re.findall(r"(?<![A-Za-z0-9_-])[A-Za-z0-9_-]{11}(?![A-Za-z0-9_-])",
                                row["canonical_url"] + " " + row["external_id"]))
    return [row for row in rows if row["youtube_id"] not in known]
