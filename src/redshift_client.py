"""Redshift connection client for 1-DE_Scripts-AutoCopy."""

from __future__ import annotations

from typing import Any

import redshift_connector

from src.logger import get_logger

logger = get_logger(__name__)


class RedshiftClient:
    """Thin wrapper around redshift_connector for executing queries."""

    def __init__(self, host: str, port: int, user: str, password: str, database: str) -> None:
        self.host = host
        self.port = port
        self.user = user
        self.password = password
        self.database = database
        self._conn: redshift_connector.Connection | None = None

    # -- context-manager support ------------------------------------------
    def __enter__(self) -> "RedshiftClient":
        self.connect()
        return self

    def __exit__(self, exc_type: Any, exc_val: Any, exc_tb: Any) -> None:
        self.close()

    # -- lifecycle --------------------------------------------------------
    def connect(self) -> None:
        """Open a connection to Redshift with autocommit to avoid aborted-transaction cascades."""
        logger.info(f"Connecting to Redshift: {self.host}:{self.port}/{self.database}")
        self._conn = redshift_connector.connect(
            host=self.host,
            port=self.port,
            database=self.database,
            user=self.user,
            password=self.password,
        )
        self._conn.autocommit = True
        logger.info("Connection established.")

    def close(self) -> None:
        """Close the connection if open."""
        if self._conn is not None:
            self._conn.close()
            self._conn = None
            logger.debug("Connection closed.")

    def clone(self) -> "RedshiftClient":
        """Create a new client with the same credentials (for worker threads)."""
        return RedshiftClient(
            host=self.host,
            port=self.port,
            user=self.user,
            password=self.password,
            database=self.database,
        )

    # -- query helpers ----------------------------------------------------
    def fetch_all(self, sql: str, params: tuple | None = None) -> list[tuple]:
        """Execute a query and return all rows."""
        assert self._conn is not None, "Not connected — call connect() first"
        with self._conn.cursor() as cur:
            cur.execute(sql, params)
            return cur.fetchall()

    def fetch_scalar(self, sql: str, params: tuple | None = None) -> Any:
        """Execute a query and return the first column of the first row."""
        rows = self.fetch_all(sql, params)
        if rows:
            return rows[0][0]
        return None
