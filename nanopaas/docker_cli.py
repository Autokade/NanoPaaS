"""Build release directories into Docker images.

Named docker_cli rather than docker so it can never be confused with the
docker-py package. We shell out to the real CLI on purpose: the commands in
this file are the same ones you would type by hand, so when a build misbehaves
you can copy the command out of the log and run it yourself.
"""

from __future__ import annotations

import shutil
import subprocess
import threading
from datetime import datetime, timezone
from pathlib import Path

from . import log
from .release import clean_git_env

# Builds that hang (a frozen apt mirror, a prompt waiting on stdin) would
# otherwise block the push forever. 15 minutes is generous for a web app.
DEFAULT_BUILD_TIMEOUT = 900

IMAGE_NAMESPACE = "nanopaas"
SHORT_SHA = 12


class DockerError(RuntimeError):
    """Docker is unusable, or a docker command failed."""


class BuildError(DockerError):
    """The image could not be built."""


def image_tag(app: str, sha: str, namespace: str = IMAGE_NAMESPACE) -> str:
    """nanopaas/hello:b9631da400e0

    Tagging by commit means every deploy is addressable forever, and a
    rollback is just "run the previous tag" rather than a rebuild.
    """
    return f"{namespace}/{app}:{sha[:SHORT_SHA]}"


def require_docker() -> None:
    if shutil.which("docker") is None:
        raise DockerError(
            "docker is not on PATH. On WSL: Docker Desktop > Settings > "
            "Resources > WSL Integration, then enable this distro."
        )
    probe = subprocess.run(
        ["docker", "version", "--format", "{{.Server.Version}}"],
        capture_output=True,
        text=True,
        env=clean_git_env(),
    )
    if probe.returncode != 0:
        detail = (probe.stderr or probe.stdout).strip().splitlines()
        raise DockerError(
            f"docker is installed but the daemon is unreachable: "
            f"{detail[0] if detail else 'unknown error'}"
        )


def build(
    context: Path,
    *,
    app: str,
    sha: str,
    timeout: int = DEFAULT_BUILD_TIMEOUT,
) -> str:
    """Build `context` into an image tagged with the commit, and return the tag."""
    context = Path(context)
    dockerfile = context / "Dockerfile"

    if not dockerfile.is_file():
        raise BuildError(
            "no Dockerfile at the root of the pushed repo "
            "(nanopaas builds from ./Dockerfile)"
        )

    require_docker()
    tag = image_tag(app, sha)

    command = [
        "docker", "build",
        "--tag", tag,
        # Labels make containers findable later: `docker ps --filter
        # label=nanopaas.app=hello` is how step 4 locates what to replace.
        "--label", f"{IMAGE_NAMESPACE}.app={app}",
        "--label", f"{IMAGE_NAMESPACE}.sha={sha}",
        # Standard OCI labels, so `docker inspect` tells anyone which commit
        # a running image came from without consulting nanopaas at all.
        "--label", f"org.opencontainers.image.revision={sha}",
        "--label", f"org.opencontainers.image.created={_utc_now()}",
        "--file", str(dockerfile),
        str(context),
    ]

    log.info(f"building {tag}")
    exit_code = _stream(command, timeout=timeout)

    if exit_code != 0:
        raise BuildError(f"docker build exited {exit_code}")

    return tag


def image_id(tag: str) -> str | None:
    """The image's content digest, or None if the tag does not exist."""
    result = subprocess.run(
        ["docker", "image", "inspect", "--format", "{{.Id}}", tag],
        capture_output=True,
        text=True,
        env=clean_git_env(),
    )
    if result.returncode != 0:
        return None
    return result.stdout.strip() or None


def _stream(command: list[str], *, timeout: int) -> int:
    """Run a command, relaying its output live, and enforce a hard timeout.

    The output is pumped by a separate thread rather than checked inline in
    the read loop. A build that hangs *silently* produces no lines at all, so
    an inline deadline check would never fire — the main thread has to be the
    one holding the clock.
    """
    process = subprocess.Popen(
        command,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,  # interleave both, so errors keep their place
        text=True,
        bufsize=1,  # line buffered: the push sees progress as it happens
        env=clean_git_env(),
    )

    def pump() -> None:
        if process.stdout is None:
            return
        for line in process.stdout:
            log.step(line.rstrip())

    reader = threading.Thread(target=pump, daemon=True)
    reader.start()

    try:
        process.wait(timeout=timeout)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait()
        reader.join(timeout=5)
        raise BuildError(f"build exceeded {timeout}s and was killed") from None

    reader.join(timeout=5)
    return process.returncode


def _utc_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
