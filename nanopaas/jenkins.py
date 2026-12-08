"""Hand a commit to Jenkins instead of building it inline.

Why trigger rather than build: a build inside the post-receive hook holds
the developer's `git push` open for its whole duration. Moving the build to
CI returns the terminal immediately and puts the work somewhere with a log,
a history and a retry button.
"""

from __future__ import annotations

import base64
import json
import urllib.error
import urllib.parse
import urllib.request

from . import log
from .appconfig import CISettings

TIMEOUT_SECONDS = 15


class TriggerError(RuntimeError):
    """Jenkins could not be told to build."""


def _request(url: str, settings: CISettings, data: bytes | None = None):
    request = urllib.request.Request(url, data=data, method="POST" if data is not None else "GET")

    # Jenkins accepts HTTP basic auth with user:api-token. Built by hand
    # because urllib's handlers only authenticate after a 401 round trip,
    # and Jenkins answers some endpoints with a redirect instead.
    credentials = f"{settings.user}:{settings.token}".encode()
    request.add_header("Authorization", "Basic " + base64.b64encode(credentials).decode())
    return request


def trigger(settings: CISettings, *, sha: str, app: str) -> str:
    """Start a parameterised build. Returns the queue item URL."""
    if not settings.enabled:
        raise TriggerError("CI is not fully configured for this app")

    # buildWithParameters, not build: the job takes the commit to build as a
    # parameter, so CI builds exactly what was pushed rather than whatever
    # the branch tip happens to be by the time it starts.
    query = urllib.parse.urlencode({"COMMIT_SHA": sha, "APP": app})
    url = f"{settings.url.rstrip('/')}/job/{urllib.parse.quote(settings.job)}/buildWithParameters?{query}"

    try:
        with urllib.request.urlopen(_request(url, settings, data=b""), timeout=TIMEOUT_SECONDS) as response:
            # 201 Created, with the queue item in the Location header.
            queued = response.headers.get("Location", "")
    except urllib.error.HTTPError as exc:
        raise TriggerError(f"Jenkins returned {exc.code} {exc.reason}") from exc
    except urllib.error.URLError as exc:
        raise TriggerError(f"could not reach Jenkins at {settings.url}: {exc.reason}") from exc

    log.info(f"queued {settings.job} for {sha[:12]}")
    if queued:
        log.step(queued)
    return queued


def reachable(settings: CISettings) -> bool:
    """Cheap liveness check, so the hook can fall back rather than fail."""
    if not settings.enabled:
        return False
    url = f"{settings.url.rstrip('/')}/api/json?tree=mode"
    try:
        with urllib.request.urlopen(_request(url, settings), timeout=5) as response:
            json.loads(response.read() or b"{}")
        return True
    except Exception:
        return False
