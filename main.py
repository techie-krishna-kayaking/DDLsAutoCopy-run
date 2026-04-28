#!/usr/bin/env python3
"""1-DE_Scripts-AutoCopy — Redshift DDL extraction and GitHub push automation.

Usage:
    python main.py extract
    python main.py extract --env PREPROD
    python main.py extract --database <db> [--schema <schema>]
    python main.py push
    python main.py extract-and-push
    python main.py --config config.yaml --env PROD extract-and-push
"""

from __future__ import annotations

import argparse
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from src.config_loader import load_config
from src.ddl_extractor import DDLExtractor, ExtractionResult
from src.file_writer import write_objects
from src.git_manager import GitManager
from src.logger import get_logger, set_debug
from src.redshift_client import RedshiftClient

PROJECT_ROOT = Path(__file__).resolve().parent

logger = get_logger(__name__)


# ---------------------------------------------------------------------------
# Core orchestration
# ---------------------------------------------------------------------------

def run_extraction(
    config: dict[str, Any],
    database_filter: str | None = None,
    schema_filter: str | None = None,
    max_workers: int = 1,
) -> ExtractionResult:
    """Connect to Redshift and extract DDL for all configured databases.

    Args:
        config: Parsed config dict.
        database_filter: If set, only extract from this database.
        schema_filter: If set, only extract from this schema.

    Returns:
        Merged ExtractionResult across all databases.
    """
    conn_cfg = config["connection"]
    filters = config.get("filters", {})
    output_cfg = config.get("output", {})

    databases: list[str] = conn_cfg["databases"]
    if database_filter:
        if database_filter not in databases:
            logger.warning(
                f"Database '{database_filter}' not in config; extracting anyway."
            )
        databases = [database_filter]

    exclude_schemas = filters.get("exclude_schemas", [])
    include_schemas = filters.get("include_schemas", [])
    object_types = filters.get("include_object_types", ["tables", "views", "functions", "procedures"])

    merged = ExtractionResult()

    for db in databases:
        logger.info(f"===== Database: {db} =====")
        client = RedshiftClient(
            host=conn_cfg["host"],
            port=conn_cfg["port"],
            user=conn_cfg["user"],
            password=conn_cfg["password"],
            database=db,
        )
        try:
            with client:
                extractor = DDLExtractor(
                    client=client,
                    database=db,
                    exclude_schemas=exclude_schemas,
                    include_schemas=include_schemas,
                    object_types=object_types,
                    schema_filter=schema_filter,
                    max_workers=max_workers,
                )
                result = extractor.extract_all()
                merged.objects.extend(result.objects)
                merged.errors.extend(result.errors)
        except Exception as exc:
            msg = f"[{db}] Database-level error: {exc}"
            logger.error(msg)
            merged.errors.append(msg)

    # Write to disk
    connection_name = conn_cfg["name"]
    root_dir = output_cfg.get("root_dir", "output")
    write_objects(merged.objects, connection_name, root_dir)

    _log_summary(merged, databases)
    _write_error_report(merged.errors)

    return merged


def _log_summary(result: ExtractionResult, databases: list[str]) -> None:
    """Log extraction counts."""
    tables = sum(1 for o in result.objects if o.object_type == "Table")
    views = sum(1 for o in result.objects if o.object_type == "View")
    funcs = sum(1 for o in result.objects if o.object_type == "Function")
    procs = sum(1 for o in result.objects if o.object_type == "Stored Procedure")

    logger.info("=" * 50)
    logger.info("Extraction Summary")
    logger.info(f"  Databases processed : {len(databases)}")
    logger.info(f"  Tables              : {tables}")
    logger.info(f"  Views               : {views}")
    logger.info(f"  Functions           : {funcs}")
    logger.info(f"  Stored Procedures   : {procs}")
    logger.info(f"  Errors              : {len(result.errors)}")
    logger.info("=" * 50)


def _write_error_report(errors: list[str]) -> None:
    """Persist errors to logs/ if any occurred."""
    if not errors:
        return
    log_dir = PROJECT_ROOT / "logs"
    log_dir.mkdir(parents=True, exist_ok=True)
    ts = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
    report = log_dir / f"error_report_{ts}.txt"
    report.write_text("\n".join(errors) + "\n", encoding="utf-8")
    logger.warning(f"Error report written to: {report}")


def run_push(config: dict[str, Any]) -> None:
    """Push generated scripts to GitHub."""
    gm = GitManager(config, PROJECT_ROOT)
    gm.push()


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="1-DE_Scripts-AutoCopy",
        description="Redshift DDL extraction and GitHub push automation.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""\
Examples:
  python main.py extract
  python main.py --env PREPROD extract
  python main.py extract --database ib-dl-it
  python main.py extract --database ib-dl-it --schema edw_asis
  python main.py push
  python main.py extract-and-push
  python main.py --config my_config.yaml --env PROD extract-and-push
""",
    )
    parser.add_argument(
        "--config", "-c",
        default="config.yaml",
        help="Path to YAML configuration file (default: config.yaml)",
    )
    parser.add_argument(
        "--env", "-e",
        default=None,
        help="Environment to use: DEV, PREPROD, PROD (default: from config.yaml)",
    )
    parser.add_argument(
        "--debug", "-d",
        action="store_true",
        help="Enable debug logging",
    )

    sub = parser.add_subparsers(dest="command", help="Command to run")

    # extract
    extract_p = sub.add_parser("extract", help="Extract DDL scripts from Redshift")
    extract_p.add_argument("--database", help="Extract only this database")
    extract_p.add_argument("--schema", help="Extract only this schema")
    extract_p.add_argument("--workers", "-w", type=int, default=None,
                           help="Parallel worker connections (default: from config or 4)")

    # push
    sub.add_parser("push", help="Push generated scripts to GitHub")

    # extract-and-push
    ep = sub.add_parser("extract-and-push", help="Extract DDL then push to GitHub")
    ep.add_argument("--database", help="Extract only this database")
    ep.add_argument("--schema", help="Extract only this schema")
    ep.add_argument("--workers", "-w", type=int, default=None,
                    help="Parallel worker connections (default: from config or 4)")

    return parser


def main() -> None:
    parser = build_parser()
    args = parser.parse_args()

    if not args.command:
        parser.print_help()
        sys.exit(0)

    if args.debug:
        set_debug(True)

    # Setup file logging
    log_file = PROJECT_ROOT / "logs" / "autocopy.log"
    get_logger(__name__, log_file=log_file)

    config_path = Path(args.config)
    try:
        config = load_config(config_path, env_name=args.env)
    except (FileNotFoundError, ValueError) as exc:
        logger.error(f"Configuration error: {exc}")
        sys.exit(1)

    try:
        # Resolve worker count: CLI flag > config > default (4)
        workers_arg = getattr(args, "workers", None)
        max_workers = workers_arg or config.get("extraction", {}).get("max_workers", 4)

        if args.command == "extract":
            result = run_extraction(
                config,
                database_filter=args.database,
                schema_filter=args.schema,
                max_workers=max_workers,
            )
            if result.errors:
                logger.warning(f"Completed with {len(result.errors)} error(s).")
        elif args.command == "push":
            run_push(config)
        elif args.command == "extract-and-push":
            result = run_extraction(
                config,
                database_filter=getattr(args, "database", None),
                schema_filter=getattr(args, "schema", None),
                max_workers=max_workers,
            )
            if result.errors:
                logger.warning(f"Completed extraction with {len(result.errors)} error(s).")
            run_push(config)
        else:
            parser.print_help()
            sys.exit(1)
    except Exception as exc:
        logger.exception(f"Fatal error: {exc}")
        sys.exit(1)


if __name__ == "__main__":
    main()
