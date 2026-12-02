"""Lu, 12-01: one switch pauses the whole team so the plans are left for her own work. Nothing sent
to a teammate meanwhile is lost: it is handed over when she resumes."""
import asyncio
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


@pytest.fixture
def room(tmp_path, monkeypatch):
    import app
    import mcp_bridge
    from agents import AgentTrigger
    posted = []
    class _Store:
        def add(self, sender, text, **k): posted.append((sender, text, k))
    class _Reg:
        def is_registered(self, n): return True
    monkeypatch.setattr(app, "config", {"server": {"data_dir": str(tmp_path)}, "agents": {}})
    monkeypatch.setattr(app, "room_settings", {"channels": ["general"]})
    monkeypatch.setattr(app, "store", _Store())
    monkeypatch.setattr(app, "_save_settings", lambda: None)
    async def _b(): pass
    monkeypatch.setattr(app, "broadcast_status", _b)
    monkeypatch.setattr(mcp_bridge, "_owner_name", lambda: "Lu")
    ag = AgentTrigger(_Reg(), data_dir=str(tmp_path))
    ag.gate = app._team_pause_gate
    monkeypatch.setattr(app, "agents", ag)
    q = lambda n: [json.loads(x) for x in (tmp_path / f"{n}_queue.jsonl").read_text().splitlines()] if (tmp_path / f"{n}_queue.jsonl").exists() else []  # noqa: E731
    return app, ag, q, posted, tmp_path


def test_nobody_is_woken_while_paused_and_nothing_is_lost(room):
    app, ag, q, posted, tmp = room
    run = asyncio.run
    run(ag.trigger("dev", message="pm: @dev 做行 3", channel="lu-portfolio"))
    assert len(q("dev")) == 1                                   # not paused: delivered
    assert run(app._team_set_paused(True)) == {"paused": True, "held": 0}
    run(ag.trigger("dev", message="pm: @dev 做行 4", channel="lu-portfolio", thread=77))
    ag.trigger_sync("qa", message="dev: @qa 请审 #12", channel="lu-portfolio")
    ag.trigger_sync("qa", message="dev: @qa 请审 #12", channel="lu-portfolio")      # the same nudge twice
    assert len(q("dev")) == 1 and q("qa") == []
    assert app._team_held_count() == 3
    out = run(app._team_set_paused(False))
    assert out == {"paused": False, "handed": 2}                # the repeat is handed over once
    assert [e["text"] for e in q("dev")] == ["pm: @dev 做行 3", "pm: @dev 做行 4"] and q("dev")[1]["thread"] == 77
    assert len(q("qa")) == 1
    assert not (tmp / "held-while-paused.jsonl").exists()
    run(ag.trigger("dev", message="pm: @dev 行 5", channel="lu-portfolio"))
    assert len(q("dev")) == 3                                   # working again


def test_her_own_message_still_reaches_the_teammate(room):
    app, ag, q, posted, tmp = room
    asyncio.run(app._team_set_paused(True))
    asyncio.run(ag.trigger("dev", message="Lu: @dev 只改这一个字", channel="lu-portfolio"))
    assert len(q("dev")) == 1 and app._team_held_count() == 0


def test_says_so_once_and_resuming_twice_hands_nothing_twice(room):
    app, ag, q, posted, tmp = room
    run = asyncio.run
    run(app._team_set_paused(True)); run(app._team_set_paused(True))
    assert sum("paused" in t for _, t, _ in posted) == 1
    ag.trigger_sync("dev", message="pm: @dev x", channel="general")
    run(app._team_set_paused(False)); run(app._team_set_paused(False))
    assert len(q("dev")) == 1


def test_jobs_are_not_held(room):
    app, ag, q, posted, tmp = room
    asyncio.run(app._team_set_paused(True))
    asyncio.run(ag.trigger("dev", message="x", channel="general", job_id=5))
    assert len(q("dev")) == 1


def test_plan_windows_show_only_what_agent_monitor_read(tmp_path):
    import time
    import scranton_quota as q
    now = time.time()
    f = tmp_path / "usage.json"
    f.write_text(json.dumps({
        "claude": {"updatedAt": (now - 120) * 1000, "windows": [{"label": "Week", "usedPercent": 23, "resetsAt": now + 3600},
                                                               {"label": "5-hour", "usedPercent": 51, "resetsAt": now - 60}]},
        "cursor": {"updatedAt": (now - 5 * 3600) * 1000, "windows": [{"label": "Month", "usedPercent": 38}]},
        "gemini": {"updatedAt": 0, "windows": [{"label": "x", "usedPercent": 5}]},
        "junk": "not a dict"}))
    got = {(w["app"], w["label"]): w for w in q.plan_windows(str(f), now)}
    assert set(got) == {("claude", "Week"), ("claude", "5-hour"), ("cursor", "Month")}      # no reading: not listed
    assert got[("claude", "Week")]["stale"] is False and got[("claude", "Week")]["name"] == "Claude"
    assert got[("claude", "5-hour")]["stale"] is True          # it has reset since the reading
    assert got[("cursor", "Month")]["stale"] is True and got[("cursor", "Month")]["resets"] is None
    assert q.plan_windows(str(tmp_path / "missing.json")) == []


def test_visual_brief_goes_to_the_designer_of_that_project(monkeypatch):
    import app
    cfg = {"agents": {"visual": {}, "visual2": {}, "visintern": {}, "pm": {}},
           "team": {"low_priority": {"channels": ["ai-pet"]},
                    "visual_brief": {"default": "visual2", "low_priority": "visintern", "channels": {"lu-portfolio": "visual"}}}}
    monkeypatch.setattr(app, "config", cfg)
    assert app._visual_brief_to("lu-portfolio") == "visual"
    assert app._visual_brief_to("ai-pet") == "visintern"
    assert app._visual_brief_to("gratula") == "visual2"
    cfg["agents"].pop("visual2")                                   # a name that is not on the team is never filled in
    assert app._visual_brief_to("gratula") == "visual"
