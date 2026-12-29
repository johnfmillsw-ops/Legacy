"""Server-shell administration of the philosopher catalog."""
import argparse
import re
from pathlib import Path
from urllib.parse import urlsplit

from database import database_connection
from philosopher_catalog import normalize_alias
from philosopher_catalog_preparation import clean_name

def parser():
    p = argparse.ArgumentParser(description=__doc__)
    commands = p.add_subparsers(dest="command", required=True)
    commands.add_parser("migrate", help="Apply the catalog policy migration")
    commands.add_parser("list", help="List approved figures and availability")
    add = commands.add_parser("add", help="Explicitly approve a new philosopher")
    add.add_argument("--id", required=True, help="Stable lowercase slug")
    add.add_argument("--name", required=True)
    add.add_argument("--reference", required=True, help="Source URL")
    add.add_argument("--framework", required=True, help="Reviewed philosophical approach")
    add.add_argument("--reviewer", required=True)
    add.add_argument("--death-year", type=int, help="Optional, negative for BCE")
    add.add_argument("--alias", action="append", default=[])
    return p

def main():
    p = parser()
    args = p.parse_args()
    if args.command == "add":
        if not re.fullmatch(r"[a-z0-9]+(?:-[a-z0-9]+)*", args.id) or len(args.id)>160:
            p.error("Use a lowercase ID containing letters, numbers and hyphens.")
        name = clean_name(args.name)
        aliases = {normalize_alias(clean_name(a)) for a in [name, *args.alias]}
        url = urlsplit(args.reference)
        if url.scheme not in ("https", "http") or not url.netloc:
            p.error("Provide a source URL.")
        framework, reviewer = args.framework.strip(), args.reviewer.strip()
        if not 1 <= len(framework) <= 4000 or not 1 <= len(reviewer) <= 200:
            p.error("Framework and reviewer are required. Keep the framework under 4001 characters.")
        if args.death_year is not None and (args.death_year == 0 or not -10000 <= args.death_year <= 9999):
            p.error("Death year must be a valid nonzero year, or omitted.")
    with database_connection() as conn:
        if args.command == "migrate":
            sql = Path(__file__).with_name("philosopher_catalog_policy_migration.sql").read_text()
            with conn.transaction():
                conn.execute(sql, prepare=False)
            print("Catalog policy migration applied.")
        elif args.command == "list":
            rows = conn.execute("""SELECT id,display_name,death_year
                                   FROM philosopher_catalog WHERE review_state='approved'
                                   ORDER BY display_name,id""").fetchall()
            for row in rows:
                print(row["id"], "|", row["display_name"])
        elif args.command == "add":
            with conn.transaction():
                conn.execute("SELECT pg_advisory_xact_lock(hashtext(%s))",
                             ("legacy-philosopher-catalog-registration",))
                rows = conn.execute("""SELECT p.id,p.display_name,a.alias_key
                                       FROM philosopher_catalog p LEFT JOIN philosopher_aliases a
                                       ON a.philosopher_id=p.id""").fetchall()
                for row in rows:
                    keys = {normalize_alias(row["display_name"])}
                    if row["alias_key"]:
                        keys.add(normalize_alias(row["alias_key"]))
                    if row["id"] == args.id or keys.intersection(aliases):
                        raise SystemExit("ID, name or alias already exists. Nothing added.")
                conn.execute("""INSERT INTO philosopher_catalog
                                (id,display_name,death_year,historical_reference,review_state,
                                 reviewed_utc,reviewed_by,framework)
                                VALUES (%s,%s,%s,%s,'approved',NOW(),%s,%s)""",
                             (args.id,name,args.death_year,args.reference,reviewer,framework))
                for alias in sorted(aliases):
                    conn.execute("INSERT INTO philosopher_aliases(alias_key,philosopher_id) VALUES (%s,%s)",
                                 (alias,args.id))
            print("Approved:",name)

if __name__ == "__main__":
    main()
