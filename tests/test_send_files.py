"""Teammates hand Lu files to download (Lu, 12-04), never secrets."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import mcp_bridge
from jobs import JobStore
from store import MessageStore


def test_files_attach_and_secrets_stay(tmp_path, monkeypatch):
    up = tmp_path / "uploads"
    monkeypatch.setattr(mcp_bridge, "config", {"images": {"upload_dir": str(up)}, "attachments": {"max_size_mb": 1}})
    doc = tmp_path / "plan.md"; doc.write_text("# plan")
    zipf = tmp_path / "site.zip"; zipf.write_bytes(b"PK")
    out, why = mcp_bridge._files_to_attach(f"{doc}\n{zipf}")
    assert why == "" and [a["name"] for a in out] == ["plan.md", "site.zip"]
    assert all((up / a["url"].rsplit("/", 1)[1]).read_bytes() for a in out)
    for name in (".env", ".env.local", "auth.json", "token.txt", "github-token.txt", "credentials.json", "server.pem", "id_rsa", "api-keys.csv", "grok_api_key", ".netrc", ".git-credentials"):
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
    key = tmp_path / "id_ed25519"; key.write_text("SECRET")
    link = tmp_path / "handoff.md"; link.symlink_to(key)
    got, why = mcp_bridge._files_to_attach(str(link))
    assert got == [] and "link" in why
    assert not any(p.read_text() == "SECRET" for p in up.iterdir())


def test_file_path_survives_empty_text_and_job_send(tmp_path, monkeypatch):
    """12-05: file-only sends were 'Empty message'; job_id dropped file_path entirely."""
    up = tmp_path / "uploads"
    monkeypatch.setattr(mcp_bridge, "config", {"images": {"upload_dir": str(up)}})
    monkeypatch.setattr(mcp_bridge, "registry", None)
    monkeypatch.setattr(mcp_bridge, "jobs", None)
    monkeypatch.setattr(mcp_bridge, "_resolve_tool_identity", lambda name, ctx, **k: (name, None))
    monkeypatch.setattr(mcp_bridge, "_picture_check", lambda *a, **k: (a[1], ""))
    st = MessageStore(str(tmp_path / "log.jsonl"))
    monkeypatch.setattr(mcp_bridge, "store", st)
    vid = tmp_path / "v2.mp4"; vid.write_bytes(b"ftyp")
    out = mcp_bridge.chat_send(sender="motion", message="", file_path=str(vid))
    assert out.startswith("Sent") and st.get_recent(1)[0]["attachments"][0]["name"] == "v2.mp4"
    js = JobStore(str(tmp_path / "jobs.json"))
    job = js.create("clip", "motion", "general", "Lu")
    monkeypatch.setattr(mcp_bridge, "jobs", js)
    out = mcp_bridge.chat_send(sender="motion", message="原速视频", file_path=str(vid), job_id=job["id"])
    assert "job #" in out
    att = js.get_messages(job["id"])[-1]["attachments"]
    assert att and att[-1]["name"] == "v2.mp4"
