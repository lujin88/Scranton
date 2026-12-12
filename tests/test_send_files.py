"""Teammates hand Lu files to download (Lu, 12-04), never secrets."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import mcp_bridge


def test_files_attach_and_secrets_stay(tmp_path, monkeypatch):
    up = tmp_path / "uploads"
    monkeypatch.setattr(mcp_bridge, "config", {"images": {"upload_dir": str(up)}, "attachments": {"max_size_mb": 1}})
    doc = tmp_path / "plan.md"; doc.write_text("# plan")
    zipf = tmp_path / "site.zip"; zipf.write_bytes(b"PK")
    out, why = mcp_bridge._files_to_attach(f"{doc}\n{zipf}")
    assert why == "" and [a["name"] for a in out] == ["plan.md", "site.zip"]
    assert all((up / a["url"].rsplit("/", 1)[1]).read_bytes() for a in out)
    for name in (".env", ".env.local", "auth.json", "token.txt", "github-token.txt", "credentials.json", "server.pem", "id_rsa", "api-keys.csv", "grok_api_key", "google-image", "anthropic", "openai"):
        f = tmp_path / name; f.write_text("x")
        assert mcp_bridge._files_to_attach(str(f))[0] == [], name
    for name in ("keyboard-shortcuts.md", "auth-flow.md", "design-tokens.md", "env-setup.md"):
        f = tmp_path / name; f.write_text("x")
        assert mcp_bridge._files_to_attach(str(f))[1] == "", name
    assert "folder" in mcp_bridge._files_to_attach(str(tmp_path))[1]
    big = tmp_path / "big.bin"; big.write_bytes(b"0" * (2 * 1024 * 1024))
    assert "over 1 MB" in mcp_bridge._files_to_attach(str(big))[1]
    before = len(list(up.iterdir()))
    assert mcp_bridge._files_to_attach(f"{doc}\n{tmp_path / 'missing.pdf'}")[0] == []
    assert len(list(up.iterdir())) == before                      # nothing half-sent


def test_scranton_data_keys_are_not_attached(tmp_path, monkeypatch):
    """12-10 google-image (and anthropic/openai backups) live in data/keys/ with names the
    secret-name regex used to miss. A teammate attaching the path copied the live key into uploads."""
    up = tmp_path / "uploads"
    keys = tmp_path / "data" / "keys"
    keys.mkdir(parents=True)
    monkeypatch.setattr(mcp_bridge, "config", {"images": {"upload_dir": str(up)}, "attachments": {"max_size_mb": 1}})
    monkeypatch.setattr(mcp_bridge, "_KEYS_DIR", keys)
    odd = keys / "gemini"          # a future provider file: blocked by location, not by name
    odd.write_text("SECRET-KEY")
    got, why = mcp_bridge._files_to_attach(str(odd))
    assert got == [] and "secret" in why
    assert list(up.iterdir()) == [] if up.exists() else True
    # a work file next door still goes through
    note = tmp_path / "data" / "handoff.md"
    note.write_text("ok")
    got, why = mcp_bridge._files_to_attach(str(note))
    assert why == "" and got[0]["name"] == "handoff.md"
