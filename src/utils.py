"""Small shared helpers for 1-DE_Scripts-AutoCopy."""

import re


def sanitize_filename(name: str) -> str:
    """Make a string safe for use as a filename (preserves dots for extensions).

    Replaces characters that are problematic on Windows/macOS/Linux
    but keeps hyphens, underscores, dots, and spaces.
    """
    # Remove or replace characters illegal in most file-systems
    name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", name)
    # Collapse consecutive underscores
    name = re.sub(r"_{2,}", "_", name)
    return name.strip()
