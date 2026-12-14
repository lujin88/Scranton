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
    out = json.loads(asyncio.run(app.scranton_attention()).body)["rows"]
    return {r["id"]: r["state"] for r in out}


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
    assert got[8] == "waiting_lu" and got[9] == "blocked" and got[10] == "waiting_lu"   # her 行 10 answer is older than the note


def test_pm_notes_do_not_keep_a_row_alive(monkeypatch):
    """12-14: agent-monitor row 9 looked alive on PM note edits while nobody worked on it."""
    now = time.time()
    rows = [{"id": 9, "state": "doing", "who": "visual2", "by": "pm", "since": now - 2 * 86400,
             "at": now - 600, "note": "在做", "ask": "坐下动效"}]
    msgs = [{"id": 1, "sender": "pm", "channel": "p", "timestamp": now - 300, "text": "行 9 visual2 回来做"}]
    assert _run(monkeypatch, rows, msgs)[9] == "stalled"


def test_maker_message_keeps_a_row_alive(monkeypatch):
    now = time.time()
    rows = [{"id": 9, "state": "doing", "who": "visual2", "by": "pm", "since": now - 2 * 86400,
             "at": now - 600, "note": "在做", "ask": "坐下动效"}]
    msgs = [{"id": 1, "sender": "visual2", "channel": "p", "timestamp": now - 300, "text": "行 9 熊 3/5 帧"}]
    assert 9 not in _run(monkeypatch, rows, msgs)


def test_asked_stuck_row_leaves_her_list_for_four_hours(monkeypatch):
    now = time.time()
    rows = [{"id": 9, "state": "doing", "who": "visual2", "by": "visual2", "since": now - 2 * 86400,
             "at": now - 86400, "note": "在做", "ask": "坐下动效"}]
    fresh = [{"id": 1, "sender": "Lu", "channel": "p", "timestamp": now - 600, "text": "@visual2 @pm p 行 9：还在做吗"}]
    assert 9 not in _run(monkeypatch, rows, fresh)
    old = [{"id": 1, "sender": "Lu", "channel": "p", "timestamp": now - 5 * 3600, "text": "@visual2 @pm p 行 9：还在做吗"}]
    assert _run(monkeypatch, rows, old)[9] == "stalled"
