"""What is running right now, and what to go back to.

One JSON file per app. Deliberately human-readable: when a deploy goes
wrong at an awkward hour, you want to be able to read and hand-edit this
with a text editor, not query a database.
"""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path

from .config import Paths


@dataclass
class Release:
    """One running (or previously running) version of an app."""

    sha: str = ""
    tag: str = ""
    container: str = ""
    port: int = 0
    deployed_at: str = ""

    @property
    def exists(self) -> bool:
        return bool(self.container)


@dataclass
class AppState:
    app: str
    current: Release = field(default_factory=Release)
    previous: Release = field(default_factory=Release)


def now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def load(paths: Paths, app: str) -> AppState:
    path = paths.app_state(app)
    if not path.is_file():
        return AppState(app=app)

    raw = json.loads(path.read_text())
    return AppState(
        app=app,
        current=Release(**raw.get("current", {})),
        previous=Release(**raw.get("previous", {})),
    )


def save(paths: Paths, state: AppState) -> Path:
    path = paths.app_state(state.app)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(asdict(state), indent=2) + "\n")
    return path


def promote(state: AppState, release: Release) -> AppState:
    """Make `release` current, and remember what it displaced.

    Only one generation of history is kept. Rolling back twice should mean
    "go forward again", not an undo stack - a deeper history invites someone
    to walk back through versions whose images may no longer exist.
    """
    return AppState(app=state.app, current=release, previous=state.current)


def swap(state: AppState) -> AppState:
    """Exchange current and previous. Used by rollback."""
    return AppState(app=state.app, current=state.previous, previous=state.current)
