"""Three times sent back since Lu's last direction: the maker stops (Lu, 12-15)."""
import mcp_bridge


def _gate(monkeypatch, msgs):
    class _S:
        def get_recent(self, n, channel=None):
            return msgs
    monkeypatch.setattr(mcp_bridge, "store", _S())
    monkeypatch.setattr(mcp_bridge, "_owner_name", lambda: "Lu")
    return mcp_bridge._third_round_stop("motion", "@visualqa 行 8 v5", "linkedin-post", "", "/x/v5.mp4")


def test_three_backs_stop_a_fourth(monkeypatch):
    msgs = [{"id": 1, "sender": "Lu", "text": "@motion 行 8：A：按这四帧做"},
            {"id": 2, "sender": "visualqa", "text": "行 8 视觉要改 abc"},
            {"id": 3, "sender": "Lu", "text": "@motion 行 8：还是不对，手指太粗"},
            {"id": 4, "sender": "visualqa", "text": "行 8 v4 不通过"}]
    assert "sent back 3 times" in _gate(monkeypatch, msgs)


def test_her_direction_starts_over_and_quotes_dont_count(monkeypatch):
    msgs = [{"id": 2, "sender": "visualqa", "text": "行 8 视觉要改"},
            {"id": 3, "sender": "visualqa", "text": "行 8 不通过"},
            {"id": 4, "sender": "visualqa", "text": "行 8 没过"},
            {"id": 5, "sender": "Lu", "text": "> 视觉校正: 行 8 不通过\n@motion 行 8：B：换成静帧轮播"},
            {"id": 6, "sender": "visualqa", "text": "行 8 视觉要改"}]
    assert _gate(monkeypatch, msgs) == ""
    assert mcp_bridge._third_round_stop("pm", "行 8 图", "linkedin-post", "/x/a.png", "") == ""       # PM may show her


def test_unhappy_with_direction_starts_over(monkeypatch):
    msgs = [{"id": 2, "sender": "visualqa", "text": "行 8 视觉要改"},
            {"id": 3, "sender": "visualqa", "text": "行 8 不通过"},
            {"id": 4, "sender": "Lu", "text": "@pm 行 8：都不对，改成静帧轮播，字要弹出来"},
            {"id": 5, "sender": "visualqa", "text": "行 8 没过"}]
    assert _gate(monkeypatch, msgs) == ""
    msgs2 = msgs[:2] + [{"id": 4, "sender": "Lu", "text": "@motion 行 8：还是不对"}]
    assert "sent back 3 times" in _gate(monkeypatch, msgs2)
