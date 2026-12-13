import json

import scranton_team as t


def test_default_model_is_not_offered_again(tmp_path, monkeypatch):
    monkeypatch.setattr(t, "SEEN_MODELS", tmp_path / "seen.json")
    (tmp_path / "seen.json").write_text(json.dumps({p: [] for p in t.PROVIDERS}), "utf-8")
    monkeypatch.setattr(t, "_model_ids", lambda pid: [["gpt-new", "GPT New"], ["gpt-other", "GPT Other"]] if pid == "codex" else [])
    monkeypatch.setattr(t, "provider_defaults", lambda: {"codex": "gpt-new"})
    monkeypatch.setattr(t.shutil, "which", lambda c: "/bin/x")
    out = t.new_models()
    assert [m[0] for m in out["codex"]["models"]] == ["gpt-other"]
    assert "gpt-new" in json.loads((tmp_path / "seen.json").read_text("utf-8"))["codex"]
