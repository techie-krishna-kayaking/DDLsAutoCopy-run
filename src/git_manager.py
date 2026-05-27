"""Git operations for committing and pushing generated DDL scripts."""

from __future__ import annotations

import os
import re
import subprocess
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from src.logger import get_logger

logger = get_logger(__name__)


def _run_git(args: list[str], cwd: Path) -> subprocess.CompletedProcess[str]:
    """Run a git command and return the result."""
    cmd = ["git"] + args
    logger.debug(f"git {' '.join(args)}")
    return subprocess.run(
        cmd,
        cwd=cwd,
        capture_output=True,
        text=True,
        check=False,
    )


class GitManager:
    """Handles git init, add, commit, and push for the output directory."""

    def __init__(self, config: dict[str, Any], project_root: Path) -> None:
        git_cfg = config.get("git", {})
        self.enabled: bool = git_cfg.get("enabled", False)
        self.repo_url: str = git_cfg.get("repo_url", "")
        self.branch: str = git_cfg.get("branch", "main")
        self.commit_prefix: str = git_cfg.get(
            "commit_message_prefix", "Auto-copy Redshift DDL scripts"
        )
        self.output_dir: str = config.get("output", {}).get("root_dir", "output")
        self.project_root = project_root

        # Resolve token from env var specified in config (e.g. GIT_TOKEN)
        token_env = git_cfg.get("token_env", "GIT_TOKEN")
        self.token: str = os.environ.get(token_env, "")

    # -- public API -------------------------------------------------------

    def push(self) -> None:
        """Stage generated files, commit, and push to the configured remote."""
        if not self.enabled:
            logger.info("Git push is disabled in config. Skipping.")
            return

        if not self.repo_url:
            raise ValueError("git.repo_url is not configured.")

        # Use the output directory as the git repo root so only extracted
        # files are pushed to the remote repository.
        cwd = self.project_root / self.output_dir
        cwd.mkdir(parents=True, exist_ok=True)

        self._ensure_repo(cwd)
        self._ensure_remote(cwd)
        self._checkout_branch(cwd)
        self._add_files(cwd)

        if not self._has_changes(cwd):
            logger.info("No changes to commit. Skipping push.")
            return

        self._commit(cwd)
        self._push(cwd)
        logger.info("Git push completed successfully.")

    # -- internals --------------------------------------------------------

    def _ensure_repo(self, cwd: Path) -> None:
        """Initialize a git repo if one does not exist."""
        if not (cwd / ".git").exists():
            logger.info("Initializing git repository.")
            result = _run_git(["init"], cwd)
            if result.returncode != 0:
                raise RuntimeError(f"git init failed: {result.stderr}")

    def _authenticated_url(self) -> str:
        """Inject token into HTTPS URL for authentication.

        Transforms: https://github.com/user/repo.git
        Into:       https://<token>@github.com/user/repo.git
        """
        if not self.token:
            return self.repo_url
        # Only inject into HTTPS URLs
        m = re.match(r"(https?://)(.*)", self.repo_url)
        if m:
            return f"{m.group(1)}{self.token}@{m.group(2)}"
        return self.repo_url

    def _ensure_remote(self, cwd: Path) -> None:
        """Add the 'origin' remote if it is missing."""
        auth_url = self._authenticated_url()
        result = _run_git(["remote"], cwd)
        remotes = result.stdout.strip().splitlines()
        if "origin" not in remotes:
            logger.info(f"Adding remote origin: {self.repo_url}")
            r = _run_git(["remote", "add", "origin", auth_url], cwd)
            if r.returncode != 0:
                raise RuntimeError(f"git remote add failed: {r.stderr}")
        else:
            # Update URL in case it changed
            _run_git(["remote", "set-url", "origin", auth_url], cwd)

    def _checkout_branch(self, cwd: Path) -> None:
        """Checkout (or create) the configured branch."""
        # Try to switch to existing branch first
        result = _run_git(["checkout", self.branch], cwd)
        if result.returncode != 0:
            logger.info(f"Creating branch: {self.branch}")
            result = _run_git(["checkout", "-b", self.branch], cwd)
            if result.returncode != 0:
                raise RuntimeError(f"git checkout -b failed: {result.stderr}")

    def _add_files(self, cwd: Path) -> None:
        """Stage all files in the output directory (which is the git repo root)."""
        _run_git(["add", ".", "--force"], cwd)

    def _has_changes(self, cwd: Path) -> bool:
        """Return True if there are staged changes."""
        result = _run_git(["diff", "--cached", "--quiet"], cwd)
        return result.returncode != 0

    def _commit(self, cwd: Path) -> None:
        timestamp = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")
        message = f"{self.commit_prefix} - {timestamp}"
        result = _run_git(["commit", "-m", message], cwd)
        if result.returncode != 0:
            raise RuntimeError(f"git commit failed: {result.stderr}")
        logger.info(f"Committed: {message}")

    def _push(self, cwd: Path) -> None:
        """Push to origin. Does NOT force-push."""
        result = _run_git(["push", "origin", self.branch], cwd)
        if result.returncode != 0:
            raise RuntimeError(
                f"git push failed (exit {result.returncode}): {result.stderr}"
            )
