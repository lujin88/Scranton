"""Tab suggestions (Lu, 12-04): what Lu would send next, one per waiting message, capped."""
import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import scranton_suggest as sg
from store import MessageStore


def test_target_is_what_waits_on_lu():
    msgs = [{"id": 1, "sender": "pm", "text": "进度正常"}, {"id": 2, "sender": "motion", "text": "@Lu v4 好了，A 用 B 改"}]
    assert sg.pick_target(msgs, "Lu", None)["id"] == 2
    assert sg.pick_target(msgs + [{"id": 3, "sender": "Lu", "text": "好"}], "Lu", None) is None
    assert sg.pick_target(msgs, "Lu", 1)["id"] == 1
    assert sg.pick_target([{"id": 1, "sender": "pm", "text": "进度正常"}], "Lu", None) is None


def test_clean_keeps_just_the_line():
    assert sg._clean('“@motion 用 v4，只把眨眼加大”\n') == "@motion 用 v4，只把眨眼加大"
    assert sg._clean("Lu：A：可以") == "A：可以"
    assert sg._clean("\n\n") == ""


def test_one_call_per_message_and_a_daily_cap(tmp_path):
    st = MessageStore(str(tmp_path / "log.jsonl"))
    st.add("Lu", "@motion 做一版", channel="g")
    st.add("motion", "@Lu 行 2 v4 好了，看原速视频", channel="g")
    calls = []

    async def fake(cfg, prompt):
        calls.append(prompt)
        return "@motion 眨眼看不出来，在 v4 上把幅度加大，交原速视频", ""
    sg._cache.clear(); sg._count.update(day="", n=0)
    cfg = {"suggest": {"daily_cap": 1}}
    a = asyncio.run(sg.suggest(st, cfg, "g", None, "Lu", {"motion": "动效设计师"}, runner=fake))
    b = asyncio.run(sg.suggest(st, cfg, "g", None, "Lu", {}, runner=fake))
    assert a["text"].startswith("@motion") and b["text"] == a["text"] and len(calls) == 1
    assert "Lu 现在要回的是这条（@motion）" in calls[0] and "Lu 平时说话的样子" in calls[0]
    st.add("pm", "@Lu 选 A 还是 B", channel="g")
    assert asyncio.run(sg.suggest(st, cfg, "g", None, "Lu", {}, runner=fake))["why"] == "daily cap"
    assert asyncio.run(sg.suggest(st, {"suggest": {"enabled": False}}, "g", None, "Lu", {}, runner=fake))["text"] == ""


def test_missing_command_is_reported_not_raised():
    text, why = asyncio.run(sg.run_model({"command": ["no-such-binary-xyz"]}, "hi"))
    assert text == "" and "not found" in why
