"""Logging that reaches the person who ran `git push`.

Git relays a hook's *stderr* back over the wire, prefixing each line with
"remote:". Anything written to stdout is buffered differently and can arrive
out of order, so every message here goes to stderr and is flushed at once.
"""

import sys


def info(message: str) -> None:
    """A headline step. Mirrors Heroku's build output style."""
    print(f"-----> {message}", file=sys.stderr, flush=True)


def step(message: str) -> None:
    """A detail line underneath a headline."""
    print(f"       {message}", file=sys.stderr, flush=True)


def error(message: str) -> None:
    print(f" !!    {message}", file=sys.stderr, flush=True)
