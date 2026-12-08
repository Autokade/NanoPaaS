# nanopaas

A small push-to-deploy platform: `git push paas main` builds your app into a
container, health-checks it, and swaps traffic over with no dropped requests.
Jenkins runs the CI stages in front of it.

Built to understand what Heroku, Render and Fly actually do, rather than to
replace them.

## Status

| Step | What it does | State |
|------|--------------|-------|
| 1 | Bare repo + `post-receive` hook, extract the pushed commit to a release dir | **done** |
| 2 | Build the release into a Docker image tagged with the commit SHA | next |
| 3 | Jenkins: lint, test, scan, push to a local registry, trigger the deploy | planned |
| 4 | Health-check the new container, swap via Caddy's admin API, `rollback` | planned |

## How it works so far

```
git push paas main
      |
      v
 bare repo (~/.nanopaas/repos/<app>.git)
      |
      +-- post-receive hook: <old> <new> <ref> on stdin
              |
              +-- not refs/heads/main?  ignore
              +-- branch deleted?       ignore
              |
              v
      git archive <sha> | tar -x
              |
              v
   ~/.nanopaas/releases/<app>/<sha>/
```

Everything lives under one root so it can be inspected or deleted in one place:

```
~/.nanopaas/
├── repos/<app>.git          the bare repo you push to
├── releases/<app>/<sha>/    extracted source for one commit
└── state/<app>.json         which release is live (step 4)
```

## Try it

Requires Python 3.9+ and git. Linux or WSL2.

```bash
git clone https://github.com/Autokade/nanopaas && cd nanopaas

# create an app: makes the bare repo and installs the hook
python3 -m nanopaas init hello

# in the app you want to deploy
cd examples/hello-app
git init && git add -A && git commit -m "first version"
git remote add paas ~/.nanopaas/repos/hello.git
git push paas main
```

You should see the hook's output come back over the wire:

```
remote: -----> hello: received b9631da400e0
remote: -----> release prepared (3 files)
remote:        /home/you/.nanopaas/releases/hello/b9631da4...
```

Other commands:

```bash
python3 -m nanopaas releases hello    # list extracted releases
python3 -m nanopaas init hello --force  # reinstall the hook after an upgrade
```

## Tests

```bash
python3 -m pytest tests/ -q
```

No Docker or daemon needed — the tests build throwaway git repos in a temp
directory.

## Design notes

**`git archive`, not `git checkout -f --work-tree=`.** A checkout writes an
index file, and inside a hook that index lands in the bare repo. `git archive`
streams a tar of the tree, touches no index, and produces a release directory
with no `.git` inside it — which is what `docker build` wants.

**Git's hook environment is scrubbed before shelling out.** During a hook Git
exports `GIT_DIR`, `GIT_OBJECT_DIRECTORY`, `GIT_QUARANTINE_PATH` and others. A
child `git` process inherits them and can read a different repo than the one
you asked for. `--git-dir` is passed explicitly and the inherited variables are
dropped.

**The tar is extracted with the `data` filter.** It refuses absolute paths,
`../` escapes, symlinks pointing outside the destination, devices and setuid
bits. A pushed repo is untrusted input.

**`post-receive`, not `pre-receive`.** By the time post-receive runs the refs
are already updated, so a non-zero exit reports the failure but does not undo
the push. That is the behaviour we want: a failed deploy should leave the commit
in the repo so it can be retried. Rejecting a push outright would need
pre-receive.

**Releases are keyed by full commit SHA.** Re-pushing the same commit replaces
that directory rather than merging into it, so a retry after a failure starts
clean.

## Known limitations

- Releases are never garbage-collected; step 4 will keep the last N.
- One branch per app, set at `init` time.
- No concurrency guard yet: two pushes at once would race on the same release
  directory.
