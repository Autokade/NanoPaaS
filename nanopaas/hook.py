"""The `post-receive` entry point.

Git runs this once per push, with one line per updated ref on stdin:

    <old-sha> <new-sha> <refname>

Note what post-receive can and cannot do: by the time it runs, the refs are
already updated. Exiting non-zero makes Git report the hook failure to the
client, but it does NOT undo the push. Rejecting a push outright needs
pre-receive. We are deploying, not gatekeeping, so post-receive is correct —
a failed deploy should leave the commit in the repo so you can retry it.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

from . import log
from .config import Paths
from .deploy import DeployError, run

DELETED = "0" * 40


def parse_refs(stream) -> list[tuple[str, str, str]]:
    """Read the `<old> <new> <ref>` lines Git sends on stdin."""
    updates = []
    for line in stream:
        fields = line.split()
        if len(fields) != 3:
            continue
        updates.append((fields[0], fields[1], fields[2]))
    return updates


def deploy(paths: Paths, app: str, repo: Path, sha: str) -> int:
    """Run a deploy and translate any failure into an exit code.

    Remember post-receive cannot reject the push: a non-zero exit reports the
    failure to the client but the commit stays in the repo, which is what you
    want so it can be retried with `nanopaas build`.
    """
    try:
        run(paths, app, repo, sha)
    except DeployError as exc:
        log.error(str(exc))
        log.step(f"retry with: nanopaas build {app} --sha {sha[:12]}")
        return 1
    return 0


def main(argv: list[str] | None = None) -> int:
    # Read GIT_DIR before anything scrubs the environment. Inside a hook it
    # is often the relative path ".", so resolve it against the cwd Git set.
    repo = Path(os.environ.get("GIT_DIR", ".")).resolve()

    app = os.environ.get("NANOPAAS_APP") or repo.name.removesuffix(".git")
    branch = os.environ.get("NANOPAAS_BRANCH", "main")
    deploy_ref = f"refs/heads/{branch}"

    paths = Paths().ensure()
    updates = parse_refs(sys.stdin)

    if not updates:
        log.error("no ref updates on stdin - is this running as a git hook?")
        return 1

    for _old, new, ref in updates:
        if ref != deploy_ref:
            log.step(f"ignoring {ref} ({app} deploys from {branch} only)")
            continue
        if new == DELETED or set(new) == {"0"}:
            log.step(f"{branch} was deleted, nothing to deploy")
            continue
        return deploy(paths, app, repo, new)

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
