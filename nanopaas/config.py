"""Where nanopaas keeps its state on disk.

Everything lives under one root (default ~/.nanopaas) so the whole platform
can be inspected, backed up, or deleted in one place:

    repos/<app>.git          the bare repo you push to
    releases/<app>/<sha>/    the extracted source tree for one commit
    state/<app>.json         which release is live, and the previous one
"""

from __future__ import annotations

import os
from pathlib import Path

ENV_ROOT = "NANOPAAS_ROOT"
DEFAULT_ROOT = Path.home() / ".nanopaas"


class Paths:
    """Resolves every path nanopaas uses, from a single root."""

    def __init__(self, root: str | os.PathLike | None = None) -> None:
        chosen = root or os.environ.get(ENV_ROOT) or DEFAULT_ROOT
        self.root = Path(chosen).expanduser().resolve()

    @property
    def repos(self) -> Path:
        return self.root / "repos"

    @property
    def releases(self) -> Path:
        return self.root / "releases"

    @property
    def state(self) -> Path:
        return self.root / "state"

    def repo(self, app: str) -> Path:
        return self.repos / f"{app}.git"

    def release(self, app: str, sha: str) -> Path:
        return self.releases / app / sha

    def app_state(self, app: str) -> Path:
        return self.state / f"{app}.json"

    def ensure(self) -> "Paths":
        for directory in (self.repos, self.releases, self.state):
            directory.mkdir(parents=True, exist_ok=True)
        return self

    def __repr__(self) -> str:
        return f"Paths(root={self.root!s})"
