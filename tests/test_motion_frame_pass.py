"""A video reaches Lu only with visual QA's pass on that exact file, made from sheets of every frame
(Lu, 12-16: 「这个小浣熊是幽灵吗？」 — row 9 passed twice with dissolves nobody had looked at)."""
import shutil
import subprocess

import pytest
from PIL import Image

import scranton_motioncheck as mc


def _frames(n=20):
    return [Image.new("RGB", (64, 36), (i * 10, 40, 40)) for i in range(n)]


def test_sheets_number_every_frame():
    sh = mc.sheets(_frames(20), 20.0)
    assert len(sh) == 2                                   # 16 a sheet
    assert mc.sheets([], 20.0) == []


def test_passed_shas_reads_only_visualqa_pass_lines():
    msgs = [
        {"channel": "p", "sender": "visualqa", "text": "行 9 L4c\n视觉通过 e826983efc3fc126\n其余 ok"},
        {"channel": "p", "sender": "visualqa-2", "text": "视觉通过 ae435b5ebafb4a58"},
        {"channel": "p", "sender": "motion", "text": "视觉通过 5da8951bd2c6aaaa"},        # not QA
        {"channel": "p", "sender": "visualqa", "text": "视觉要改 0123456789abcdef"},     # not a pass
        {"channel": "q", "sender": "visualqa", "text": "视觉通过 fedcba9876543210"},      # other channel
    ]
    assert mc.passed_shas(msgs, "p") == {"e826983efc3f", "ae435b5ebafb"}


def test_a_later_fail_retracts_the_pass():
    sha = "e826983efc3f"
    msgs = [
        {"channel": "p", "sender": "visualqa", "text": f"行 9\n视觉通过 {sha}"},
        {"channel": "p", "sender": "visualqa", "text": f"> 视觉通过 {sha}\n行 9 视觉要改 {sha}"},
    ]
    assert sha not in mc.passed_shas(msgs, "p")
    msgs.append({"channel": "p", "sender": "visualqa", "text": f"视觉通过 {sha}"})
    assert sha in mc.passed_shas(msgs, "p")
    # fail line names the row; sha is on the sheets line they pasted
    msgs2 = [
        {"channel": "p", "sender": "visualqa", "text": f"视觉通过 {sha}"},
        {"channel": "p", "sender": "visualqa", "text": f"行 9 视觉要改\nL4c.mp4 sha {sha}：120 帧"},
    ]
    assert sha not in mc.passed_shas(msgs2, "p")


@pytest.fixture
def gate(tmp_path, monkeypatch):
    import mcp_bridge
    monkeypatch.setattr(mc, "ROOT", tmp_path / "mc")
    monkeypatch.setattr(mcp_bridge, "_owner_name", lambda: "Lu")
    msgs = []
    monkeypatch.setattr(mcp_bridge, "_recent_messages", lambda n=8000: msgs)
    video = tmp_path / "L4c.mp4"
    video.write_bytes(b"first export")
    return mcp_bridge._video_needs_pass, msgs, video


def _fake_record(sha):
    d = mc.ROOT / sha
    d.mkdir(parents=True)
    (d / "record.json").write_text('{"sha256": "%s", "sheets": []}' % sha, "utf-8")


def test_video_to_lu_needs_a_pass_on_that_file(gate):
    check, msgs, video = gate
    sha = mc.sha256(video)
    # fail first: nothing passed, so it is stopped
    assert "no visual QA pass" in check("motion", "@Lu 行 9 三段小样", "p", "", str(video))
    # a pass with no frame sheets behind it is not enough
    msgs.append({"channel": "p", "sender": "visualqa", "text": f"行 9\n视觉通过 {sha[:12]}"})
    assert "without frame sheets" in check("motion", "@Lu 行 9", "p", str(video), "")
    _fake_record(sha)
    assert check("motion", "@Lu 行 9", "p", str(video), "") == ""
    # re-exported after the pass: the old pass does not cover the new bytes
    video.write_bytes(b"second export")
    assert "no visual QA pass" in check("motion", "@Lu 行 9", "p", str(video), "")


def test_video_to_lu_blocked_after_qa_fails_the_same_file(gate):
    check, msgs, video = gate
    sha = mc.sha256(video)
    _fake_record(sha)
    msgs.append({"channel": "p", "sender": "visualqa", "text": f"行 9\n视觉通过 {sha[:12]}"})
    assert check("motion", "@Lu 行 9", "p", str(video), "") == ""
    msgs.append({"channel": "p", "sender": "visualqa", "text": f"行 9 视觉要改 {sha[:12]}"})
    assert "no visual QA pass" in check("motion", "@Lu 行 9", "p", str(video), "")


def test_what_the_gate_leaves_alone(gate):
    check, msgs, video = gate
    v = str(video)
    assert check("motion", "@visualqa 行 9 请验", "p", v, "") == ""          # to QA, not to Lu
    assert check("visualqa", "@Lu 行 9 两帧对比", "p", v, "") == ""          # QA's own evidence
    assert check("motion", "@Lu 行 9 定帧", "p", "/x/still.png", "") == ""   # not a video
    assert check("motion", "@Lu 行 9", "dm-motion", v, "") == ""
    assert check("motion", "未验：Lu #32406 要先看原速\n@Lu 行 9", "p", v, "") == ""
    assert "no visual QA pass" in check("pm", "@Lu 行 9 两个方案", "p", v, "")  # the PM forwarding it too


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="needs ffmpeg")
def test_make_sheets_from_a_real_video(tmp_path, monkeypatch):
    monkeypatch.setattr(mc, "ROOT", tmp_path / "mc")
    clip = tmp_path / "c.mp4"
    subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc=size=160x90:rate=20:duration=1.2",
                    "-pix_fmt", "yuv420p", str(clip)], check=True)
    rec = mc.make(clip)
    assert rec["frames"] == 24 and len(rec["sheets"]) == 2 and rec["sha256"] == mc.sha256(clip)
    assert mc.record(rec["sha256"][:12])["frames"] == 24
    assert mc.make(clip)["made_at"] == rec["made_at"]       # same bytes: made once
