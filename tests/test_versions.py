"""Pictures going backwards (Lu, 12-12)."""
import time
import scranton_versions as sv


def _setup(tmp_path, monkeypatch):
    monkeypatch.setattr(sv, "CACHE", tmp_path / "sha.json")
    up = tmp_path / "uploads"; up.mkdir()
    (up / "v2.png").write_bytes(b"v2-bytes")
    (up / "v3.png").write_bytes(b"v3-bytes")
    work = tmp_path / "work"; work.mkdir()
    (work / "old-v2-copy.png").write_bytes(b"v2-bytes")        # same picture under another name
    (work / "v3-again.png").write_bytes(b"v3-bytes")
    (work / "v4.png").write_bytes(b"v4-bytes")
    return up, work


def test_turned_down_picture_is_refused_even_under_another_name(tmp_path, monkeypatch):
    up, work = _setup(tmp_path, monkeypatch)
    now = time.time()
    msgs = [
        {"id": 1, "channel": "p", "sender": "visual2", "timestamp": now - 5000, "text": "行 6 v2", "attachments": [{"url": "/uploads/v2.png"}]},
        {"id": 2, "channel": "p", "sender": "Lu", "timestamp": now - 4900, "reply_to": 1, "text": "不是这张"},
    ]
    err = sv.check("visual2", "p", [str(work / "old-v2-copy.png")], msgs, "Lu", up, now)
    assert "turned down" in err and "#2" in err
    assert sv.check("visual2", "p", [str(work / "v4.png")], msgs, "Lu", up, now) == ""
    assert sv.check("Lu", "p", [str(work / "old-v2-copy.png")], msgs, "Lu", up, now) == ""      # she may
    assert sv.check("visual2", "other", [str(work / "old-v2-copy.png")], msgs, "Lu", up, now) == ""


def test_no_by_row_number_and_lu_bringing_it_back(tmp_path, monkeypatch):
    up, work = _setup(tmp_path, monkeypatch)
    now = time.time()
    msgs = [
        {"id": 5, "channel": "p", "sender": "visualqa", "timestamp": now - 9000, "text": "@Lu 行 9 v11 做好了", "attachments": [{"url": "/uploads/v3.png"}]},
        {"id": 6, "channel": "p", "sender": "Lu", "timestamp": now - 8900, "text": "@visualqa 行 9：你是在搞笑吗？"},
    ]
    assert "turned down" in sv.check("visual2", "p", [str(work / "v3-again.png")], msgs, "Lu", up, now)
    msgs.append({"id": 7, "channel": "p", "sender": "Lu", "timestamp": now - 8000, "text": "还是用这张吧", "attachments": [{"url": "/uploads/v3.png"}]})
    assert "turned down" not in sv.check("visual2", "p", [str(work / "v3-again.png")], msgs, "Lu", up, now)


def test_same_picture_twice_within_two_hours(tmp_path, monkeypatch):
    up, work = _setup(tmp_path, monkeypatch)
    now = time.time()
    msgs = [{"id": 9, "channel": "p", "sender": "visual2", "timestamp": now - 600, "text": "v10", "attachments": [{"url": "/uploads/v3.png"}]}]
    err = sv.check("visual", "p", [str(work / "v3-again.png")], msgs, "Lu", up, now)
    assert "already in #p as #9" in err
    assert sv.check("visual", "p", [str(work / "v3-again.png")], msgs, "Lu", up, now + 3 * 3600) == ""
    assert sv.check("visual", "p", ["/nope.txt"], msgs, "Lu", up, now) == ""


def test_turned_down_video_is_refused_even_with_a_qa_pass(tmp_path, monkeypatch):
    """12-16 put videos on the path to Lu (sha pass + frame sheets) but the 12-12 backwards
    check only hashed stills. Same bytes after 「不是这张」 reached her again: the QA pass for
    that exact file was still in the channel, so _video_needs_pass let it through."""
    monkeypatch.setattr(sv, "CACHE", tmp_path / "sha.json")
    up = tmp_path / "uploads"; up.mkdir()
    (up / "L4c.mp4").write_bytes(b"raccoon-export")
    work = tmp_path / "work"; work.mkdir()
    (work / "L4c-again.mp4").write_bytes(b"raccoon-export")   # same clip, new name
    (work / "L5.mp4").write_bytes(b"new-export")
    now = time.time()
    msgs = [
        {"id": 1, "channel": "p", "sender": "motion", "timestamp": now - 5000,
         "text": "行 9 v4", "attachments": [{"url": "/uploads/L4c.mp4"}]},
        {"id": 2, "channel": "p", "sender": "visualqa", "timestamp": now - 4800,
         "text": "行 9\n视觉通过 e826983efc3fc126"},
        {"id": 3, "channel": "p", "sender": "Lu", "timestamp": now - 4700, "reply_to": 1, "text": "不是这张"},
    ]
    err = sv.check("motion", "p", [str(work / "L4c-again.mp4")], msgs, "Lu", up, now)
    assert "turned down" in err and "#3" in err
    assert sv.check("motion", "p", [str(work / "L5.mp4")], msgs, "Lu", up, now) == ""
    # same clip twice in two hours, even without a no
    msgs2 = [{"id": 9, "channel": "p", "sender": "motion", "timestamp": now - 600,
              "text": "v4", "attachments": [{"url": "/uploads/L4c.mp4"}]}]
    assert "already in #p as #9" in sv.check("visual2", "p", [str(work / "L4c-again.mp4")], msgs2, "Lu", up, now)


def test_quoted_words_are_not_her_no(tmp_path, monkeypatch):
    up, work = _setup(tmp_path, monkeypatch)
    now = time.time()
    msgs = [
        {"id": 1, "channel": "p", "sender": "visual2", "timestamp": now - 5000, "text": "v2", "attachments": [{"url": "/uploads/v2.png"}]},
        {"id": 2, "channel": "p", "sender": "Lu", "timestamp": now - 4900, "reply_to": 1, "text": "> 视觉设计师 2: 已重做\n好，继续"},
    ]
    assert "turned down" not in sv.check("visual2", "p", [str(work / "old-v2-copy.png")], msgs, "Lu", up, now + 3 * 3600)
