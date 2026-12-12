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
