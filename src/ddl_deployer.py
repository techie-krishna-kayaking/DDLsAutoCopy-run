"""DDL Deployer — export DDL from one instance and deploy to another.

Supports:
  - PROD → PREPROD, PREPROD → DEV, or any direction
  - Filtered by schema, object type, or specific objects
  - Dry-run mode to preview without executing
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from src.ddl_executor import ExecutionResult, split_statements
from src.ddl_extractor import DDLExtractor, ExtractionResult
from src.logger import get_logger
from src.redshift_client import RedshiftClient

logger = get_logger(__name__)


@dataclass
class DeployResult:
    """Outcome of a deploy operation."""

    extraction: ExtractionResult = field(default_factory=ExtractionResult)
    execution: ExecutionResult = field(default_factory=ExecutionResult)
    dry_run: bool = False


def deploy_cross_instance(
    source_client: RedshiftClient,
    target_client: RedshiftClient,
    source_database: str,
    target_database: str | None = None,
    include_schemas: list[str] | None = None,
    exclude_schemas: list[str] | None = None,
    object_types: list[str] | None = None,
    schema_filter: str | None = None,
    dry_run: bool = False,
    output_dir: Path | None = None,
) -> DeployResult:
    """Export DDL from source and execute on target.

    Args:
        source_client: Connected client to the source instance.
        target_client: Connected client to the target instance.
        source_database: Database name on the source.
        target_database: Database name on the target (defaults to source_database).
        include_schemas: Only export these schemas.
        exclude_schemas: Skip these schemas.
        object_types: Object types to include (tables, views, functions, procedures).
        schema_filter: Single schema shortcut filter.
        dry_run: If True, extract and save but do not execute on target.
        output_dir: If set, save extracted DDLs to this folder before deploying.

    Returns:
        DeployResult with extraction and execution details.
    """
    target_database = target_database or source_database
    object_types = object_types or ["tables", "views", "functions", "procedures"]
    exclude_schemas = exclude_schemas or ["pg_internal"]

    result = DeployResult(dry_run=dry_run)

    # --- Step 1: Extract from source ---
    logger.info(f"Extracting DDL from source: {source_database}")
    extractor = DDLExtractor(
        client=source_client,
        database=source_database,
        exclude_schemas=exclude_schemas,
        include_schemas=include_schemas or [],
        object_types=object_types,
        schema_filter=schema_filter,
    )
    extraction = extractor.extract_all()
    result.extraction = extraction

    if extraction.errors:
        logger.warning(f"Extraction completed with {len(extraction.errors)} error(s).")

    if not extraction.objects:
        logger.warning("No objects extracted — nothing to deploy.")
        return result

    logger.info(f"Extracted {len(extraction.objects)} object(s) from source.")

    # --- Step 2: Optionally save to disk ---
    if output_dir:
        output_dir = Path(output_dir)
        output_dir.mkdir(parents=True, exist_ok=True)
        for obj in extraction.objects:
            schema_dir = output_dir / obj.schema / obj.folder_label
            schema_dir.mkdir(parents=True, exist_ok=True)
            filepath = schema_dir / f"{obj.object_name}.sql"
            filepath.write_text(obj.ddl, encoding="utf-8")
        logger.info(f"Saved extracted DDLs to: {output_dir}")

    # --- Step 3: Execute on target ---
    if dry_run:
        logger.info("[DRY RUN] Skipping execution on target. DDLs extracted only.")
        return result

    logger.info(f"Deploying {len(extraction.objects)} object(s) to target: {target_database}")

    # Build deployment order: tables first, then views, functions, procedures
    order = {"Table": 0, "View": 1, "Function": 2, "Stored Procedure": 3}
    sorted_objects = sorted(extraction.objects, key=lambda o: order.get(o.object_type, 99))

    all_statements: list[str] = []
    for obj in sorted_objects:
        stmts = split_statements(obj.ddl)
        all_statements.extend(stmts)

    raw_results = target_client.execute_batch(all_statements)

    exec_result = ExecutionResult(total=len(raw_results))
    for r in raw_results:
        if r["success"]:
            exec_result.succeeded += 1
        else:
            exec_result.failed += 1
        exec_result.details.append(r)

    result.execution = exec_result

    logger.info(
        f"Deploy complete: {exec_result.succeeded}/{exec_result.total} succeeded, "
        f"{exec_result.failed} failed."
    )

    return result
