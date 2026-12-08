from trialmatch import agents


def test_vertex_is_default_and_keyless(monkeypatch):
    for k in ("TRIALMATCH_MODEL", "TRIALMATCH_MODEL_MATCHER", "GEMINI_API_KEY"):
        monkeypatch.delenv(k, raising=False)
    assert agents.model_name("matcher") == "vertex_ai/gemini-3.5-flash"
    assert agents._extra_args()["vertex_location"] == "global"
    assert agents.litellm_model("matcher").inner.api_key == "unused"


def test_ai_studio_fallback(monkeypatch):
    monkeypatch.setenv("TRIALMATCH_MODEL", "gemini/gemini-3.5-flash")
    monkeypatch.setenv("GEMINI_API_KEY", "test-key")
    assert "vertex_location" not in agents._extra_args()
    assert agents.litellm_model("matcher").inner.api_key == "test-key"
