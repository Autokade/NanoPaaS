"""Tests for release extraction and ref parsing.

These run without Docker and without a daemon: they build a throwaway git
repo in a temp directory, so the whole step-1 path is covered.
"""

from __future__ import annotations

import io
import subprocess
from pathlib import Path

import pytest

from nanopaas.config import Paths
from nanopaas.hook import DELETED, parse_refs
from nanopaas.release import ReleaseError, clean_git_env, extract


def git(*args: str, cwd: Path) -> str:
    result = subprocess.run(
        ["git", *args], cwd=cwd, capture_output=True, text=True, check=True
    )
    return result.stdout.strip()


@pytest.fixture
def repo_with_commit(tmp_path: Path) -> tuple[Path, str]:
    """A bare repo holding one commit, plus that commit's sha."""
    work = tmp_path / "work"
    work.mkdir()
    (work / "app.py").write_text("print('hi')\n")
    (work / "nested").mkdir()
    (work / "nested" / "data.txt").write_text("payload\n")

    git("init", "-q", "--initial-branch", "main", cwd=work)
    git("config", "user.email", "t@example.com", cwd=work)
    git("config", "user.name", "Test", cwd=work)
    git("add", "-A", cwd=work)
    git("commit", "-qm", "initial", cwd=work)
    sha = git("rev-parse", "HEAD", cwd=work)

    bare = tmp_path / "bare.git"
    git("clone", "-q", "--bare", str(work), str(bare), cwd=tmp_path)
    return bare, sha


def test_extract_writes_the_tree(repo_with_commit, tmp_path):
    bare, sha = repo_with_commit
    dest = tmp_path / "release"

    extract(bare, sha, dest)

    assert (dest / "app.py").read_text() == "print('hi')\n"
    assert (dest / "nested" / "data.txt").read_text() == "payload\n"


def test_extract_leaves_no_git_metadata(repo_with_commit, tmp_path):
    """The release feeds `docker build`, so it must not carry a .git dir."""
    bare, sha = repo_with_commit
    dest = tmp_path / "release"

    extract(bare, sha, dest)

    assert not (dest / ".git").exists()


def test_extract_does_not_create_an_index_in_the_bare_repo(repo_with_commit, tmp_path):
    """This is why we use `git archive` rather than `checkout -f`."""
    bare, sha = repo_with_commit

    extract(bare, sha, tmp_path / "release")

    assert not (bare / "index").exists()


def test_extract_replaces_an_existing_release(repo_with_commit, tmp_path):
    bare, sha = repo_with_commit
    dest = tmp_path / "release"
    dest.mkdir()
    (dest / "stale.txt").write_text("left over from a previous attempt\n")

    extract(bare, sha, dest)

    assert not (dest / "stale.txt").exists()
    assert (dest / "app.py").exists()


def test_extract_rejects_an_unknown_sha(repo_with_commit, tmp_path):
    bare, _ = repo_with_commit
    dest = tmp_path / "release"

    with pytest.raises(ReleaseError):
        extract(bare, "0" * 40, dest)

    assert not dest.exists(), "a failed release must not leave a directory behind"


def test_clean_git_env_drops_inherited_vars():
    polluted = {"GIT_DIR": ".", "GIT_QUARANTINE_PATH": "/tmp/q", "PATH": "/usr/bin"}

    cleaned = clean_git_env(polluted)

    assert "GIT_DIR" not in cleaned
    assert "GIT_QUARANTINE_PATH" not in cleaned
    assert cleaned["PATH"] == "/usr/bin"


def test_parse_refs_reads_push_lines():
    stream = io.StringIO(
        "aaa111 bbb222 refs/heads/main\n" "ccc333 ddd444 refs/heads/dev\n"
    )

    assert parse_refs(stream) == [
        ("aaa111", "bbb222", "refs/heads/main"),
        ("ccc333", "ddd444", "refs/heads/dev"),
    ]


def test_parse_refs_skips_malformed_lines():
    stream = io.StringIO("\naaa bbb refs/heads/main\ngarbage\n")

    assert parse_refs(stream) == [("aaa", "bbb", "refs/heads/main")]


def test_deleted_branch_sentinel_is_forty_zeros():
    assert DELETED == "0" * 40


def test_paths_derive_from_one_root(tmp_path):
    paths = Paths(tmp_path).ensure()

    assert paths.repo("hello") == tmp_path / "repos" / "hello.git"
    assert paths.release("hello", "abc") == tmp_path / "releases" / "hello" / "abc"
    assert paths.app_state("hello") == tmp_path / "state" / "hello.json"
    assert paths.releases.is_dir()
