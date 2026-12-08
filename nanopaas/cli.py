"""Command line interface: `python -m nanopaas <command>`."""

from __future__ import annotations

import argparse
import os
import subprocess
import sys
from pathlib import Path

from . import __version__, log
from .appconfig import AppConfig, CISettings
from .appconfig import load as load_config
from .appconfig import save as save_config
from .config import Paths
from .deploy import DeployError, build_release, go_live, release_image
from .deploy import rollback as do_rollback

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

    # CI settings are stored separately from the hook, 0600, because the
    # hook has to be world-executable and this holds an API token.
    existing = load_config(paths, args.app).ci
    settings = CISettings(
        url=args.ci_url if args.ci_url is not None else existing.url,
        job=args.ci_job if args.ci_job is not None else existing.job,
        user=args.ci_user if args.ci_user is not None else existing.user,
        token=args.ci_token if args.ci_token is not None else existing.token,
    )
    config_file = save_config(paths, AppConfig(app=args.app, ci=settings))

    if settings.enabled:
        log.info(f"CI trigger enabled: {settings.job} at {settings.url}")
    else:
        log.step(f"no CI trigger; builds run in the hook (edit {config_file})")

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


def cmd_deploy(args: argparse.Namespace) -> int:
    """Run a release and move traffic to it."""
    paths = Paths(args.root)
    try:
        sha, _context = resolve_release(paths, args.app, args.sha)
        go_live(paths, args.app, sha, release_image(args.app, sha))
    except DeployError as exc:
        log.error(str(exc))
        return 1
    return 0


def cmd_rollback(args: argparse.Namespace) -> int:
    """Put the previous release back."""
    paths = Paths(args.root)
    try:
        do_rollback(paths, args.app)
    except DeployError as exc:
        log.error(str(exc))
        return 1
    return 0


def cmd_status(args: argparse.Namespace) -> int:
    """What is live, what it would roll back to, and what is actually up."""
    from . import runtime
    from . import state as state_mod

    paths = Paths(args.root)
    state = state_mod.load(paths, args.app)

    if not state.current.exists:
        log.error(f"{args.app} has never been deployed")
        return 1

    print(f"app        {args.app}")
    print(f"live       {state.current.sha[:12]}  {state.current.tag}")
    print(f"           port {state.current.port}, since {state.current.deployed_at}")
    if state.previous.exists:
        print(f"rollback   {state.previous.sha[:12]}  {state.previous.tag}")
    else:
        print("rollback   (none recorded)")

    # Compare what nanopaas believes against what Docker reports. They drift
    # if someone stops a container by hand, and silent drift is how a
    # rollback fails at the worst moment.
    actual = runtime.running_for(args.app)
    names = ", ".join(entry.get("Names", "?") for entry in actual) or "nothing"
    print(f"containers {names}")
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
    init.add_argument("--ci-url", help="Jenkins base URL, e.g. http://localhost:8080")
    init.add_argument("--ci-job", help="Jenkins job to trigger, e.g. hello-app-cd")
    init.add_argument("--ci-user", help="Jenkins user the API token belongs to")
    init.add_argument("--ci-token", help="Jenkins API token (not the password)")
    init.set_defaults(func=cmd_init)

    build = sub.add_parser("build", help="build an image from a release on disk")
    build.add_argument("app")
    build.add_argument(
        "--sha",
        help="full or partial commit sha (default: the newest release)",
    )
    build.set_defaults(func=cmd_build)

    deploy = sub.add_parser("deploy", help="run a release and send traffic to it")
    deploy.add_argument("app")
    deploy.add_argument("--sha", help="full or partial sha (default: newest release)")
    deploy.set_defaults(func=cmd_deploy)

    rollback = sub.add_parser("rollback", help="return to the previous release")
    rollback.add_argument("app")
    rollback.set_defaults(func=cmd_rollback)

    status = sub.add_parser("status", help="what is live right now")
    status.add_argument("app")
    status.set_defaults(func=cmd_status)

    releases = sub.add_parser("releases", help="list extracted releases")
    releases.add_argument("app")
    releases.set_defaults(func=cmd_releases)

    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    return args.func(args)
