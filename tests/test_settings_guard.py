"""12-04: a process that never read settings.json must not write over it (the local file lost 18 channels)."""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import app


def test_unread_settings_are_not_overwritten(tmp_path, monkeypatch):
    f = tmp_path / "settings.json"
    f.write_text(json.dumps({"channels": ["general", "a", "b", "c"]}))
    monkeypatch.setattr(app, "config", {"server": {"data_dir": str(tmp_path)}})
    monkeypatch.setattr(app, "_settings_loaded_from", "")
    monkeypatch.setattr(app, "room_settings", {"channels": ["general"]})
    app._save_settings()                                          # defaults, never read: nothing written
    assert json.loads(f.read_text())["channels"] == ["general", "a", "b", "c"]
    app._load_settings()
    app.room_settings["channels"].append("d")
    app._save_settings()                                          # read first: saved
    assert json.loads(f.read_text())["channels"][-1] == "d"
