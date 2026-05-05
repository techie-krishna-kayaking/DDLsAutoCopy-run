"""File writer — persists extracted DDL scripts to the output hierarchy."""

from __future__ import annotations

import os
import sys
from pathlib import Path

from src.ddl_extractor import ExtractedObject, build_sql_file_content
from src.logger import get_logger
from src.utils import sanitize_filename

logger = get_logger(__name__)

# Windows MAX_PATH is 260 chars; reserve room for the folder portion.
_WIN_MAX_PATH = 260


def _safe_path(p: Path) -> Path:
    """On Windows, prepend the extended-length prefix to bypass the 260-char limit."""
    if sys.platform == "win32":
        s = str(p.resolve())
        if not s.startswith("\\\\?\\"):
            return Path("\\\\?\\" + s)
    return p


def _truncate_filename(folder: Path, name: str, extension: str = ".sql") -> str:
    """Shorten the filename if the full path would exceed Windows MAX_PATH."""
    if sys.platform != "win32":
        return name + extension
    full_len = len(str(folder.resolve())) + 1 + len(name) + len(extension)
    if full_len <= _WIN_MAX_PATH:
        return name + extension
    excess = full_len - _WIN_MAX_PATH + 5  # extra margin
    truncated = name[: len(name) - excess]
    logger.warning(f"Truncated filename: {name}{extension} -> {truncated}{extension}")
    return truncated + extension


def write_objects(
    objects: list[ExtractedObject],
    connection_name: str,
    root_dir: str | Path = "output",
    database_category: str = "native_databases",
) -> list[Path]:
    """Write each extracted object to a .sql file under the correct hierarchy.

    output/<connection_name>/<database_category>/<database>/<schema>/<FolderLabel>/<name>.sql

    Args:
        objects: List of ExtractedObject instances.
        connection_name: Logical connection name (top-level folder).
        root_dir: Base output directory.
        database_category: "native_databases" or "external_databases".

    Returns:
        List of Path objects for every file written.
    """
    root = Path(root_dir)
    written: list[Path] = []
    errors: list[str] = []

    for obj in objects:
        folder = (
            root
            / sanitize_filename(connection_name)
            / database_category
            / sanitize_filename(obj.database)
            / sanitize_filename(obj.schema)
            / obj.folder_label
        )

        try:
            _safe_path(folder).mkdir(parents=True, exist_ok=True)

            filename = _truncate_filename(
                folder,
                sanitize_filename(obj.object_name),
            )
            filepath = _safe_path(folder / filename)

            content = build_sql_file_content(obj)
            filepath.write_text(content, encoding="utf-8")
            written.append(folder / filename)
        except OSError as exc:
            errors.append(f"{obj.schema}.{obj.object_name}: {exc}")
            logger.error(f"Failed to write {obj.schema}.{obj.object_name}: {exc}")

    if errors:
        logger.warning(f"{len(errors)} file(s) could not be written (see above).")

    logger.info(f"Wrote {len(written)} SQL file(s) under {root / sanitize_filename(connection_name)}")
    return written
