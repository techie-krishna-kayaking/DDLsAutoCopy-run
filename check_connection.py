"""Quick connection check — run: python check_connection.py [ENV]"""
import sys
from dotenv import load_dotenv
load_dotenv(".env")

from src.config_loader import load_config
from src.redshift_client import RedshiftClient

env = sys.argv[1] if len(sys.argv) > 1 else "PREPROD"
config = load_config("config.yaml", env_name=env)
conn = config["connection"]

# For AUTO discovery mode, connect using the JDBC default database.
database = conn["databases"][0]
if str(database).upper() == "AUTO":
    database = conn.get("_default_database") or database

client = RedshiftClient(
    host=conn["host"], port=conn["port"],
    user=conn["user"], password=conn["password"],
    database=database,
)
with client:
    row = client.fetch_all("SELECT current_user, current_database(), version();")
    print(f"User     : {row[0][0]}")
    print(f"Database : {row[0][1]}")
    print(f"Version  : {row[0][2][:80]}...")

    schemas = client.fetch_all("""
        SELECT nspname FROM pg_namespace
        WHERE nspname NOT LIKE 'pg_temp%%' AND nspname NOT LIKE 'pg_toast%%'
        ORDER BY nspname;
    """)

    # Apply config filters (exclude_schemas with wildcard support)
    import fnmatch
    filters = config.get("filters", {})
    exclude_schemas = filters.get("exclude_schemas", [])
    include_schemas = filters.get("include_schemas", [])
    if exclude_schemas:
        exact_excludes = [s for s in exclude_schemas if "*" not in s and "?" not in s]
        pattern_excludes = [s for s in exclude_schemas if "*" in s or "?" in s]
        schemas = [
            s for s in schemas
            if s[0] not in exact_excludes
            and not any(fnmatch.fnmatch(s[0], pat) for pat in pattern_excludes)
        ]
    if include_schemas:
        schemas = [s for s in schemas if s[0] in include_schemas]

    print(f"\nSchemas ({len(schemas)}):")
    for s in schemas:
        print(f"  - {s[0]}")

    print("\nObject counts (schemas with objects):")
    # Detect if prokind exists (newer Redshift)
    has_prokind = client.fetch_scalar("""
        SELECT 1 FROM information_schema.columns
        WHERE table_schema='pg_catalog' AND table_name='pg_proc' AND column_name='prokind' LIMIT 1;
    """) is not None

    for s in schemas:
        t = client.fetch_scalar(
            "SELECT count(*) FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace WHERE n.nspname=%s AND c.relkind='r'", (s[0],))
        v = client.fetch_scalar(
            "SELECT count(*) FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace WHERE n.nspname=%s AND c.relkind='v'", (s[0],))
        if has_prokind:
            f = client.fetch_scalar(
                "SELECT count(*) FROM pg_proc p JOIN pg_namespace n ON n.oid=p.pronamespace WHERE n.nspname=%s AND p.prokind='f'", (s[0],))
            p = client.fetch_scalar(
                "SELECT count(*) FROM pg_proc p JOIN pg_namespace n ON n.oid=p.pronamespace WHERE n.nspname=%s AND p.prokind='p'", (s[0],))
        else:
            f = client.fetch_scalar(
                "SELECT count(*) FROM pg_proc p JOIN pg_namespace n ON n.oid=p.pronamespace JOIN pg_language l ON l.oid=p.prolang WHERE n.nspname=%s AND l.lanname NOT IN ('internal','c') AND p.prorettype != 0", (s[0],))
            p = client.fetch_scalar(
                "SELECT count(*) FROM pg_proc p JOIN pg_namespace n ON n.oid=p.pronamespace JOIN pg_language l ON l.oid=p.prolang WHERE n.nspname=%s AND l.lanname NOT IN ('internal','c') AND p.prorettype = 0", (s[0],))
        if any([t, v, f, p]):
            print(f"  {s[0]:30s}  Tables: {t:>4d}  Views: {v:>4d}  Functions: {f:>4d}  Procedures: {p:>4d}")

print("\nConnection test PASSED.")
