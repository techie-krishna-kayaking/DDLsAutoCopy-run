#!/usr/bin/env python3
"""1-DE_Scripts-AutoCopy — Redshift DDL extraction, execution, deployment & GitHub push.

Usage:
    python main.py extract
    python main.py extract --env PREPROD
    python main.py extract --database <db> [--schema <schema>]
    python main.py execute --file ddl.sql
    python main.py execute --folder ./migrations/
    python main.py execute --sql "CREATE TABLE foo (id INT);"
    python main.py deploy --source PROD --target PREPROD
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
from src.ddl_deployer import deploy_cross_instance, DeployResult
from src.ddl_executor import execute_ddl, ExecutionResult as ExecResult
from src.ddl_extractor import (
    DDLExtractor,
    ExternalDDLExtractor,
    ExtractionResult,
    discover_databases,
)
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

    Supports auto-discovery mode: when databases is ["AUTO"], queries the instance
    to find all native and external databases automatically.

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
    auto_discover = databases == ["AUTO"]

    if database_filter:
        if not auto_discover and database_filter not in databases:
            logger.warning(
                f"Database '{database_filter}' not in config; extracting anyway."
            )
        databases = [database_filter]
        auto_discover = False

    exclude_schemas = filters.get("exclude_schemas", [])
    include_schemas = filters.get("include_schemas", [])
    object_types = filters.get("include_object_types", ["tables", "views", "functions", "procedures"])

    merged = ExtractionResult()
    connection_name = conn_cfg["name"]
    root_dir = output_cfg.get("root_dir", "output")

    # --- Auto-discovery mode: find all databases on the instance ---
    native_databases: list[str] = []
    external_databases: list[str] = []

    if auto_discover:
        # Connect to the default database (from JDBC URL) to discover others
        default_db = conn_cfg.get("_default_database", databases[0] if databases else "dev")
        discovery_client = RedshiftClient(
            host=conn_cfg["host"],
            port=conn_cfg["port"],
            user=conn_cfg["user"],
            password=conn_cfg["password"],
            database=default_db,
        )
        try:
            with discovery_client:
                discovered = discover_databases(discovery_client)
                for db in discovered:
                    if db.database_type == "local":
                        native_databases.append(db.name)
                    else:
                        external_databases.append(db.name)
                logger.info(
                    f"Auto-discovered: {len(native_databases)} native, "
                    f"{len(external_databases)} external database(s)."
                )
        except Exception as exc:
            logger.error(f"Auto-discovery failed: {exc}")
            logger.info("Falling back to JDBC URL database only.")
            native_databases = [default_db]
    else:
        native_databases = databases

    # --- Extract native databases (reconnect to each) ---
    for db in native_databases:
        logger.info(f"===== Native Database: {db} =====")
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

    # Write native database objects
    native_objects = [o for o in merged.objects]
    write_objects(native_objects, connection_name, root_dir, database_category="native_databases")

    # --- Extract external databases (datashare / Spectrum) ---
    external_result = ExtractionResult()
    if external_databases:
        # External databases are queried from the connected database via SVV views
        default_db = native_databases[0] if native_databases else conn_cfg.get("_default_database", "dev")
        ext_client = RedshiftClient(
            host=conn_cfg["host"],
            port=conn_cfg["port"],
            user=conn_cfg["user"],
            password=conn_cfg["password"],
            database=default_db,
        )
        try:
            with ext_client:
                for ext_db in external_databases:
                    logger.info(f"===== External Database: {ext_db} =====")
                    try:
                        ext_extractor = ExternalDDLExtractor(
                            client=ext_client,
                            database=ext_db,
                            schema_filter=schema_filter,
                        )
                        ext_result = ext_extractor.extract_all()
                        external_result.objects.extend(ext_result.objects)
                        external_result.errors.extend(ext_result.errors)
                    except Exception as exc:
                        msg = f"[{ext_db}] External database error: {exc}"
                        logger.error(msg)
                        external_result.errors.append(msg)
        except Exception as exc:
            logger.error(f"Failed to connect for external DB extraction: {exc}")
            external_result.errors.append(str(exc))

        # Write external database objects
        if external_result.objects:
            write_objects(external_result.objects, connection_name, root_dir, database_category="external_databases")

        # Merge into overall result
        merged.objects.extend(external_result.objects)
        merged.errors.extend(external_result.errors)

    all_databases = native_databases + external_databases
    _log_summary(merged, all_databases)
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


def run_execute(
    config: dict[str, Any],
    sql_statements: list[str] | None = None,
    files: list[str] | None = None,
    folders: list[str] | None = None,
) -> ExecResult:
    """Execute DDL statements on the configured Redshift instance.

    Args:
        config: Parsed config dict (with resolved connection).
        sql_statements: Inline SQL strings.
        files: Paths to .sql files.
        folders: Paths to folders containing .sql files.

    Returns:
        ExecutionResult.
    """
    conn_cfg = config["connection"]
    database = conn_cfg["databases"][0]

    client = RedshiftClient(
        host=conn_cfg["host"],
        port=conn_cfg["port"],
        user=conn_cfg["user"],
        password=conn_cfg["password"],
        database=database,
    )

    file_paths = [Path(f) for f in files] if files else None
    folder_paths = [Path(f) for f in folders] if folders else None

    with client:
        result = execute_ddl(
            client=client,
            statements=sql_statements,
            files=file_paths,
            folders=folder_paths,
        )

    _log_execution_summary(result)
    return result


def run_deploy(
    config: dict[str, Any],
    source_env: str,
    target_env: str,
    config_path: Path,
    database_filter: str | None = None,
    schema_filter: str | None = None,
    dry_run: bool = False,
    output_dir: str | None = None,
) -> DeployResult:
    """Export DDL from source env and deploy to target env.

    Args:
        config: Base config dict (used for filters/env definitions).
        source_env: Source environment name (e.g. PROD).
        target_env: Target environment name (e.g. PREPROD).
        config_path: Path to config file (for re-loading target env).
        database_filter: Limit to this database.
        schema_filter: Limit to this schema.
        dry_run: If True, extract only — do not execute on target.
        output_dir: Save extracted DDLs to disk before deploying.

    Returns:
        DeployResult.
    """
    # Load source config
    source_config = load_config(config_path, env_name=source_env)
    source_conn = source_config["connection"]

    # Load target config
    target_config = load_config(config_path, env_name=target_env)
    target_conn = target_config["connection"]

    source_database = database_filter or source_conn["databases"][0]

    filters = config.get("filters", {})
    object_types = filters.get("include_object_types", ["tables", "views", "functions", "procedures"])
    include_schemas = filters.get("include_schemas", [])
    exclude_schemas = filters.get("exclude_schemas", ["pg_internal"])

    source_client = RedshiftClient(
        host=source_conn["host"],
        port=source_conn["port"],
        user=source_conn["user"],
        password=source_conn["password"],
        database=source_database,
    )
    target_client = RedshiftClient(
        host=target_conn["host"],
        port=target_conn["port"],
        user=target_conn["user"],
        password=target_conn["password"],
        database=database_filter or target_conn["databases"][0],
    )

    with source_client, target_client:
        result = deploy_cross_instance(
            source_client=source_client,
            target_client=target_client,
            source_database=source_database,
            target_database=database_filter or target_conn["databases"][0],
            include_schemas=include_schemas if include_schemas else None,
            exclude_schemas=exclude_schemas,
            object_types=object_types,
            schema_filter=schema_filter,
            dry_run=dry_run,
            output_dir=Path(output_dir) if output_dir else None,
        )

    _log_deploy_summary(result)
    return result


def _log_execution_summary(result: ExecResult) -> None:
    """Log execution results."""
    logger.info("=" * 50)
    logger.info("DDL Execution Summary")
    logger.info(f"  Total statements    : {result.total}")
    logger.info(f"  Succeeded           : {result.succeeded}")
    logger.info(f"  Failed              : {result.failed}")
    logger.info("=" * 50)
    if result.failed:
        for d in result.details:
            if not d["success"]:
                logger.error(f"  FAILED: {d['sql']}")
                logger.error(f"          {d['error']}")


def _log_deploy_summary(result: DeployResult) -> None:
    """Log deploy results."""
    logger.info("=" * 50)
    logger.info("Deploy Summary")
    logger.info(f"  Objects extracted   : {len(result.extraction.objects)}")
    logger.info(f"  Extraction errors   : {len(result.extraction.errors)}")
    if result.dry_run:
        logger.info("  Mode                : DRY RUN (no execution)")
    else:
        logger.info(f"  Statements executed : {result.execution.total}")
        logger.info(f"  Succeeded           : {result.execution.succeeded}")
        logger.info(f"  Failed              : {result.execution.failed}")
    logger.info("=" * 50)


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="1-DE_Scripts-AutoCopy",
        description="Redshift DDL extraction, execution, deployment & GitHub push.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""\
Examples:
  python main.py extract
  python main.py --env PREPROD extract
  python main.py extract --database ib-dl-it
  python main.py extract --database ib-dl-it --schema edw_asis
  python main.py execute --sql "CREATE TABLE test (id INT);"
  python main.py execute --file migrations/001_create_table.sql
  python main.py execute --folder ./ddl_scripts/
  python main.py deploy --source PROD --target PREPROD
  python main.py deploy --source PROD --target PREPROD --schema edw_asis --dry-run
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

    # execute
    exec_p = sub.add_parser("execute", help="Execute DDL statements on Redshift")
    exec_p.add_argument("--sql", action="append", default=None,
                        help="Inline SQL statement(s) to execute (repeatable)")
    exec_p.add_argument("--file", action="append", default=None,
                        help="Path to .sql file(s) to execute (repeatable)")
    exec_p.add_argument("--folder", action="append", default=None,
                        help="Path to folder(s) containing .sql files (repeatable)")

    # deploy
    deploy_p = sub.add_parser("deploy", help="Export DDL from source env and deploy to target env")
    deploy_p.add_argument("--source", required=True,
                          help="Source environment (e.g. PROD)")
    deploy_p.add_argument("--target", required=True,
                          help="Target environment (e.g. PREPROD)")
    deploy_p.add_argument("--database", help="Limit to this database")
    deploy_p.add_argument("--schema", help="Limit to this schema")
    deploy_p.add_argument("--dry-run", action="store_true",
                          help="Extract only — do not execute on target")
    deploy_p.add_argument("--output-dir",
                          help="Save extracted DDLs to this folder before deploying")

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

        elif args.command == "execute":
            if not args.sql and not args.file and not args.folder:
                logger.error("At least one of --sql, --file, or --folder is required.")
                sys.exit(1)
            exec_result = run_execute(
                config,
                sql_statements=args.sql,
                files=args.file,
                folders=args.folder,
            )
            if exec_result.failed:
                logger.warning(f"Completed with {exec_result.failed} failure(s).")

        elif args.command == "deploy":
            deploy_result = run_deploy(
                config,
                source_env=args.source,
                target_env=args.target,
                config_path=config_path,
                database_filter=args.database,
                schema_filter=args.schema,
                dry_run=args.dry_run,
                output_dir=args.output_dir,
            )
            if deploy_result.execution.failed:
                logger.warning(f"Deploy completed with {deploy_result.execution.failed} failure(s).")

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
