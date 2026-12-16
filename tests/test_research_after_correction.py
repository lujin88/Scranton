"""Lu, 12-16: 「你先做 research 吧」 (fifth time in ten days). A correction of hers newer than the row's
参考卡 asks for new research before the next version; row_brief lists every version shown and approved."""
import json
import threading
import time
import types

import mcp_bridge
import scranton_refs as rf
import scranton_rowbrief as rb

CH = "agent-monitor"


def _store(monkeypatch, msgs):
    st = types.SimpleNamespace(_lock=threading.Lock(), _messages=msgs, get_recent=lambda n, channel=None: msgs)
    monkeypatch.setattr(mcp_bridge, "store", st)
    monkeypatch.setattr(mcp_bridge, "_owner_name", lambda: "Lu")
    monkeypatch.setattr(mcp_bridge, "_holds", lambda ch: {})


def _card(tmp_path, monkeypatch):
    monkeypatch.setattr(rf, "ROOT", tmp_path)
    err = rf.write(CH, "9", "motion", "1. Duolingo 坐下 https://example.com/a 0:03 屁股先碰椅面",
                   "1. 坐下前先屈膝\n2. 臀部后移再落座\n3. 双脚踩实")[1]
    assert not err, err
    return rf.path(CH, "9")


def test_correction_after_the_card_needs_new_research(tmp_path, monkeypatch):
    card = _card(tmp_path, monkeypatch)
    now = time.time()
    import os
    os.utime(card, (now - 3600, now - 3600))
    monkeypatch.setattr(mcp_bridge, "REFRESH_FROM", now - 7200)
    msgs = [{"id": 1, "channel": CH, "sender": "motion", "timestamp": now - 3000, "text": "行 9 v5", "attachments": [{"url": "/uploads/a.mp4"}]},
            {"id": 2, "channel": CH, "sender": "Lu", "timestamp": now - 60, "text": "@motion 行 9：熊的腿像假腿，你先做 research 吧"}]
    _store(monkeypatch, msgs)
    why = mcp_bridge._ref_first("motion", "@visualqa 行 9 v6", CH, "/x/v6.mp4", "")
    assert "corrected 行 9" in why and "#2" in why
    # card updated after her correction: goes through
    os.utime(card, (now, now))
    assert mcp_bridge._ref_first("motion", "@visualqa 行 9 v6", CH, "/x/v6.mp4", "") == ""
    # a plain fix with nothing to look up
    os.utime(card, (now - 3600, now - 3600))
    assert mcp_bridge._ref_first("motion", "无参考：她给了颜色值 #F5EFE1\n@visualqa 行 9 v6", CH, "/x/v6.png", "") == ""


def test_approvals_and_nudges_are_not_corrections(tmp_path, monkeypatch):
    card = _card(tmp_path, monkeypatch)
    now = time.time()
    import os
    os.utime(card, (now - 3600, now - 3600))
    monkeypatch.setattr(mcp_bridge, "REFRESH_FROM", now - 7200)
    _store(monkeypatch, [
        {"id": 3, "channel": CH, "sender": "Lu", "timestamp": now - 120, "text": "@motion 行 9：可以，就这样。"},
        {"id": 4, "channel": CH, "sender": "Lu", "timestamp": now - 60, "text": "@motion 行 9：还在做吗？一句话说做到哪、卡在哪。"}])
    assert mcp_bridge._ref_first("motion", "@visualqa 行 9 v6", CH, "/x/v6.mp4", "") == ""


def test_corrections_before_the_rule_started_dont_block(tmp_path, monkeypatch):
    monkeypatch.setattr(rf, "ROOT", tmp_path)
    now = time.time()
    monkeypatch.setattr(mcp_bridge, "REFRESH_FROM", now)
    _store(monkeypatch, [
        {"id": 1, "channel": CH, "sender": "motion", "timestamp": now - 3000, "text": "行 9 v5", "attachments": [{"url": "/uploads/a.mp4"}]},
        {"id": 2, "channel": CH, "sender": "Lu", "timestamp": now - 60, "text": "@motion 行 9：腿不对"}])
    assert mcp_bridge._ref_first("motion", "@visualqa 行 9 v6", CH, "/x/v6.mp4", "") == ""


def test_row_brief_lists_versions_shown_and_approved(tmp_path, monkeypatch):
    now = time.time()
    msgs = [{"id": 10, "channel": CH, "sender": "motion", "timestamp": now - 500, "text": "@Lu 行 9 v4", "attachments": [{"url": "/uploads/v4.mp4"}]},
            {"id": 11, "channel": CH, "sender": "Lu", "timestamp": now - 400, "reply_to": 10, "text": "腿不对"},
            {"id": 12, "channel": CH, "sender": "motion", "timestamp": now - 300, "reply_to": 11, "text": "改了", "attachments": [{"url": "/uploads/v5.mp4"}]}]
    g = rb.gather(msgs, CH, "9", "Lu", now=now)
    assert [v["id"] for v in g["versions"]] == [10, 12]
    (tmp_path / "approved").mkdir()
    (tmp_path / "approved" / "index.json").write_text(json.dumps([
        {"channel": CH, "row": 9, "approval": 7, "target": 6, "by": "motion", "at": 1.0, "said": "可以", "files": ["data/approved/x/v3.mp4"]},
        {"channel": "linkedin-post", "row": 9, "approval": 8, "target": 5, "by": "visual2", "at": 2.0, "said": "可以", "files": ["y.png"]}]))
    monkeypatch.setattr(mcp_bridge, "config", {"server": {"data_dir": str(tmp_path)}})
    g["approved"] = mcp_bridge._approved_for(CH, "9")
    text = rb.brief_text(CH, "9", g)
    assert "/uploads/v5.mp4" in text and "/uploads/v4.mp4" in text and "data/approved/x/v3.mp4" in text and "y.png" not in text
