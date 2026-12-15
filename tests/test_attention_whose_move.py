"""Activity (Lu, 12-11): rows she answered leave her list; stuck rows waiting for her are hers."""
import asyncio, json, time


class _Store:
    def __init__(self, msgs):
        import threading
        self._lock = threading.Lock()
        self._messages = msgs
    def get_by_id(self, i):
        return next((m for m in self._messages if m["id"] == i), None)


def _run(monkeypatch, rows, msgs):
    import app, mcp_bridge
    monkeypatch.setattr(app, "store", _Store(msgs))
    monkeypatch.setattr(app, "room_settings", {"username": "Lu", "channels": ["p"]})
    monkeypatch.setattr(app, "_project_channels", lambda: ["p"])
    monkeypatch.setattr(app, "_paused_channels", lambda: set())
    monkeypatch.setattr(app, "_sc_lessons", lambda: None)
    monkeypatch.setattr(app, "_sc_checks", lambda: [])
    monkeypatch.setattr(mcp_bridge, "BOARD", object())
    monkeypatch.setattr(mcp_bridge, "board_view", lambda ch: [dict(r) for r in rows])
    body = json.loads(asyncio.run(app.scranton_attention()).body)
    _run.stuck = body["stuck_team"]
    return {r["id"]: r["state"] for r in body["rows"]}


def test_answered_rows_leave_and_new_questions_come_back(monkeypatch):
    now = time.time()
    msgs = [
        {"id": 1, "sender": "visual", "channel": "p", "timestamp": now - 900, "text": "行 1 v3 在这，选一个"},
        {"id": 2, "sender": "Lu", "channel": "p", "timestamp": now - 800, "text": "@visual 行 1：B，背景再暗一点"},
        {"id": 3, "sender": "visual", "channel": "p", "timestamp": now - 900, "text": "行 2 两版"},
        {"id": 4, "sender": "Lu", "channel": "p", "timestamp": now - 850, "reply_to": 3, "text": "第二版"},
        {"id": 5, "sender": "visual", "channel": "p", "timestamp": now - 100, "text": "行 2 v4 照你说的改了"},
        {"id": 6, "sender": "pm", "channel": "p", "timestamp": now - 900, "text": "行 3 合并卡"},
    ]
    rows = [
        {"id": 1, "state": "waiting_lu", "msg": 1, "at": now - 900, "ask": "a"},
        {"id": 2, "state": "waiting_lu", "msg": 5, "at": now - 100, "ask": "b"},   # a newer question
        {"id": 3, "state": "waiting_lu", "msg": 6, "at": now - 900, "ask": "c"},   # never answered
    ]
    got = _run(monkeypatch, rows, msgs)
    assert 1 not in got and got[2] == "waiting_lu" and got[3] == "waiting_lu"


def test_stuck_row_that_waits_for_her_is_hers(monkeypatch):
    now = time.time()
    rows = [
        {"id": 8, "state": "blocked", "at": now - 60, "note": "仍等 Lu 填 Pictures Google key", "ask": "a"},
        {"id": 9, "state": "blocked", "at": now - 60, "note": "等 QA · PR #285", "ask": "b"},
        {"id": 10, "state": "blocked", "at": now - 60, "note": "等 Lu 点 Merge", "ask": "c"},
    ]
    msgs = [{"id": 1, "sender": "Lu", "channel": "p", "timestamp": now - 3600, "text": "@pm 行 10：好"}]
    got = _run(monkeypatch, rows, msgs)
    assert got[8] == "waiting_lu" and 9 not in got and got[10] == "waiting_lu"   # 9 waits on QA: the PM's; her 行 10 answer is older than the note


def test_pm_notes_do_not_keep_a_row_alive(monkeypatch):
    """12-14: agent-monitor row 9 looked alive on PM note edits while nobody worked on it."""
    now = time.time()
    rows = [{"id": 9, "state": "doing", "who": "visual2", "by": "pm", "since": now - 2 * 86400,
             "at": now - 600, "note": "在做", "ask": "坐下动效"}]
    msgs = [{"id": 1, "sender": "pm", "channel": "p", "timestamp": now - 300, "text": "行 9 visual2 回来做"}]
    assert 9 not in _run(monkeypatch, rows, msgs) and _run.stuck == 1


def test_maker_message_keeps_a_row_alive(monkeypatch):
    now = time.time()
    rows = [{"id": 9, "state": "doing", "who": "visual2", "by": "pm", "since": now - 2 * 86400,
             "at": now - 600, "note": "在做", "ask": "坐下动效"}]
    msgs = [{"id": 1, "sender": "visual2", "channel": "p", "timestamp": now - 300, "text": "行 9 熊 3/5 帧"}]
    assert 9 not in _run(monkeypatch, rows, msgs) and _run.stuck == 0


def test_stuck_on_the_team_is_not_on_her_list(monkeypatch):
    """12-14: rows waiting on the team kept coming back to her Activity."""
    now = time.time()
    rows = [{"id": 9, "state": "doing", "who": "visual2", "by": "visual2", "since": now - 2 * 86400,
             "at": now - 86400, "note": "在做", "ask": "坐下动效"},
            {"id": 10, "state": "blocked", "who": "dev", "at": now - 60, "note": "等 QA", "ask": "x"},
            {"id": 11, "state": "blocked", "who": "dev", "at": now - 60, "note": "等她回合", "ask": "y"}]
    got = _run(monkeypatch, rows, [])
    assert 9 not in got and 10 not in got and got[11] == "waiting_lu"


def test_unanswered_question_goes_to_the_pm_once(monkeypatch, tmp_path):
    import app, mcp_bridge
    now = time.time()
    msgs = [{"id": 5, "sender": "Lu", "channel": "p", "timestamp": now - 3600, "text": "@dev 行 124：？？问题是什么"},
            {"id": 6, "sender": "Lu", "channel": "p", "timestamp": now - 3600, "text": "@dev 行 125：好"},
            {"id": 7, "sender": "dev", "channel": "p", "timestamp": now - 600, "text": "行 125 改好了"}]
    monkeypatch.setattr(app, "store", _Store(msgs))
    monkeypatch.setattr(app, "room_settings", {"username": "Lu", "channels": ["p"]})
    monkeypatch.setattr(app, "_project_channels", lambda: ["p"])
    monkeypatch.setattr(app, "_paused_channels", lambda: set())
    monkeypatch.setattr(app, "_UNANSWERED", tmp_path / "u.json")
    monkeypatch.setattr(mcp_bridge, "BOARD", object())
    monkeypatch.setattr(mcp_bridge, "board_view", lambda ch: [{"id": 124, "state": "in_pr"}, {"id": 125, "state": "doing"}])
    first = app._sc_unanswered_pokes(now)
    assert [(c, mid) for c, _, mid in first] == [("p", 5)] and "行 124" in first[0][1]
    assert "@dev" not in first[0][1]
    assert app._sc_unanswered_pokes(now) == []


def test_unanswered_poke_quote_does_not_wake_the_holder(monkeypatch, tmp_path):
    """12-15: quoting '@visual2 @pm …还在做吗' as Scranton started visual2 (human-path routing)."""
    import app, mcp_bridge, router as R
    now = time.time()
    msgs = [{"id": 9, "sender": "Lu", "channel": "p", "timestamp": now - 3600,
             "text": "@visual2 @pm agent-monitor 行 9：还在做吗"}]
    monkeypatch.setattr(app, "store", _Store(msgs))
    monkeypatch.setattr(app, "room_settings", {"username": "Lu", "channels": ["p"]})
    monkeypatch.setattr(app, "_project_channels", lambda: ["p"])
    monkeypatch.setattr(app, "_paused_channels", lambda: set())
    monkeypatch.setattr(app, "_UNANSWERED", tmp_path / "u.json")
    monkeypatch.setattr(mcp_bridge, "BOARD", object())
    monkeypatch.setattr(mcp_bridge, "board_view", lambda ch: [{"id": 9, "state": "doing", "who": "visual2"}])
    first = app._sc_unanswered_pokes(now)
    assert len(first) == 1 and first[0][2] == 9
    text = first[0][1]
    assert "@visual2" not in text and text.startswith("@pm")
    assert R.Router(["pm", "visual2", "dev"]).get_targets("Scranton", text, "p") == ["pm"]


def test_unanswered_poke_skips_a_yes(monkeypatch, tmp_path):
    """A merge/approval is not an unanswered question; waking the PM for '合' burns the plan."""
    import app, mcp_bridge
    now = time.time()
    msgs = [{"id": 8, "sender": "Lu", "channel": "p", "timestamp": now - 3600, "text": "@pm 行 124：合"}]
    monkeypatch.setattr(app, "store", _Store(msgs))
    monkeypatch.setattr(app, "room_settings", {"username": "Lu", "channels": ["p"]})
    monkeypatch.setattr(app, "_project_channels", lambda: ["p"])
    monkeypatch.setattr(app, "_paused_channels", lambda: set())
    monkeypatch.setattr(app, "_UNANSWERED", tmp_path / "u.json")
    monkeypatch.setattr(mcp_bridge, "BOARD", object())
    monkeypatch.setattr(mcp_bridge, "board_view", lambda ch: [{"id": 124, "state": "in_pr"}])
    assert app._sc_unanswered_pokes(now) == []
