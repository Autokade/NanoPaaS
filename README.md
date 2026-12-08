# nanopaas

A small push-to-deploy platform. `git push` builds your app into a container,
scans it, health-checks it, and swaps traffic over with no dropped requests —
with Jenkins doing the CI in front and a `rollback` command behind.

Built to understand what Heroku, Render and Fly actually do, rather than to
replace them. Roughly 900 lines of dependency-free Python, plus a Jenkins
controller and a Caddy proxy that are both defined entirely in this repo.

```
 git push paas main
        │
        ▼
 ┌──────────────────────┐
 │ bare repo + hook     │  git archive <sha> → releases/<app>/<sha>/
 └──────────┬───────────┘
            │ POST /buildWithParameters?COMMIT_SHA=…   (push returns here)
            ▼
 ┌──────────────────────────────────────────────────────────┐
 │ Jenkins  (config, jobs and plugins all from ci/)         │
 │   checkout AT THAT SHA                                    │
 │   docker build --pull  → nanopaas/<app>:<sha12>           │
 │   trivy  HIGH/CRITICAL → fails the build, nothing ships   │
 │   docker tag + push    → localhost:5000/<app>:<sha12>     │
 └──────────┬───────────────────────────────────────────────┘
            ▼
 ┌──────────────────────────────────────────────────────────┐
 │ nanopaas deploy                                           │
 │   start container on a free loopback port                 │
 │   poll /healthz ── fails ──► kill it, print its logs,     │
 │        │                     old version still serving    │
 │      passes                                               │
 │   Caddy admin API: <app>.localhost → new port  (atomic)   │
 │   stop old container, keep it recorded for rollback       │
 └──────────────────────────────────────────────────────────┘
```

## It works

<!-- Replace with your recording. Two deploys and a rollback, ~30 seconds. -->
![A deploy and a rollback with no dropped requests](docs/demo.gif)

Polling the app twice a second across a deploy, then a rollback:

```
{"message":"hello from nanopaas","release":"15618cea6bca"}
{"message":"hello from nanopaas","release":"15618cea6bca"}
{"message":"deployed by jenkins","release":"55ae0b60e0fc"}   ← deploy
{"message":"deployed by jenkins","release":"55ae0b60e0fc"}
{"message":"hello from nanopaas","release":"15618cea6bca"}   ← rollback
```

No error line, no gap, in either direction.

And the failure path, which matters more:

```
-----> starting nanopaas/hello:33c54dcad6a6
       started nanopaas-hello-33c54dcad6a6 on 127.0.0.1:36089
 !!    http://127.0.0.1:36089/healthz never became healthy within 60s (last: HTTP 500)
 !!    new version failed its health check; nothing changed
```

A version that cannot boot causes a failed deploy, not an outage.

## Try it

Requires Linux or WSL2, Docker, and Python 3.9+.

```bash
git clone https://github.com/Autokade/NanoPaaS && cd NanoPaaS

# the proxy
cd runtime && docker compose up -d && cd ..

# create an app: makes a bare repo and installs the post-receive hook
python3 -m nanopaas init hello

# an app to deploy — anything with a Dockerfile and a /healthz
cp -r examples/hello-app ~/hello-app && cd ~/hello-app
git init && git add -A && git commit -m "first version"
git remote add paas ~/.nanopaas/repos/hello.git
git push paas main

cd - && python3 -m nanopaas deploy hello
curl -H "Host: hello.localhost" http://localhost/
```

Commands:

```bash
python3 -m nanopaas init <app> [--branch main] [--ci-url ... --ci-job ...]
python3 -m nanopaas build <app> [--sha abc123]    # rebuild without a new commit
python3 -m nanopaas deploy <app> [--sha abc123]
python3 -m nanopaas rollback <app>
python3 -m nanopaas status <app>
python3 -m nanopaas releases <app>
```

CI is optional and lives in `ci/` — see [ci/README.md](ci/README.md). Without
it, the hook builds in-process; with it, the hook hands the commit to Jenkins
and returns immediately.

Full setup, including WSL specifics: [docs/SETUP.md](docs/SETUP.md).

## Tests

```bash
python3 -m venv .venv && source .venv/bin/activate
python -m pip install -r requirements-dev.txt
python -m pytest tests/ -q        # 27 tests
```

No Docker daemon required. Git operations run against throwaway repos in
temp directories, and the Docker paths are exercised against a stub `docker`
binary placed on `PATH`, so the exact command line — flags, labels and all —
is asserted rather than assumed.

## Decisions worth defending

**`git archive`, not `git checkout -f --work-tree=`.** Every tutorial uses the
checkout. A checkout writes an index, and inside a hook that index lands in
the *bare* repo. `git archive` streams a tar, touches no index, and yields a
release directory with no `.git` in it — which is what `docker build` wants.

**Git's hook environment is scrubbed before shelling out.** Hooks inherit
`GIT_DIR`, `GIT_OBJECT_DIRECTORY`, `GIT_QUARANTINE_PATH`. A child `git`
process reads them and can silently operate on a different repository.

**`post-receive`, not `pre-receive`.** By the time post-receive runs the refs
are already updated, so a non-zero exit reports failure without undoing the
push. That is wanted: a failed build should leave the commit in place to be
retried with `nanopaas build`.

**Images are tagged by commit, never `latest`.** Every deploy stays
addressable, so rollback means "run the previous tag" rather than a rebuild
that might not reproduce.

**Scan, then re-tag — never rebuild before publishing.** The bytes Trivy
inspected are the bytes that reach the registry.

**`--pull` on every build.** Scanning a cached base image grades a snapshot
that may be months old, and reports it as clean.

**Traffic moves only after `/healthz` answers 200.** The new container starts
on its own port while the old one keeps serving.

**The proxy config is rebuilt whole, not patched.** nanopaas renders Caddy's
entire route set from its own state and POSTs it. Rebuilding is idempotent;
patching drifts.

**Exactly one generation of rollback history.** Rolling back twice returns you
to where you started, rather than walking back through images that may no
longer exist.

**Rollback is health-checked too.** The previous release is not assumed good
because it once was.

**Jenkins mounts the host Docker socket.** A container holding
`/var/run/docker.sock` can start a privileged container and take over the
host. This is the standard Docker-outside-of-Docker trade-off, taken
knowingly for a local single-user controller. A shared controller should use
ephemeral agents or a rootless builder such as Kaniko or BuildKit.

## Limitations

Real ones, not modesty:

- **No garbage collection.** Release directories and images accumulate until
  the disk fills. Should keep the last N and prune by age.
- **No concurrency guard.** Two pushes at once race on the same release
  directory and on the proxy config. A per-app lock file would fix it.
- **No handshake between CI and deploy.** Jenkins publishes; deploying is a
  separate manual command. Automating it means mounting nanopaas' state into
  Jenkins read-write, which weakens the read-only guarantee the CI setup
  currently has. Unresolved on purpose.
- **Single host.** No scheduling, no multiple replicas, no node failure. That
  is where Kubernetes legitimately starts.
- **Nothing enforces `.trivyignore` expiry dates.** The entries carry review
  dates; no job checks them. A weekly rebuild that fails on an expired
  exception would close this.
- **`network_mode: host` for Caddy** works on Linux and WSL2. Docker Desktop
  for Mac behaves differently and would need bridge networking plus
  `host.docker.internal`.
- **Secrets are plain files.** The Jenkins API token lives in
  `~/.nanopaas/apps/<app>.json` at mode 0600. Adequate for one laptop, not
  for anything shared.

## Repository layout

```
nanopaas/          the platform: hook, release, build, deploy, proxy, state
tests/             27 tests; no Docker needed
examples/hello-app a payload app with a Dockerfile, /healthz and a Jenkinsfile
ci/                Jenkins and a local registry, defined as code
runtime/           the Caddy proxy
docs/SETUP.md      first-run setup, including WSL specifics
```

Application pipelines live in the application's own repo, not here. The
platform's contract is a `Dockerfile` and a `/healthz` endpoint; how an app
is built and tested is the app's business.
