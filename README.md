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
| 2 | Build the release into a Docker image tagged with the commit SHA | **done** |
| 3 | Jenkins: lint, test, scan, push to a local registry, trigger the deploy | **done** |
| 4 | Health-check the new container, swap via Caddy's admin API, `rollback` | **done** |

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
              |
              +-- no Dockerfile?  stop, report, keep the release
              |
              v
      docker build --tag nanopaas/<app>:<sha12>
                   --label nanopaas.app=<app>
                   --label org.opencontainers.image.revision=<sha>
              |
         build log streams back over the same remote: channel
              |
              v
      image nanopaas/<app>:<sha12>
              |
              v
   start container on a free loopback port
              |
      poll /healthz  ------ fails ------> kill it, print its logs,
              |                            old version still serving
            passes
              |
   Caddy admin API: <app>.localhost -> new port   (atomic, no reload)
              |
   stop the old container, keep it recorded for `nanopaas rollback`
```

## Deploying

```bash
# start the proxy once
cd runtime && docker compose up -d && cd ..

# after a push has produced a release
python3 -m nanopaas deploy hello        # newest release
python3 -m nanopaas status hello        # what is live, what rollback targets
python3 -m nanopaas rollback hello      # previous release, health-checked too

curl -H "Host: hello.localhost" http://localhost/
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
python3 -m nanopaas releases hello       # list extracted releases
python3 -m nanopaas build hello          # rebuild the newest release
python3 -m nanopaas build hello --sha b9631da  # rebuild a specific one
python3 -m nanopaas init hello --force   # reinstall the hook after an upgrade
```

Inspect what was built:

```bash
docker images nanopaas/hello
docker inspect nanopaas/hello:<sha12> --format '{{json .Config.Labels}}'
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

**Images are tagged by commit, never `latest`.** Every deploy stays
addressable, so a rollback is "run the previous tag" rather than a rebuild
from source that might not reproduce.

**Images carry labels, not just tags.** `nanopaas.app` and
`org.opencontainers.image.revision` let step 4 find a running container by
app, and let anyone with `docker inspect` see which commit an image came
from without consulting nanopaas at all.

**The build timeout is enforced by the waiting thread, not the reading
loop.** A build that hangs silently emits no output, so a deadline checked
between output lines would never fire.

**Shelling out to the `docker` CLI, not `docker-py`.** The commands in the
source are the ones you would type, so a failing build can be copied out of
the log and reproduced by hand.

**Traffic moves only after /healthz answers.** The new container starts on
its own port while the old one keeps serving. A version that cannot boot
causes a failed deploy, not an outage.

**The proxy config is rebuilt whole, not patched.** nanopaas renders Caddy's
entire route set from its own state and POSTs it. Rebuilding is idempotent;
patching drifts.

**Exactly one generation of history is kept.** Rolling back twice returns you
to where you started rather than walking further back through images that
may no longer exist.

**Rollback health-checks too.** The previous release is not assumed good just
because it once was - its image may depend on something that has since
changed.

**Releases are keyed by full commit SHA.** Re-pushing the same commit replaces
that directory rather than merging into it, so a retry after a failure starts
clean.

## Known limitations

- Releases and images are never garbage-collected; step 4 will keep the last N.
- The build runs inside the hook, so a slow build holds the push open until
  it finishes. Step 3 moves the build to Jenkins, which fixes this.
- One branch per app, set at `init` time.
- No concurrency guard yet: two pushes at once would race on the same release
  directory.
