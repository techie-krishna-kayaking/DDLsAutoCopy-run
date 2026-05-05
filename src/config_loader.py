"""YAML config loader for 1-DE_Scripts-AutoCopy.

Credentials live in a `.env` file (never committed).
The YAML config defines environment labels, output, git, and filter settings.
At runtime the selected environment (DEV / PREPROD / PROD) is resolved by
reading ``{ENV}_JDBC_URL``, ``{ENV}_USER``, ``{ENV}_PASSWORD`` from ``.env``.

JDBC URL format: ``jdbc:redshift://host:port/database``
"""

import os
import re
from pathlib import Path
from typing import Any

import yaml
from dotenv import load_dotenv

from src.logger import get_logger

logger = get_logger(__name__)

# jdbc:redshift://host:port/database
_JDBC_PATTERN = re.compile(r"jdbc:redshift://([^:]+):(\d+)/(.+)")


def load_config(config_path: Path, env_name: str | None = None) -> dict[str, Any]:
    """Load YAML config, load ``.env``, and resolve the chosen environment.

    Args:
        config_path: Path to the YAML config file.
        env_name: Environment key (e.g. ``DEV``, ``PREPROD``, ``PROD``).
                  Falls back to ``default_env`` in config, then ``DEV``.

    Returns:
        Parsed configuration dictionary with a ``connection`` key fully populated.

    Raises:
        FileNotFoundError: If the config file does not exist.
        ValueError: If required config sections or env vars are missing.
    """
    config_path = Path(config_path)
    if not config_path.exists():
        raise FileNotFoundError(f"Configuration file not found: {config_path}")

    # Load .env from project root (same dir as config by default)
    env_file = config_path.parent / ".env"
    if env_file.exists():
        load_dotenv(env_file)
        logger.info(f"Loaded .env from: {env_file}")
    else:
        logger.warning(f".env file not found at {env_file} — using existing environment variables.")

    logger.info(f"Loading configuration from: {config_path}")
    with open(config_path, "r") as f:
        config = yaml.safe_load(f)

    _validate_config(config)

    # Determine which environment to use
    env_name = (env_name or config.get("default_env", "DEV")).upper()
    _resolve_environment(config, env_name)

    return config


def _validate_config(config: dict[str, Any]) -> None:
    """Ensure required top-level keys exist."""
    for key in ("environments", "output"):
        if key not in config:
            raise ValueError(f"Missing required config section: '{key}'")

    if not config["environments"]:
        raise ValueError("At least one environment must be defined under 'environments'")


def _parse_jdbc_url(jdbc_url: str) -> tuple[str, int, str]:
    """Parse a JDBC Redshift URL into (host, port, database).

    Args:
        jdbc_url: e.g. ``jdbc:redshift://localhost:54391/ib-dl-it``

    Returns:
        Tuple of (host, port, database).

    Raises:
        ValueError: If the URL does not match the expected pattern.
    """
    m = _JDBC_PATTERN.match(jdbc_url)
    if not m:
        raise ValueError(
            f"Invalid JDBC URL: '{jdbc_url}'. "
            f"Expected format: jdbc:redshift://host:port/database"
        )
    return m.group(1), int(m.group(2)), m.group(3)


def _resolve_environment(config: dict[str, Any], env_name: str) -> None:
    """Populate ``config['connection']`` from .env variables for *env_name*.

    Expected env vars::

        {ENV}_JDBC_URL   — jdbc:redshift://host:port/database
        {ENV}_USER       — Redshift username
        {ENV}_PASSWORD   — Redshift password
        {ENV}_SCHEMA     — (optional) default schema
        {ENV}_DATABASES  — (optional) comma-separated list to override the DB from JDBC URL
    """
    envs = config["environments"]
    if env_name not in envs:
        raise ValueError(
            f"Environment '{env_name}' not defined in config.yaml. "
            f"Available: {list(envs.keys())}"
        )

    prefix = env_name
    jdbc_url = os.environ.get(f"{prefix}_JDBC_URL", "")
    user = os.environ.get(f"{prefix}_USER", "")
    password = os.environ.get(f"{prefix}_PASSWORD", "")
    schema = os.environ.get(f"{prefix}_SCHEMA", "")
    databases_override = os.environ.get(f"{prefix}_DATABASES", "")

    missing = []
    if not jdbc_url:
        missing.append(f"{prefix}_JDBC_URL")
    if not user:
        missing.append(f"{prefix}_USER")
    if not password:
        missing.append(f"{prefix}_PASSWORD")

    if missing:
        raise ValueError(
            f"Missing environment variables for '{env_name}': {', '.join(missing)}. "
            f"Add them to your .env file (see .env.example)."
        )

    host, port, default_db = _parse_jdbc_url(jdbc_url)

    # Use DATABASES override if set, otherwise use the DB from the JDBC URL
    if databases_override:
        if databases_override.strip().upper() == "AUTO":
            databases = ["AUTO"]
        else:
            databases = [d.strip() for d in databases_override.split(",") if d.strip()]
    else:
        databases = [default_db]

    env_meta = envs[env_name]
    connection_name = env_meta.get("connection_name", f"redshift-{env_name.lower()}")

    config["connection"] = {
        "name": connection_name,
        "host": host,
        "port": port,
        "user": user,
        "password": password,
        "databases": databases,
        "schema": schema or None,
        "_default_database": default_db,
    }

    logger.info(
        f"Environment: {env_name} | Host: {host}:{port} | "
        f"User: {user} | Databases: {databases}"
    )
