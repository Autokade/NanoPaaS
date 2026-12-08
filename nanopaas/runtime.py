"""Starting, health-checking and stopping application containers."""

from __future__ import annotations

import json
import socket
import subprocess
import time
import urllib.error
import urllib.request

from . import log
from .docker_cli import DockerError, IMAGE_NAMESPACE
from .release import clean_git_env

HEALTH_PATH = "/healthz"
HEALTH_TIMEOUT = 60       # seconds to wait for a container to answer
HEALTH_INTERVAL = 1.0     # seconds between attempts
CONTAINER_PORT = 8000     # what the app listens on inside the container


class RuntimeError_(DockerError):
    """A container could not be started, or never became healthy."""


def docker(*args: str, check: bool = True) -> str:
    result = subprocess.run(
        ["docker", *args], capture_output=True, text=True, env=clean_git_env()
    )
    if check and result.returncode != 0:
        # Report everything Docker said, not one line of it. Docker often
        # ends with a generic "Run 'docker run --help'" and puts the real
        # cause above; picking the last line hides exactly what you need.
        detail = (result.stderr or result.stdout).strip()
        raise RuntimeError_(
            f"docker {' '.join(args[:2])} failed (exit {result.returncode})\n"
            + "\n".join(f"       {line}" for line in detail.splitlines())
        )
    return result.stdout.strip()


def image_exists(tag: str) -> bool:
    """Is this image present on the local daemon?"""
    result = subprocess.run(
        ["docker", "image", "inspect", tag],
        capture_output=True,
        text=True,
        env=clean_git_env(),
    )
    return result.returncode == 0


def free_port() -> int:
    """Ask the kernel for an unused port.

    Binding to port 0 makes the OS pick one, and we read it back before
    closing. There is a race - something else could take it in the gap - but
    the alternative, scanning a fixed range, has the same race and a worse
    failure mode.
    """
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


def start(app: str, tag: str, sha: str, port: int) -> str:
    """Run a container and return its id. Does not check health."""
    # Check first, so a missing image produces an explanation rather than
    # a wall of Docker usage text. The usual cause is deploying before CI
    # has finished building the commit.
    if not image_exists(tag):
        raise RuntimeError_(
            f"image {tag} is not on this machine yet.\n"
            f"       If CI is still building, wait for it; "
            f"otherwise build it locally with:\n"
            f"         python3 -m nanopaas build {app} --sha {sha[:12]}"
        )

    name = f"nanopaas-{app}-{sha[:12]}"

    # Remove a leftover with the same name, so a retry after a crash works.
    docker("rm", "-f", name, check=False)

    container = docker(
        "run",
        "--detach",
        "--name", name,
        # Bound to loopback only: the proxy is the way in, not the container.
        "--publish", f"127.0.0.1:{port}:{CONTAINER_PORT}",
        "--env", f"PORT={CONTAINER_PORT}",
        "--env", f"NANOPAAS_RELEASE={sha[:12]}",
        "--label", f"{IMAGE_NAMESPACE}.app={app}",
        "--label", f"{IMAGE_NAMESPACE}.sha={sha}",
        # Restart if it dies, but not if we stopped it deliberately.
        "--restart", "unless-stopped",
        tag,
    )
    log.step(f"started {name} on 127.0.0.1:{port}")
    return container


def wait_healthy(port: int, *, timeout: int = HEALTH_TIMEOUT) -> None:
    """Poll /healthz until it answers 200, or give up.

    This is the gate that makes the deploy safe: traffic only moves after a
    container has proven it can serve. A container that starts and then
    crashes on its first request never gets any.
    """
    url = f"http://127.0.0.1:{port}{HEALTH_PATH}"
    deadline = time.monotonic() + timeout
    last_error = "no attempt made"
    attempts = 0

    while time.monotonic() < deadline:
        attempts += 1
        try:
            with urllib.request.urlopen(url, timeout=3) as response:
                if response.status == 200:
                    log.step(f"healthy after {attempts} attempt(s)")
                    return
                last_error = f"HTTP {response.status}"
        except urllib.error.HTTPError as exc:
            last_error = f"HTTP {exc.code}"
        except Exception as exc:  # connection refused while it boots
            last_error = str(exc)
        time.sleep(HEALTH_INTERVAL)

    raise RuntimeError_(
        f"{url} never became healthy within {timeout}s (last: {last_error})"
    )


def stop(container: str) -> None:
    """Stop and remove a container, tolerating one that is already gone."""
    if not container:
        return
    docker("rm", "-f", container, check=False)


def logs(container: str, lines: int = 40) -> str:
    """The container's recent output, stdout and stderr together.

    Most runtimes log to stderr - gunicorn, nginx and the JVM all do - and
    `docker logs` relays the container's stderr to its own. Capturing only
    stdout therefore returns nothing precisely when a container is failing,
    which is the one moment the logs matter.
    """
    result = subprocess.run(
        ["docker", "logs", "--tail", str(lines), container],
        capture_output=True,
        text=True,
        env=clean_git_env(),
    )
    combined = (result.stdout or "") + (result.stderr or "")
    return combined.strip()


def running_for(app: str) -> list[dict]:
    """Containers this app owns, found by label rather than by name."""
    output = docker(
        "ps",
        "--filter", f"label={IMAGE_NAMESPACE}.app={app}",
        "--format", "{{json .}}",
        check=False,
    )
    return [json.loads(line) for line in output.splitlines() if line.strip()]
