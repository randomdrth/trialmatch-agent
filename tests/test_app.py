import json

from fastapi.testclient import TestClient

import app as app_module
from trialmatch.pipeline import Screening

client = TestClient(app_module.app)


def events(response) -> list[dict]:
    return [json.loads(line[6:]) for line in response.text.splitlines() if line.startswith("data: ")]


def test_health_and_page():
    assert client.get("/health").json() == {"status": "ok"}
    assert "TrialMatch" in client.get("/").text


def test_match_streams_progress_then_done(monkeypatch):
    async def fake_match(text, on_event=None):
        on_event({"type": "stage", "stage": "intake", "status": "start"})
        return Screening(profile_text=text, message="ok")
    monkeypatch.setattr(app_module.pipeline, "match", fake_match)
    ev = events(client.post("/match", json={"profile": "58-year-old man with type 2 diabetes"}))
    assert ev[0]["type"] == "stage" and ev[-1]["type"] == "done"
    assert ev[-1]["screening"]["profile_text"] == "58-year-old man with type 2 diabetes"


def test_errors_are_shown_not_500(monkeypatch):
    async def broken(text, on_event=None):
        raise PermissionError("Vertex says no")
    monkeypatch.setattr(app_module.pipeline, "match", broken)
    r = client.post("/match", json={"profile": "x"})
    assert r.status_code == 200 and events(r)[-1] == {"type": "error", "message": "PermissionError: Vertex says no"}


def test_refine_accepts_the_state_it_sent(monkeypatch):
    async def fake_refine(state, answers, on_event=None):
        return state.model_copy(update={"round": state.round + 1})
    monkeypatch.setattr(app_module.pipeline, "refine", fake_refine)
    state = Screening(profile_text="p").model_dump()
    ev = events(client.post("/refine", json={"state": state, "answers": [{"question": "q", "answer": "a"}]}))
    assert ev[-1]["screening"]["round"] == 2


def test_oversized_profile_rejected():
    assert client.post("/match", json={"profile": "x" * 20_000}).status_code == 422


def test_sample_is_a_valid_screening():
    r = client.get("/sample")
    assert r.status_code == 200
    s = Screening.model_validate(r.json())
    assert s.results and s.questions and r.json()["sample"]["saved_at"]
