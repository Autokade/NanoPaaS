"""A deliberately boring payload app, so the platform is what's interesting."""

import os

from flask import Flask, jsonify

app = Flask(__name__)
RELEASE = os.environ.get("NANOPAAS_RELEASE", "unknown")


@app.get("/")
def index():
    return jsonify(message="hello from nanopaas", release=RELEASE)


@app.get("/healthz")
def healthz():
    """nanopaas polls this before sending traffic to a new container."""
    return jsonify(status="ok", release=RELEASE), 200


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.environ.get("PORT", 8000)))
