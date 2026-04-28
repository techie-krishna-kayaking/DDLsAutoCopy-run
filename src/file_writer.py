"""File writer — persists extracted DDL scripts to the output hierarchy."""

from __future__ import annotations

from pathlib import Path

from src.ddl_extractor import ExtractedObject, build_sql_file_content
from src.logger import get_logger
from src.utils import sanitize_filename

logger = get_logger(__name__)


def write_objects(
    objects: list[ExtractedObject],
    connection_name: str,
    root_dir: str | Path = "output",
) -> list[Path]:
    """Write each extracted object to a .sql file under the correct hierarchy.

    output/<connection_name>/native_databases/<database>/<schema>/<FolderLabel>/<name>.sql

    Args:
        objects: List of ExtractedObject instances.
        connection_name: Logical connection name (top-level folder).
        root_dir: Base output directory.

    Returns:
        List of Path objects for every file written.
    """
    root = Path(root_dir)
    written: list[Path] = []

    for obj in objects:
        folder = (
            root
            / sanitize_filename(connection_name)
            / "native_databases"
            / sanitize_filename(obj.database)
            / sanitize_filename(obj.schema)
            / obj.folder_label
        )
        folder.mkdir(parents=True, exist_ok=True)

        filename = sanitize_filename(obj.object_name) + ".sql"
        filepath = folder / filename

        content = build_sql_file_content(obj)
        filepath.write_text(content, encoding="utf-8")
        written.append(filepath)

    logger.info(f"Wrote {len(written)} SQL file(s) under {root / sanitize_filename(connection_name)}")
    return written
