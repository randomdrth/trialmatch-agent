from fastapi.testclient import TestClient

from app import app


def test_health():
    assert TestClient(app).get("/health").json() == {"status": "ok"}


def test_index_serves_page():
    r = TestClient(app).get("/")
    assert r.status_code == 200 and "TrialMatch" in r.text
