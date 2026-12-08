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


def release_image(app: str, sha: str) -> str:
    """The tag a built release lives under."""
    from .docker_cli import image_tag

    return image_tag(app, sha)


def go_live(paths: Paths, app: str, sha: str, tag: str) -> str:
    """Start the new version, prove it healthy, then move traffic to it.

    The order is the whole point. The old container keeps serving until the
    new one has answered /healthz, so a container that cannot start causes
    no outage at all - just a failed deploy.
    """
    from . import proxy, runtime, state as state_mod

    current = state_mod.load(paths, app)
    port = runtime.free_port()

    log.info(f"starting {tag}")
    container = runtime.start(app, tag, sha, port)

    try:
        runtime.wait_healthy(port)
    except runtime.RuntimeError_ as exc:
        # Clean up the failed container, show why, and leave the old one
        # serving. Nothing about the live site has changed at this point.
        log.error(str(exc))
        tail = runtime.logs(container)
        if tail:
            log.step("last lines from the container:")
            for line in tail.splitlines()[-15:]:
                log.step(f"  {line}")
        runtime.stop(container)
        raise DeployError("new version failed its health check; nothing changed")

    try:
        proxy.point(app, port)
    except proxy.ProxyError as exc:
        runtime.stop(container)
        raise DeployError(str(exc)) from exc

    promoted = state_mod.promote(
        current,
        state_mod.Release(
            sha=sha,
            tag=tag,
            container=container,
            port=port,
            deployed_at=state_mod.now(),
        ),
    )
    state_mod.save(paths, promoted)

    # The old container is stopped only after traffic has moved, so any
    # request already in flight on it finishes.
    if promoted.previous.exists:
        log.step(f"previous release {promoted.previous.sha[:12]} kept for rollback")
        runtime.stop(promoted.previous.container)

    log.info(f"{app} is live at http://{app}.localhost ({sha[:12]})")
    return container


def rollback(paths: Paths, app: str) -> str:
    """Put the previous release back, health-checking it like any deploy."""
    from . import proxy, runtime, state as state_mod

    current = state_mod.load(paths, app)
    if not current.previous.sha:
        raise DeployError(f"no previous release recorded for {app}")

    target = current.previous
    log.info(f"rolling {app} back to {target.sha[:12]}")

    port = runtime.free_port()
    container = runtime.start(app, target.tag, target.sha, port)

    try:
        runtime.wait_healthy(port)
    except runtime.RuntimeError_ as exc:
        runtime.stop(container)
        raise DeployError(f"the previous release is unhealthy too: {exc}")

    proxy.point(app, port)

    swapped = state_mod.swap(current)
    swapped.current.container = container
    swapped.current.port = port
    swapped.current.deployed_at = state_mod.now()
    state_mod.save(paths, swapped)

    runtime.stop(swapped.previous.container)
    log.info(f"{app} rolled back to {target.sha[:12]}")
    return container
