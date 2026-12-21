"""Check actual asset resolution, MIME, API discovery and CORS."""

import os
import re
import sys
from pathlib import Path
from urllib.parse import urljoin

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from fastapi.testclient import TestClient

from app.main import _allowed_origins, app

client = TestClient(app)


def test_root_health_cors_and_ui() -> None:
    for path in ("/", "/health", "/docs", "/openapi.json", "/ui", "/ui/"):
        response = client.get(path, follow_redirects=False)
        print(f"GET {path} {response.status_code}")
        assert response.status_code == 200
    root = client.get("/").json()
    assert (root["status"], root["health"], root["docs"], root["ui"]) == (
        "ok",
        "/health",
        "/docs",
        "/ui",
    )
    assert client.get("/health").json() == {"status": "ok"}
    for path in ("/ui", "/ui/"):
        page = client.get(path)
        assert "Draft notice" in page.text
        assert 'method="post"' in page.text and 'enctype="multipart/form-data"' in page.text
        links = re.findall(r'<(?:script|link) [^>]*?(?:src|href)="([^"]+)"', page.text)
        assert sorted(urljoin(path, link) for link in links) == [
            "/app.js",
            "/styles.css",
            "/ui/icon.svg",
        ]
    assert client.get("/ui/icon.svg").headers["content-type"] == "image/svg+xml"
    for path, mime, marker in (
        ("/app.js", "javascript", "window.location.origin"),
        ("/styles.css", "text/css", ".step-card"),
    ):
        response = client.get(path)
        print(f"GET {path} {response.status_code}")
        assert response.status_code == 200
        assert mime in response.headers["content-type"] and marker in response.text
        assert response.content == client.get("/ui" + path).content

    allowed = [
        o.strip().rstrip("/") for o in os.getenv("ALLOWED_ORIGINS", "").split(",") if o.strip()
    ]
    if os.getenv("RENDER_EXTERNAL_URL"):
        allowed.append(os.environ["RENDER_EXTERNAL_URL"].strip().rstrip("/"))
    for origin in ["https://demo.example", *(o for o in allowed if o != "*")]:
        preflight = client.options(
            "/generate-notice",
            headers={
                "Origin": origin,
                "Access-Control-Request-Method": "POST",
                "Access-Control-Request-Headers": "content-type",
            },
        )
        expected = "*" if "*" in allowed else origin if origin in allowed else None
        assert preflight.status_code == (200 if expected else 400)
        assert preflight.headers.get("access-control-allow-origin") == expected
        assert "access-control-allow-credentials" not in preflight.headers


def test_render_url_without_blueprint(monkeypatch):
    monkeypatch.setenv("RENDER_EXTERNAL_URL", "https://msme-odr.onrender.com/")
    monkeypatch.delenv("ALLOWED_ORIGINS", raising=False)
    assert _allowed_origins() == ["https://msme-odr.onrender.com"]
    monkeypatch.setenv(
        "ALLOWED_ORIGINS", " https://custom.example/, https://msme-odr.onrender.com "
    )
    assert _allowed_origins() == ["https://custom.example", "https://msme-odr.onrender.com"]


def test_render_start_command():
    start = "uvicorn app.main:app --host 0.0.0.0 --port $PORT"
    assert (ROOT / "Procfile").read_text().strip() == "web: " + start
    blueprint = (ROOT / "render.yaml").read_text()
    assert "startCommand: " + start in blueprint
    assert "healthCheckPath: /health" in blueprint


if __name__ == "__main__":
    test_root_health_cors_and_ui()
    test_render_start_command()
    print("PASS tests/test_deploy_smoke.py")
