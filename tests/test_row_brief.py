"""row_brief (Lu, 12-12): her words on a row reach whoever makes the next version."""
import time
import scranton_rowbrief as rb


def _msgs(now):
    return [
        {"id": 1, "channel": "p", "sender": "Lu", "timestamp": now - 9000, "text": "@visual 行 8：插画风格沿用图2，构图按图1"},
        {"id": 2, "channel": "p", "sender": "visual2", "timestamp": now - 8000, "text": "行 8 v3", "attachments": [{"url": "/uploads/a.png"}]},
        {"id": 3, "channel": "p", "sender": "Lu", "timestamp": now - 7000, "reply_to": 2, "text": "头像要正脸"},
        {"id": 4, "channel": "p", "sender": "Lu", "timestamp": now - 6500, "text": "> visual2: 行 8 v3\n好"},
        {"id": 5, "channel": "p", "sender": "Lu", "timestamp": now - 6000, "text": "@motion 行 9：别的行"},
        {"id": 6, "channel": "p", "sender": "motion", "timestamp": now - 5000, "text": "行 8 v4", "attachments": [{"url": "/uploads/b.png"}]},
        {"id": 7, "channel": "p", "sender": "Lu", "timestamp": now - 4000, "text": "@motion 行 8：chat 卡放中间"},
    ]


def test_gather_her_words_and_the_makers():
    now = time.time()
    g = rb.gather(_msgs(now), "p", "8", "Lu", now)
    assert [s["id"] for s in g["said"]] == [1, 3, 7]
    assert all("行 9" not in s["text"] for s in g["said"])
    assert g["makers"] == ["visual2", "motion"]
    t = rb.brief_text("p", "8", g)
    assert "#1" in t and "#7" in t and "visual2 → motion" in t


def test_hint_when_a_maker_hands_over_pictures():
    now = time.time()
    h = rb.delivery_hint("visual", "p", "@Lu 行 8 v5", True, _msgs(now), "Lu")
    assert "everything she said on 行 8" in h and "visual2" in h and "chat 卡放中间" in h
    assert rb.delivery_hint("visual", "p", "@Lu 行 8 v5", False, _msgs(now), "Lu") == ""
    assert rb.delivery_hint("dev", "p", "行 8", True, _msgs(now), "Lu") == ""
    assert rb.delivery_hint("visual", "p", "行 8 和 行 9", True, _msgs(now), "Lu") == ""


def test_open_points_and_checklist():
    import scranton_rowbrief as rb
    now = time.time()
    msgs = [
        {"id": 1, "sender": "Lu", "channel": "p", "timestamp": now - 500, "text": "@motion 行 8：字要弹出来"},
        {"id": 2, "sender": "Lu", "channel": "p", "timestamp": now - 400, "text": "@motion 行 8：可以，就这样"},
        {"id": 3, "sender": "Lu", "channel": "p", "timestamp": now - 300, "text": "@motion 气泡从中心弹出"},   # no row, aimed
        {"id": 4, "sender": "Scranton", "channel": "p", "timestamp": now - 200, "text": "Lu 在 #dm-pm 回了行 8：padding 一致",
         "metadata": {"mirror_by": "lu"}},
    ]
    g = rb.gather(msgs, "p", "8", "Lu", now=now, holds={"motion": {"8"}})
    pts = rb.open_points(g)
    assert [p["id"] for p in pts] == [3, 4]                    # after her yes; the aimed and mirrored ones count
    assert [p["id"] for p in rb.checklist_missing("行 8 v3：#3 ✓ 气泡弹出", pts)] == [4]
    assert rb.checklist_missing("行 8 v3：#3 ✓ … #4 ✗ 等定稿卡", pts) == []
    g2 = rb.gather(msgs, "p", "8", "Lu", now=now, holds={"motion": {"8", "9"}})
    assert [p["id"] for p in rb.open_points(g2)] == [4]        # motion holds two rows: #3 can't be placed


def test_a_no_does_not_wipe_open_points():
    """#49's gate: 不可以 contains 可以, 可以吗 is a question, A：还要改 is a reject.
    Treating those as a yes emptied the checklist, so the next picture skipped 字要弹出来."""
    now = time.time()
    msgs = [
        {"id": 1, "sender": "Lu", "channel": "p", "timestamp": now - 500, "text": "@motion 行 8：字要弹出来"},
        {"id": 2, "sender": "Lu", "channel": "p", "timestamp": now - 400, "text": "@motion 行 8：不可以"},
        {"id": 3, "sender": "Lu", "channel": "p", "timestamp": now - 300, "text": "@motion 行 8：可以吗"},
        {"id": 4, "sender": "Lu", "channel": "p", "timestamp": now - 200, "text": "@motion 行 8：A：还要改"},
    ]
    g = rb.gather(msgs, "p", "8", "Lu", now=now)
    assert [p["id"] for p in rb.open_points(g)] == [1, 2, 3, 4]
    msgs.append({"id": 5, "sender": "Lu", "channel": "p", "timestamp": now - 100, "text": "@motion 行 8：可以，就这样"})
    assert rb.open_points(rb.gather(msgs, "p", "8", "Lu", now=now)) == []


def test_handover_still_held_after_a_no(monkeypatch):
    import mcp_bridge
    now = time.time()
    msgs = [
        {"id": 1, "sender": "Lu", "channel": "p", "timestamp": now - 500, "text": "@motion 行 8：字要弹出来"},
        {"id": 2, "sender": "Lu", "channel": "p", "timestamp": now - 400, "text": "@motion 行 8：不可以"},
    ]
    monkeypatch.setattr(mcp_bridge, "_recent_messages", lambda n=4000: msgs)
    monkeypatch.setattr(mcp_bridge, "_owner_name", lambda: "Lu")
    monkeypatch.setattr(mcp_bridge, "_holds", lambda ch: {"motion": {"8"}})
    err = mcp_bridge._lu_points_check("motion", "p", "@Lu 行 8 v4", "", "/x/v4.mp4")
    assert err.startswith("Not sent.") and "#1" in err and "#2" in err
    assert mcp_bridge._lu_points_check("motion", "p", "@Lu 行 8 v4\n#1 ✓ 字弹出\n#2 ✗ 等她说怎么改", "", "/x/v4.mp4") == ""


def test_older_version_is_held(monkeypatch):
    import mcp_bridge
    msgs = [{"id": 1, "sender": "motion", "channel": "p", "text": "行 8 v16 原速", "attachments": [{"url": "/u/a.mp4"}]}]
    monkeypatch.setattr(mcp_bridge, "_recent_messages", lambda n=4000: msgs)
    monkeypatch.setattr(mcp_bridge, "_owner_name", lambda: "Lu")
    assert "already at v16" in mcp_bridge._lu_points_check("motion", "p", "@visualqa 行 8 v12", "", "/x/v12.mp4")
    assert mcp_bridge._lu_points_check("motion", "p", "@visualqa 行 8 v17", "", "/x/v17.mp4") == ""
    assert mcp_bridge._lu_points_check("motion", "p", "行 8 回到 v12，因为 Lu #5 要求", "", "/x/v12.mp4") == ""


def test_replies_carry_the_row_up_the_thread():
    import scranton_rowbrief as rb
    now = time.time()
    msgs = [
        {"id": 10, "sender": "pm", "channel": "p", "timestamp": now - 500, "text": "@motion 行 8 做 v15"},
        {"id": 11, "sender": "motion", "channel": "p", "timestamp": now - 400, "text": "v15 已附", "reply_to": 10,
         "attachments": [{"url": "/u/a.mp4"}]},
        {"id": 12, "sender": "Lu", "channel": "p", "timestamp": now - 300, "text": "字还是没弹出来", "reply_to": 11},
        {"id": 13, "sender": "Lu", "channel": "p", "timestamp": now - 200, "text": "再快一点", "reply_to": 12},
    ]
    g = rb.gather(msgs, "p", "8", "Lu", now=now)
    assert [s["id"] for s in g["said"]] == [12, 13] and g["makers"] == ["motion"]
