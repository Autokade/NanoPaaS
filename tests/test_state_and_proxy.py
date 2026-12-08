"""Tests for deployment state and proxy config generation.

Neither needs Docker nor a running Caddy: state is pure file I/O, and the
proxy config is a pure function from {app: port} to JSON.
"""

from __future__ import annotations

from nanopaas.config import Paths
from nanopaas.proxy import build_config
from nanopaas.state import AppState, Release, load, promote, save, swap


def release(sha: str, port: int) -> Release:
    return Release(
        sha=sha,
        tag=f"nanopaas/hello:{sha[:12]}",
        container=f"container-{sha[:6]}",
        port=port,
        deployed_at="2026-12-08T00:00:00Z",
    )


def test_unknown_app_has_empty_state(tmp_path):
    state = load(Paths(tmp_path).ensure(), "hello")

    assert state.app == "hello"
    assert not state.current.exists
    assert not state.previous.exists


def test_state_round_trips_through_disk(tmp_path):
    paths = Paths(tmp_path).ensure()
    original = AppState(app="hello", current=release("a" * 40, 30001))

    save(paths, original)

    assert load(paths, "hello").current.sha == "a" * 40
    assert load(paths, "hello").current.port == 30001


def test_promote_keeps_the_displaced_release_for_rollback():
    state = AppState(app="hello", current=release("a" * 40, 30001))

    promoted = promote(state, release("b" * 40, 30002))

    assert promoted.current.sha == "b" * 40
    assert promoted.previous.sha == "a" * 40


def test_promote_keeps_only_one_generation():
    """Two deploys must not leave a three-deep undo stack."""
    state = AppState(app="hello")
    state = promote(state, release("a" * 40, 1))
    state = promote(state, release("b" * 40, 2))
    state = promote(state, release("c" * 40, 3))

    assert state.current.sha == "c" * 40
    assert state.previous.sha == "b" * 40


def test_swap_exchanges_current_and_previous():
    state = AppState(
        app="hello",
        current=release("b" * 40, 30002),
        previous=release("a" * 40, 30001),
    )

    rolled = swap(state)

    assert rolled.current.sha == "a" * 40
    assert rolled.previous.sha == "b" * 40


def test_rollback_twice_returns_to_where_you_started():
    state = AppState(
        app="hello",
        current=release("b" * 40, 2),
        previous=release("a" * 40, 1),
    )

    assert swap(swap(state)).current.sha == "b" * 40


def test_proxy_config_routes_a_host_to_a_local_port():
    config = build_config({"hello": 30001})

    server = config["apps"]["http"]["servers"]["nanopaas"]
    route = server["routes"][0]

    assert server["listen"] == [":80"]
    assert route["match"][0]["host"] == ["hello.localhost"]
    assert route["handle"][0]["upstreams"][0]["dial"] == "127.0.0.1:30001"


def test_proxy_config_keeps_every_app():
    """Deploying one app must not unroute the others."""
    config = build_config({"hello": 30001, "other": 30002})

    routes = config["apps"]["http"]["servers"]["nanopaas"]["routes"]
    hosts = [route["match"][0]["host"][0] for route in routes]

    assert hosts == ["hello.localhost", "other.localhost"]


def test_proxy_config_is_empty_when_nothing_is_deployed():
    config = build_config({})

    assert config["apps"]["http"]["servers"]["nanopaas"]["routes"] == []
