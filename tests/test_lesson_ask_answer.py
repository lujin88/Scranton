"""12-14: her question about a proposed rule, and the answer, come back on the Activity card."""
import asyncio, json, time


class _Store:
    def __init__(self, msgs):
        import threading
        self._lock = threading.Lock()
        self._messages = msgs
    def get_by_id(self, i):
        return next((m for m in self._messages if m["id"] == i), None)


class _L:
    def __init__(self, items):
        self.items = items
    def get(self, ch):
        return {"pending": [dict(i) for i in self.items]}


def test_question_answer_and_duplicates(monkeypatch):
    import app, mcp_bridge
    now = time.time()
    rule = "坐下动画要交代完整过程"
    msgs = [
        {"id": 1, "sender": "Lu", "channel": "p", "timestamp": now - 60, "text": f"@harness 关于你提的这条偏好「{rule}」：我感觉一直没做"},
        {"id": 2, "sender": "harness", "channel": "p", "timestamp": now - 30, "text": "出自 #30158 和 #31059"},
    ]
    monkeypatch.setattr(app, "store", _Store(msgs))
    monkeypatch.setattr(app, "room_settings", {"username": "Lu", "channels": ["p"]})
    monkeypatch.setattr(app, "_project_channels", lambda: ["p"])
    monkeypatch.setattr(app, "_paused_channels", lambda: set())
    monkeypatch.setattr(app, "_sc_checks", lambda: [])
    monkeypatch.setattr(app, "_sc_lessons", lambda: _L([{"id": 1, "text": rule, "by": "harness"},
                                                        {"id": 2, "text": rule, "by": "harness"},
                                                        {"id": 3, "text": "别的", "by": "harness"}]))
    monkeypatch.setattr(mcp_bridge, "BOARD", None)
    out = json.loads(asyncio.run(app.scranton_attention()).body)["lessons"][0]["items"]
    assert [i["id"] for i in out] == [1, 3]
    assert out[0]["asked"]["text"] == "我感觉一直没做" and out[0]["answer"]["id"] == 2
    assert "asked" not in out[1]
