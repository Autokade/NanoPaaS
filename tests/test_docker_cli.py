"""Tests for the build stage.

No Docker daemon is involved. A fake `docker` executable is placed on PATH
that records the arguments it was called with, so we can assert on the exact
command nanopaas constructs — including the labels, which are what step 4
will rely on to find running containers.
"""

from __future__ import annotations

import os
import stat
from pathlib import Path

import pytest

from nanopaas.docker_cli import (
    BuildError,
    DockerError,
    build,
    image_tag,
    require_docker,
)

FAKE_DOCKER = """#!/bin/sh
# Record every invocation, one argument per line, then behave as told.
{{
  for arg in "$@"; do echo "$arg"; done
  echo "--END--"
}} >> "$ARGS_LOG"

if [ "$1" = "version" ]; then exit {version_exit}; fi
if [ "$1" = "build" ]; then
  echo "Step 1/5 : FROM python:3.12-slim"
  echo "Successfully tagged whatever"
  exit {build_exit}
fi
exit 0
"""


@pytest.fixture
def fake_docker(tmp_path, monkeypatch):
    """Install a stub `docker` on PATH. Returns a function to read its log."""

    def install(*, build_exit: int = 0, version_exit: int = 0):
        bin_dir = tmp_path / "bin"
        bin_dir.mkdir(exist_ok=True)
        script = bin_dir / "docker"
        script.write_text(
            FAKE_DOCKER.format(build_exit=build_exit, version_exit=version_exit)
        )
        script.chmod(script.stat().st_mode | stat.S_IEXEC)

        args_log = tmp_path / "args.log"
        monkeypatch.setenv("ARGS_LOG", str(args_log))
        monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}{os.environ['PATH']}")

        def calls() -> list[list[str]]:
            if not args_log.exists():
                return []
            blocks = args_log.read_text().split("--END--\n")
            return [block.split("\n")[:-1] for block in blocks if block.strip()]

        return calls

    return install


@pytest.fixture
def context(tmp_path) -> Path:
    """A minimal release directory with a Dockerfile."""
    directory = tmp_path / "release"
    directory.mkdir()
    (directory / "Dockerfile").write_text("FROM scratch\n")
    (directory / "app.py").write_text("print('hi')\n")
    return directory


def test_image_tag_uses_twelve_characters_of_the_sha():
    assert image_tag("hello", "b9631da400e0d9183482b15be254") == (
        "nanopaas/hello:b9631da400e0"
    )


def test_build_tags_the_image_with_the_commit(fake_docker, context):
    calls = fake_docker()

    tag = build(context, app="hello", sha="b9631da400e0d918")

    assert tag == "nanopaas/hello:b9631da400e0"
    build_call = [call for call in calls() if call[0] == "build"][0]
    assert "--tag" in build_call
    assert build_call[build_call.index("--tag") + 1] == "nanopaas/hello:b9631da400e0"


def test_build_labels_the_image_for_later_lookup(fake_docker, context):
    """Step 4 finds running containers by these labels, so they must be exact."""
    calls = fake_docker()

    build(context, app="hello", sha="abc123def456")

    build_call = [call for call in calls() if call[0] == "build"][0]
    labels = [
        build_call[index + 1]
        for index, arg in enumerate(build_call)
        if arg == "--label"
    ]
    assert "nanopaas.app=hello" in labels
    assert "nanopaas.sha=abc123def456" in labels
    assert "org.opencontainers.image.revision=abc123def456" in labels


def test_build_fails_loudly_when_docker_build_fails(fake_docker, context):
    fake_docker(build_exit=1)

    with pytest.raises(BuildError, match="exited 1"):
        build(context, app="hello", sha="abc123def456")


def test_build_refuses_a_release_with_no_dockerfile(fake_docker, tmp_path):
    fake_docker()
    bare = tmp_path / "no-dockerfile"
    bare.mkdir()
    (bare / "app.py").write_text("print('hi')\n")

    with pytest.raises(BuildError, match="no Dockerfile"):
        build(bare, app="hello", sha="abc123def456")


def test_build_checks_for_the_dockerfile_before_touching_docker(fake_docker, tmp_path):
    """A missing Dockerfile is the user's mistake; don't blame the daemon."""
    calls = fake_docker()
    bare = tmp_path / "no-dockerfile"
    bare.mkdir()

    with pytest.raises(BuildError):
        build(bare, app="hello", sha="abc123def456")

    assert calls() == [], "docker should not have been invoked at all"


def test_require_docker_reports_an_unreachable_daemon(fake_docker):
    fake_docker(version_exit=1)

    with pytest.raises(DockerError, match="daemon is unreachable"):
        require_docker()


def test_require_docker_explains_how_to_fix_a_missing_binary(monkeypatch, tmp_path):
    empty = tmp_path / "empty-bin"
    empty.mkdir()
    monkeypatch.setenv("PATH", str(empty))

    with pytest.raises(DockerError, match="WSL Integration"):
        require_docker()
