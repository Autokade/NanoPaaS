"""One deploy, start to finish.

Both entry points go through here: the git hook (a push) and the CLI
(`nanopaas build`, and later Jenkins). Keeping one code path means the
pipeline cannot drift from what a manual retry does.
"""

from __future__ import annotations

from pathlib import Path

from . import log
from .appconfig import load as load_config
from .config import Paths
from .docker_cli import DockerError, build, image_id
from .jenkins import TriggerError, reachable, trigger
from .release import ReleaseError, count_files, extract


class DeployError(RuntimeError):
    """A deploy stopped partway. The message is written for a human."""


def prepare_release(paths: Paths, app: str, repo: Path, sha: str) -> Path:
    """Stage 1: turn a commit into a directory on disk."""
    destination = paths.release(app, sha)
    try:
        extract(repo, sha, destination)
    except ReleaseError as exc:
        raise DeployError(f"release failed: {exc}") from exc

    log.info(f"release prepared ({count_files(destination)} files)")
    log.step(str(destination))
    return destination


def build_release(app: str, sha: str, context: Path) -> str:
    """Stage 2: turn that directory into an image tagged with the commit."""
    try:
        tag = build(context, app=app, sha=sha)
    except DockerError as exc:
        raise DeployError(str(exc)) from exc

    digest = image_id(tag)
    log.info(f"built {tag}")
    if digest:
        # The short digest is what you compare when you suspect a stale image.
        log.step(f"image {digest.removeprefix('sha256:')[:12]}")
    return tag


def run(paths: Paths, app: str, repo: Path, sha: str) -> str:
    """Extract, then either hand the build to CI or do it here.

    The release is always written first. CI clones the bare repo itself, but
    having the tree on disk means `nanopaas build` can retry locally when
    Jenkins is down, and step 4 has something to deploy from.
    """
    log.info(f"{app}: received {sha[:12]}")
    context = prepare_release(paths, app, repo, sha)

    settings = load_config(paths, app).ci

    if settings.enabled:
        if reachable(settings):
            try:
                trigger(settings, sha=sha, app=app)
                log.step("build running in CI; this push is done")
                return ""
            except TriggerError as exc:
                # Falling through to a local build is deliberate. A CI outage
                # should slow a deploy down, not block it outright.
                log.error(f"could not trigger CI: {exc}")
                log.step("falling back to a local build")
        else:
            log.step(f"CI at {settings.url} is unreachable; building locally")

    return build_release(app, sha, context)
