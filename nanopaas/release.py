"""Turn a pushed commit into a release directory on disk.

Two decisions worth defending here:

1. We use `git archive`, not `git checkout -f --work-tree=...`.
   A checkout writes an index file. Run inside a hook, it would write into
   the *bare* repo's index and leave it in a confusing state. `git archive`
   streams a tar of the tree and touches no index at all. The release
   directory also ends up with no .git inside it, which is what we want to
   feed to `docker build`.

2. We scrub Git's environment before shelling out.
   During a hook, Git exports GIT_DIR, GIT_OBJECT_DIRECTORY,
   GIT_QUARANTINE_PATH and friends. A child `git` process inherits them and
   can end up reading a different repo than the one we asked for. We pass
   --git-dir explicitly and drop the inherited variables.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import tarfile
from pathlib import Path

from . import log

# Variables Git sets for hooks that would confuse a child git process.
INHERITED_GIT_VARS = (
    "GIT_DIR",
    "GIT_WORK_TREE",
    "GIT_INDEX_FILE",
    "GIT_OBJECT_DIRECTORY",
    "GIT_ALTERNATE_OBJECT_DIRECTORIES",
    "GIT_QUARANTINE_PATH",
    "GIT_PREFIX",
)


class ReleaseError(RuntimeError):
    """Raised when a commit cannot be turned into a release directory."""


def clean_git_env(base: dict | None = None) -> dict:
    env = dict(os.environ if base is None else base)
    for name in INHERITED_GIT_VARS:
        env.pop(name, None)
    return env


def extract(repo: Path, sha: str, dest: Path) -> Path:
    """Extract the tree at `sha` from `repo` into `dest`.

    The directory is replaced if it already exists, so a re-push of the same
    commit is idempotent rather than a half-merged mess.
    """
    repo = Path(repo)
    dest = Path(dest)

    if dest.exists():
        log.step(f"replacing existing release at {dest}")
        shutil.rmtree(dest)
    dest.mkdir(parents=True)

    command = ["git", "--git-dir", str(repo), "archive", "--format=tar", sha]
    process = subprocess.Popen(
        command,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        env=clean_git_env(),
    )

    try:
        # mode "r|" streams: the tar is never held in memory in full, so a
        # large repo will not blow up the hook.
        with tarfile.open(fileobj=process.stdout, mode="r|") as archive:
            _extract_all(archive, dest)
    except tarfile.TarError as exc:
        process.kill()
        shutil.rmtree(dest, ignore_errors=True)
        raise ReleaseError(f"could not unpack {sha[:12]}: {exc}") from exc
    finally:
        if process.stdout:
            process.stdout.close()
        stderr = process.stderr.read().decode(errors="replace") if process.stderr else ""
        process.wait()

    if process.returncode != 0:
        shutil.rmtree(dest, ignore_errors=True)
        detail = stderr.strip() or f"git archive exited {process.returncode}"
        raise ReleaseError(detail)

    return dest


def _extract_all(archive: tarfile.TarFile, dest: Path) -> None:
    """Extract with the `data` filter where the runtime supports it.

    The filter refuses absolute paths, parent-directory escapes, symlinks
    pointing outside the destination, devices and setuid bits. A pushed repo
    is untrusted input, so this matters even when you are the only one
    pushing.
    """
    try:
        archive.extractall(dest, filter="data")
    except TypeError:
        # Python < 3.12 has no filter argument.
        archive.extractall(dest)  # noqa: S202


def count_files(path: Path) -> int:
    return sum(1 for item in Path(path).rglob("*") if item.is_file())
