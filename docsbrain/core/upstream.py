"""Fetch an upstream git repository efficiently.

Docs repositories are big and keep many versions. We only need the latest of
each, so we make a blobless, shallow clone with no checkout, list folders from
the git tree (no file contents needed), and then check out only the folders
the adapter asks for (sparse checkout), which downloads just those files.
"""

from __future__ import annotations

import logging
import subprocess
from pathlib import Path

log = logging.getLogger(__name__)


def git(args: list[str], cwd: Path | None = None) -> str:
    log.debug("git %s", " ".join(args))
    res = subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, text=True)
    return res.stdout


class GitUpstream:
    def __init__(self, cache_dir: Path, repo: str, ref: str):
        self.dir = cache_dir
        self.repo = repo
        self.ref = ref

    def ensure_clone(self, offline: bool = False) -> None:
        if not (self.dir / ".git").exists():
            if offline:
                raise SystemExit(f"No upstream cache at {self.dir}; run `make sync` (with network) first")
            self.dir.parent.mkdir(parents=True, exist_ok=True)
            log.info("Cloning %s (blobless, shallow) into %s", self.repo, self.dir)
            git(["clone", "--filter=blob:none", "--no-checkout", "--depth", "1",
                 "--branch", self.ref, self.repo, str(self.dir)])
        elif not offline:
            log.info("Fetching %s from upstream", self.ref)
            git(["fetch", "--depth", "1", "--filter=blob:none", "origin", self.ref], cwd=self.dir)
            git(["update-ref", "HEAD", "FETCH_HEAD"], cwd=self.dir)

    def commit(self) -> str:
        return git(["rev-parse", "HEAD"], cwd=self.dir).strip()

    def commit_date(self) -> str:
        return git(["log", "-1", "--format=%cI", "HEAD"], cwd=self.dir).strip()

    def list_dirs(self, tree_path: str) -> list[str]:
        out = git(["ls-tree", "-d", "--name-only", "HEAD", tree_path.rstrip("/") + "/"], cwd=self.dir)
        return [line.rsplit("/", 1)[-1] for line in out.splitlines() if line]

    def list_files(self, tree_path: str, recursive: bool = False) -> list[str]:
        args = ["ls-tree", "--name-only", "HEAD"]
        if recursive:
            args.insert(1, "-r")
        out = git([*args, tree_path.rstrip("/") + "/"], cwd=self.dir)
        return [line for line in out.splitlines() if line]

    def show(self, path: str) -> str:
        """Read one file from HEAD, whether or not it is checked out."""
        return git(["show", f"HEAD:{path}"], cwd=self.dir)

    def checkout(self, patterns: list[str]) -> None:
        log.info("Sparse checkout of %d upstream folders", len(patterns))
        git(["sparse-checkout", "set", "--no-cone", *patterns], cwd=self.dir)
        git(["reset", "--hard", "--quiet", "HEAD"], cwd=self.dir)
