# CI — Jenkins, configured as code

Everything about this Jenkins lives in this directory. There is no
click-through setup: destroy the container, run `docker compose up -d`, and
you get the same controller back.

## Start it

```bash
cd /mnt/d/Coding/NanoPaaS/ci

# credentials come from an untracked file
cp .env.example .env
nano .env                  # change the password before first boot

# --build forces the custom image (plugins + python + docker cli) to build
# -d runs detached, so the terminal comes back
docker compose up -d --build

# follow the boot; Jenkins takes 30-60s on first run
docker compose logs -f jenkins
```

Wait for `Jenkins is fully up and running`, then open http://localhost:8080
and sign in with the values from `.env`.

You should find a job named **nanopaas-ci** already there. It was created by
`jenkins/jcasc.yaml`, not by anyone clicking New Item.

## Run a build

Click **Build Now**, or just commit to `main` — the job polls the
bind-mounted repo every two minutes.

Stages:

| Stage | What it proves |
|---|---|
| Checkout | the commit under test, printed into the log |
| Environment | dependencies install cleanly from `requirements-dev.txt` |
| Checks (parallel) | the test suite passes, and every module parses |
| Hook smoke test | a real `git push` into a real bare repo fires the hook |

The smoke test is the one worth having. Unit tests stub Docker and build
repos in temp dirs; this stage does an actual push and greps the output for
`release prepared`, so a broken hook stub or a mangled line ending fails CI
rather than surfacing weeks later.

## Why it is wired this way

**The job clones a local path, not GitHub.** The project is bind-mounted at
`/srv/nanopaas` read-only. No credentials, no webhook tunnel, nothing leaves
the machine, and CI can never write to your working copy.

**Plugins are installed at image build time** from `plugins.txt`, so
starting the container does not depend on the Jenkins update centre being
up.

**The admin password comes from `ci/.env`**, which is gitignored. Compose
refuses to start if it is unset rather than defaulting to something blank.

**Jenkins mounts the host Docker socket.** Say this out loud, because an
interviewer will ask: a container holding `/var/run/docker.sock` can start a
privileged container and take over the host. It is the standard
Docker-outside-of-Docker trade-off, taken knowingly here because the
controller is local, single-user, and runs only code from this repo. A
shared controller should use ephemeral agents, or a rootless builder such as
Kaniko or BuildKit.

**Builds run on the controller** (`numExecutors: 2`) for the same reason —
single machine. On a shared Jenkins this must be `0`, with all work pushed
to agents, so that a Jenkinsfile cannot read the controller's credentials
store.

## Housekeeping

```bash
docker compose ps                  # what is running
docker compose logs -f jenkins     # follow the controller log
docker compose restart jenkins     # reload after editing jcasc.yaml
docker compose down                # stop; named volumes survive
docker compose down -v             # stop and DESTROY jenkins_home + registry data
```

Editing `jcasc.yaml` needs a restart — or **Manage Jenkins → Configuration
as Code → Reload existing configuration** in the UI.

## Resources

Jenkins wants about 1–1.5 GB of RAM, the registry a little more on top. On
an 8 GB laptop, run `docker compose down` when you are not using it.

## Troubleshooting

**`docker compose up` errors about `JENKINS_ADMIN_PASSWORD`.** You skipped
`cp .env.example .env`.

**The job exists but every build fails at Checkout.** The bind mount points
at a directory with no commits on `main`. Check `git log --oneline` in the
project root.

**Changes to `jcasc.yaml` do nothing.** It is mounted read-only at
`/var/jenkins_conf/jcasc.yaml`; confirm with
`docker compose exec jenkins cat /var/jenkins_conf/jcasc.yaml`.

**Anything changed in the Jenkins UI disappears after a restart.** Working
as intended. Change `jcasc.yaml` instead.
