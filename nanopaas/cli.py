"""Command line interface: `python -m nanopaas <command>`."""

from __future__ import annotations

import argparse
import os
import subprocess
import sys
from pathlib import Path

from . import __version__, log
from .config import Paths
from .deploy import DeployError, build_release

# The hook is a tiny shell stub. All the logic stays in Python, where it can
# be tested; the stub only pins down which interpreter and which package to
# run, and which app this repo belongs to.
HOOK_TEMPLATE = """#!/bin/sh
# Installed by nanopaas {version}. Do not edit; run `nanopaas init` to refresh.
set -e
NANOPAAS_APP='{app}' \\
NANOPAAS_ROOT='{root}' \\
NANOPAAS_BRANCH='{branch}' \\
PYTHONPATH='{pythonpath}' \\
exec '{python}' -m nanopaas.hook
"""

PROJECT_ROOT = Path(__file__).resolve().parent.parent


def cmd_init(args: argparse.Namespace) -> int:
    paths = Paths(args.root).ensure()
    repo = paths.repo(args.app)

    if repo.exists() and not args.force:
        log.error(f"{repo} already exists (pass --force to reinstall the hook)")
        return 1

    if not repo.exists():
        subprocess.run(
            ["git", "init", "--bare", "--quiet", str(repo)],
            check=True,
        )
        log.info(f"created bare repo {repo}")

    hook = repo / "hooks" / "post-receive"
    hook.write_text(
        HOOK_TEMPLATE.format(
            version=__version__,
            app=args.app,
            root=paths.root,
            branch=args.branch,
            pythonpath=PROJECT_ROOT,
            python=sys.executable,
        )
    )
    hook.chmod(0o755)
    log.info(f"installed {hook.relative_to(repo)}")

    log.info("add this as a remote in your app repo:")
    log.step(f"git remote add paas {repo}")
    log.step(f"git push paas {args.branch}")
    return 0


def cmd_releases(args: argparse.Namespace) -> int:
    paths = Paths(args.root)
    app_releases = paths.releases / args.app
    if not app_releases.exists():
        log.error(f"no releases for {args.app}")
        return 1
    entries = sorted(app_releases.iterdir(), key=lambda p: p.stat().st_mtime)
    for entry in entries:
        print(entry.name[:12], entry)
    return 0


def resolve_release(paths: Paths, app: str, sha: str | None) -> tuple[str, Path]:
    """Find a release directory from a full sha, a prefix, or the newest one."""
    app_releases = paths.releases / app
    if not app_releases.is_dir():
        raise DeployError(f"no releases for {app} - push to it first")

    candidates = sorted(
        (entry for entry in app_releases.iterdir() if entry.is_dir()),
        key=lambda entry: entry.stat().st_mtime,
    )
    if not candidates:
        raise DeployError(f"no releases for {app} - push to it first")

    if sha is None:
        newest = candidates[-1]
        return newest.name, newest

    matches = [entry for entry in candidates if entry.name.startswith(sha)]
    if not matches:
        raise DeployError(f"no release for {app} matching {sha}")
    if len(matches) > 1:
        names = ", ".join(entry.name[:12] for entry in matches)
        raise DeployError(f"{sha} is ambiguous: {names}")
    return matches[0].name, matches[0]


def cmd_build(args: argparse.Namespace) -> int:
    """Rebuild an image from a release already on disk.

    Useful when a build failed for a reason outside the code - a flaky
    network, Docker not running - so you can retry without a fresh commit.
    This is also the command Jenkins will call in step 3.
    """
    paths = Paths(args.root)
    try:
        sha, context = resolve_release(paths, args.app, args.sha)
        build_release(args.app, sha, context)
    except DeployError as exc:
        log.error(str(exc))
        return 1
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="nanopaas",
        description="A tiny git-push-to-deploy platform.",
    )
    parser.add_argument("--version", action="version", version=__version__)
    parser.add_argument(
        "--root",
        default=os.environ.get("NANOPAAS_ROOT"),
        help="state directory (default ~/.nanopaas)",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    init = sub.add_parser("init", help="create an app's bare repo and hook")
    init.add_argument("app")
    init.add_argument("--branch", default="main")
    init.add_argument("--force", action="store_true")
    init.set_defaults(func=cmd_init)

    build = sub.add_parser("build", help="build an image from a release on disk")
    build.add_argument("app")
    build.add_argument(
        "--sha",
        help="full or partial commit sha (default: the newest release)",
    )
    build.set_defaults(func=cmd_build)

    releases = sub.add_parser("releases", help="list extracted releases")
    releases.add_argument("app")
    releases.set_defaults(func=cmd_releases)

    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    return args.func(args)
