"""Per-app settings, stored as JSON next to the app's state.

Kept out of the generated hook deliberately: the hook is world-readable
(git needs to execute it), and this file holds a Jenkins API token. It is
written 0600 - owner only.
"""

from __future__ import annotations

import json
import os
from dataclasses import asdict, dataclass
from pathlib import Path

from .config import Paths


@dataclass
class CISettings:
    """How, and whether, to hand a push off to Jenkins."""

    url: str = ""        # e.g. http://localhost:8080
    job: str = ""        # e.g. hello-app-cd
    user: str = ""       # Jenkins user the API token belongs to
    token: str = ""      # API token, not the password

    @property
    def enabled(self) -> bool:
        # Every field is required; a half-configured trigger silently doing
        # nothing is worse than no trigger at all.
        return all([self.url, self.job, self.user, self.token])


@dataclass
class AppConfig:
    app: str
    ci: CISettings


def config_path(paths: Paths, app: str) -> Path:
    return paths.root / "apps" / f"{app}.json"


def load(paths: Paths, app: str) -> AppConfig:
    path = config_path(paths, app)
    if not path.is_file():
        return AppConfig(app=app, ci=CISettings())

    raw = json.loads(path.read_text())
    return AppConfig(app=app, ci=CISettings(**raw.get("ci", {})))


def save(paths: Paths, config: AppConfig) -> Path:
    path = config_path(paths, config.app)
    path.parent.mkdir(parents=True, exist_ok=True)

    path.write_text(json.dumps(asdict(config), indent=2) + "\n")
    # Written after the file exists, and before anything sensitive matters:
    # 0600 = owner read/write, nobody else. The token lives here.
    os.chmod(path, 0o600)
    return path
