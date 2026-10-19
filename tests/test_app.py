import importlib.util
from pathlib import Path

from fastapi.testclient import TestClient

# Load app/main.py under a unique name (functions/processor/ also has a main.py)
_spec = importlib.util.spec_from_file_location(
    "app_main", Path(__file__).parents[1] / "app" / "main.py"
)
app_main = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(app_main)

client = TestClient(app_main.app)


def test_healthz():
    response = client.get("/healthz")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_index_renders():
    response = client.get("/")
    assert response.status_code == 200
    assert "Smart Image Pipeline" in response.text


def test_image_endpoints_not_implemented_yet():
    assert client.post("/images").status_code == 501
    assert client.get("/images/abc123").status_code == 501
