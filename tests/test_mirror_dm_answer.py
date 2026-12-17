"""12-16: her answers in #dm-pm reach the project channel too (#32239 was 'not received')."""
import app

Q = """@Lu 18:00 清单（3 件）
1. #agent-monitor 行 9 坐下动效 v4（图 1 原速 GIF｜图 2 v3 对比 v4）：
A. 认可 v4（推荐） B. 还要改
2. #linkedin-post 行 8「Pick 3 #1」v14 原速（图 3 GIF）：
A. 认可 v14（推荐） B. 还要改 C. 其他
3. harness-core #130 合并"""


def test_target_from_item_number():
    assert app._digest_target("@pm 2C：这个跟我想象当中的不一样", Q) == ("linkedin-post", 8)
    assert app._digest_target("@pm 1C：小浣熊走路", Q) == ("agent-monitor", 9)
    assert app._digest_target("@pm 3A", Q) is None                       # no row in item 3
    assert app._digest_target("@pm A：可以", "@Lu #gratula 行 11 v11：A. 认可") == ("gratula", 11)
    assert app._digest_target("@pm A：可以", Q) is None                  # several rows, no number: not sure


class _Store:
    def __init__(self, parent):
        self.parent, self.added = parent, []
    def get_by_id(self, i):
        return self.parent if i == self.parent["id"] else None
    def add(self, sender, text, **kw):
        self.added.append((sender, text, kw))


def test_mirror_posts_in_the_project_channel(monkeypatch):
    st = _Store({"id": 32235, "sender": "pm", "text": Q})
    monkeypatch.setattr(app, "store", st)
    monkeypatch.setattr(app, "room_settings", {"username": "Lu", "channels": ["dm-pm", "linkedin-post", "agent-monitor"]})
    app._sc_mirror_dm_answer({"id": 32239, "sender": "Lu", "channel": "dm-pm", "reply_to": 32235, "text": "@pm 2C：整个 bubble 从下往上"})
    (sender, text, kw), = st.added
    assert sender == "Scranton" and kw["channel"] == "linkedin-post" and "行 8" in text and "#32239" in text
    assert kw["metadata"]["mirror_by"] == "lu"
    app._sc_mirror_dm_answer({"id": 1, "sender": "pm", "channel": "dm-pm", "reply_to": 32235, "text": "2C"})   # not hers
    app._sc_mirror_dm_answer({"id": 2, "sender": "Lu", "channel": "linkedin-post", "reply_to": 32235, "text": "2C：x"})  # not a DM
    assert len(st.added) == 1


# 12-16 23:01: a new message under the 18:00 list (not a reply, no 行 N) left row 9 on Activity.
class _Store2(_Store):
    def __init__(self, msgs):
        import threading
        self._messages, self._lock, self.added = msgs, threading.Lock(), []
    def get_by_id(self, i):
        return next((m for m in self._messages if m["id"] == i), None)


def test_new_message_under_a_dm_list_counts_as_her_answer(monkeypatch):
    q = {"id": 32489, "sender": "pm", "channel": "dm-pm", "timestamp": 1000.0, "text": "@Lu #agent-monitor 行 9 乌龟 A／B"}
    msgs = [q, {"id": 32504, "sender": "Lu", "channel": "dm-pm", "timestamp": 2000.0, "text": "@pm 你这个不应该先做 research 吗？"}]
    st = _Store2(msgs)
    monkeypatch.setattr(app, "store", st)
    monkeypatch.setattr(app, "room_settings", {"username": "Lu", "channels": ["dm-pm", "agent-monitor"]})
    assert app._lu_spoke_in_dm_after(q, "agent-monitor", 9) == (2000.0, 32504)
    assert app._lu_spoke_in_dm_after(q) == (2000.0, 32504)                            # one-row card: still hers
    assert app._lu_spoke_in_dm_after(dict(q, channel="agent-monitor")) == (0.0, 0)   # project channels: by row, as before
    assert app._lu_spoke_in_dm_after(dict(q, timestamp=3000.0), "agent-monitor", 9) == (0.0, 0)
    assert app._lu_spoke_in_dm_after(None) == (0.0, 0)
    # and it reaches the project channel, like a reply would
    app._sc_mirror_dm_answer(msgs[1])
    (sender, text, kw), = st.added
    assert kw["channel"] == "agent-monitor" and "行 9" in text and "#32504" in text


def test_one_digest_item_does_not_answer_the_others(monkeypatch):
    """12-17: 2C on the 18:00 list hid #agent-monitor 行 9 from Activity — any later DM counted."""
    q = {"id": 32235, "sender": "pm", "channel": "dm-pm", "timestamp": 1000.0, "text": Q}
    msgs = [q, {"id": 32239, "sender": "Lu", "channel": "dm-pm", "timestamp": 2000.0,
                "reply_to": 32235, "text": "@pm 2C：整个 bubble 从下往上"}]
    st = _Store2(msgs)
    monkeypatch.setattr(app, "store", st)
    monkeypatch.setattr(app, "room_settings", {"username": "Lu", "channels": ["dm-pm", "linkedin-post", "agent-monitor"]})
    assert app._lu_spoke_in_dm_after(q, "linkedin-post", 8) == (2000.0, 32239)
    assert app._lu_spoke_in_dm_after(q, "agent-monitor", 9) == (0.0, 0)
    later = {"id": 32250, "sender": "Lu", "channel": "dm-pm", "timestamp": 3000.0, "text": "@pm 收到"}
    st._messages.append(later)
    assert app._lu_spoke_in_dm_after(q, "agent-monitor", 9) == (0.0, 0)
    assert app._lu_spoke_in_dm_after(q, "linkedin-post", 8) == (2000.0, 32239)
