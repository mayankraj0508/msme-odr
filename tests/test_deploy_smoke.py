"""Smoke checks for the deployment shell: root, health, CORS, and the demo UI."""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from fastapi.testclient import TestClient

from app.main import app

client = TestClient(app)


def test_root_health_cors_and_ui() -> None:
    root = client.get("/")
    print(f"STATUS GET / {root.status_code}")
    assert root.status_code == 200
    body = root.json()
    assert body["status"] == "ok"
    assert body["docs"] == "/docs"
    assert body["health"] == "/health"
    assert body["ui"] == "/ui"

    health = client.get("/health", headers={"Origin": "https://demo.example"})
    print(f"STATUS GET /health {health.status_code}")
    assert health.status_code == 200
    assert health.json() == {"status": "ok"}
    allow_origin = health.headers.get("access-control-allow-origin")
    print(f"CORS access-control-allow-origin {allow_origin}")
    assert allow_origin == "*"

    preflight = client.options(
        "/generate-notice",
        headers={
            "Origin": "https://demo.example",
            "Access-Control-Request-Method": "POST",
            "Access-Control-Request-Headers": "content-type",
        },
    )
    print(f"STATUS OPTIONS /generate-notice {preflight.status_code}")
    assert preflight.status_code == 200
    assert preflight.headers.get("access-control-allow-origin") == "*"

    ui = client.get("/ui")
    print(f"STATUS GET /ui {ui.status_code}")
    assert ui.status_code == 200
    assert "text/html" in ui.headers.get("content-type", "")
    assert "Draft notice" in ui.text

    script = client.get("/ui/app.js")
    print(f"STATUS GET /ui/app.js {script.status_code}")
    assert script.status_code == 200
    assert "API_BASE_URL" in script.text

    styles = client.get("/ui/styles.css")
    print(f"STATUS GET /ui/styles.css {styles.status_code}")
    assert styles.status_code == 200


if __name__ == "__main__":
    test_root_health_cors_and_ui()
    print("PASS tests/test_deploy_smoke.py")
