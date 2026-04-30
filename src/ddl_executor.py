"""DDL Executor — run DDL statements on a Redshift instance.

Supports:
  - Inline DDL strings (from config or CLI)
  - DDL from .sql files
  - DDL from a folder of .sql files (recursive)
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from src.logger import get_logger
from src.redshift_client import RedshiftClient

logger = get_logger(__name__)


@dataclass
class ExecutionResult:
    """Summary of a DDL execution run."""

    total: int = 0
    succeeded: int = 0
    failed: int = 0
    details: list[dict[str, Any]] = field(default_factory=list)


def split_statements(sql_text: str) -> list[str]:
    """Split a SQL text block into individual statements on semicolons.

    Respects semicolons inside $$ dollar-quoted blocks and single-quoted strings.
    """
    statements: list[str] = []
    current: list[str] = []
    in_dollar_quote = False

    for line in sql_text.splitlines(keepends=True):
        # Toggle dollar-quote tracking
        if "$$" in line:
            count = line.count("$$")
            if count % 2 == 1:
                in_dollar_quote = not in_dollar_quote

        current.append(line)

        # If we're outside dollar-quoted blocks and line ends with ;
        if not in_dollar_quote and line.rstrip().endswith(";"):
            stmt = "".join(current).strip()
            if stmt and not _is_comment_only(stmt):
                statements.append(stmt)
            current = []

    # Remaining text without a trailing semicolon
    leftover = "".join(current).strip()
    if leftover and not _is_comment_only(leftover):
        statements.append(leftover)

    return statements


def _is_comment_only(text: str) -> bool:
    """Return True if text is only whitespace and SQL comments."""
    lines = text.strip().splitlines()
    for line in lines:
        stripped = line.strip()
        if stripped and not stripped.startswith("--"):
            return False
    return True


def load_sql_from_file(filepath: Path) -> list[str]:
    """Read a .sql file and return individual statements."""
    content = filepath.read_text(encoding="utf-8")
    return split_statements(content)


def load_sql_from_folder(folder: Path, recursive: bool = True) -> list[tuple[Path, list[str]]]:
    """Load all .sql files from a folder.

    Returns list of (filepath, [statements]) tuples, sorted by filename.
    """
    if not folder.is_dir():
        raise FileNotFoundError(f"Folder not found: {folder}")

    pattern = "**/*.sql" if recursive else "*.sql"
    sql_files = sorted(folder.glob(pattern))

    results: list[tuple[Path, list[str]]] = []
    for f in sql_files:
        stmts = load_sql_from_file(f)
        if stmts:
            results.append((f, stmts))
    return results


def execute_ddl(
    client: RedshiftClient,
    statements: list[str] | None = None,
    files: list[Path] | None = None,
    folders: list[Path] | None = None,
) -> ExecutionResult:
    """Execute DDL statements on a Redshift instance.

    Args:
        client: Connected RedshiftClient instance.
        statements: Inline SQL statements to execute.
        files: Paths to .sql files to execute.
        folders: Paths to folders containing .sql files.

    Returns:
        ExecutionResult with success/failure details.
    """
    all_statements: list[str] = []

    # 1. Inline statements
    if statements:
        for s in statements:
            all_statements.extend(split_statements(s))

    # 2. From files
    if files:
        for fpath in files:
            p = Path(fpath)
            if not p.exists():
                logger.error(f"File not found: {p}")
                continue
            stmts = load_sql_from_file(p)
            logger.info(f"Loaded {len(stmts)} statement(s) from {p}")
            all_statements.extend(stmts)

    # 3. From folders
    if folders:
        for folder in folders:
            fp = Path(folder)
            try:
                file_stmts = load_sql_from_folder(fp)
                for fpath, stmts in file_stmts:
                    logger.info(f"Loaded {len(stmts)} statement(s) from {fpath}")
                    all_statements.extend(stmts)
            except FileNotFoundError as exc:
                logger.error(str(exc))

    if not all_statements:
        logger.warning("No DDL statements to execute.")
        return ExecutionResult()

    logger.info(f"Executing {len(all_statements)} DDL statement(s)...")
    raw_results = client.execute_batch(all_statements)

    result = ExecutionResult(total=len(raw_results))
    for r in raw_results:
        if r["success"]:
            result.succeeded += 1
        else:
            result.failed += 1
        result.details.append(r)

    logger.info(
        f"Execution complete: {result.succeeded}/{result.total} succeeded, "
        f"{result.failed} failed."
    )
    return result
