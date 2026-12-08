"""Moving traffic between containers, via Caddy's admin API.

Why Caddy: its admin API applies a new configuration atomically over HTTP,
with no reload, no dropped connections and no config file to template. The
swap at the heart of a zero-downtime deploy becomes one POST.

The whole configuration is rebuilt from nanopaas' state and loaded in one
go, rather than patching individual routes. Rebuilding is idempotent - the
proxy ends up matching what nanopaas believes is running, whatever state it
was in before. Patching would slowly drift.
"""

from __future__ import annotations

import json
import urllib.error
import urllib.request

from . import log

ADMIN_URL = "http://127.0.0.1:2019"
LISTEN = ":80"
TIMEOUT = 10


class ProxyError(RuntimeError):
    """Caddy could not be reached or refused the configuration."""


def build_config(routes: dict[str, int]) -> dict:
    """Turn {app: port} into a Caddy JSON config.

    Each app is served at <app>.localhost, which resolves to 127.0.0.1 on
    most systems without touching /etc/hosts.
    """
    return {
        "apps": {
            "http": {
                "servers": {
                    "nanopaas": {
                        "listen": [LISTEN],
                        "routes": [
                            {
                                "match": [{"host": [f"{app}.localhost"]}],
                                "handle": [
                                    {
                                        "handler": "reverse_proxy",
                                        "upstreams": [
                                            {"dial": f"127.0.0.1:{port}"}
                                        ],
                                    }
                                ],
                            }
                            for app, port in sorted(routes.items())
                        ],
                    }
                }
            }
        }
    }


def load(config: dict) -> None:
    """POST a complete configuration. Caddy applies it atomically."""
    request = urllib.request.Request(
        f"{ADMIN_URL}/load",
        data=json.dumps(config).encode(),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=TIMEOUT) as response:
            response.read()
    except urllib.error.HTTPError as exc:
        body = exc.read().decode(errors="replace").strip()
        raise ProxyError(f"Caddy rejected the config: {body or exc.reason}") from exc
    except urllib.error.URLError as exc:
        raise ProxyError(
            f"could not reach Caddy at {ADMIN_URL}: {exc.reason}. "
            "Start it with: cd runtime && docker compose up -d"
        ) from exc


def current_routes() -> dict[str, int]:
    """Read back what Caddy is currently serving, as {app: port}."""
    try:
        with urllib.request.urlopen(f"{ADMIN_URL}/config/", timeout=TIMEOUT) as response:
            config = json.loads(response.read() or b"{}")
    except Exception:
        return {}

    routes: dict[str, int] = {}
    servers = (
        (config or {}).get("apps", {}).get("http", {}).get("servers", {})
    )
    for server in servers.values():
        for route in server.get("routes", []):
            hosts = route.get("match", [{}])[0].get("host", [])
            handlers = route.get("handle", [])
            if not hosts or not handlers:
                continue
            upstreams = handlers[0].get("upstreams", [])
            if not upstreams:
                continue
            app = hosts[0].removesuffix(".localhost")
            dial = upstreams[0].get("dial", "")
            if ":" in dial:
                routes[app] = int(dial.rsplit(":", 1)[1])
    return routes


def point(app: str, port: int) -> None:
    """Send this app's traffic to `port`, leaving other apps untouched."""
    routes = current_routes()
    routes[app] = port
    load(build_config(routes))
    log.step(f"{app}.localhost -> 127.0.0.1:{port}")
