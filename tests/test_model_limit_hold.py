"""Lu, 11-26: a restart for a model change must not lose the job, and code that goes into a PR
waits for the quota instead of moving to a weaker model."""
import asyncio, json, time
import wrapper


def test_scrantons_own_notice_is_not_the_teammates_reply():
    at = time.time() - 30
    notice = {"sender": "visintern", "timestamp": at + 14, "metadata": {"auto": True},
              "text": "Gemini 4 Argon has used up its quota, but the plan still has room on other models"}
    assert not wrapper._replied_since([notice], "visintern", at)
    real = {"sender": "visintern", "timestamp": at + 20, "text": "两版在这里"}
    assert wrapper._replied_since([notice, real], "visintern", at)


def test_job_handed_just_before_the_limit_is_picked_up_again(tmp_path, monkeypatch):
    """The 11-25 13:11 case: asked at :06, limit notice at :20, restart. The request is handed back."""
    import io, urllib.request
    q = tmp_path / "visintern_queue.jsonl"
    (tmp_path / "run").mkdir()
    at = time.time() - 60
    (tmp_path / "run" / "visintern.work.json").write_text(json.dumps({"channel": "lu-portfolio", "thread": 24880, "at": at}))
    msgs = [{"sender": "pm", "text": "@visintern 探索｜行 88", "timestamp": at - 1},
            {"sender": "visintern", "timestamp": at + 14, "metadata": {"auto": True}, "text": "Gemini 4 Argon has used up its quota"}]
    monkeypatch.setattr(urllib.request, "urlopen", lambda req, timeout=5: io.BytesIO(json.dumps(msgs).encode()))
    wrapper._resume_unfinished(q, "visintern", 8300, lambda: "tok", delay=0)
    line = json.loads(q.read_text().strip())
    assert line["channel"] == "lu-portfolio" and line["thread"] == 24880


def test_every_notice_scranton_posts_for_a_teammate_is_marked():
    import re
    from pathlib import Path
    root = Path(__file__).parent.parent      # app.py and the route modules split out of it (12-04)
    src = "\n".join(f.read_text("utf-8") for f in [root / "app.py", *sorted(root.glob("scranton_routes_*.py"))])
    blocks = [src[m.start():src.index("\n    ", src.index(")\n", m.start()))] for m in re.finditer(r'(?:A\.)?store\.add\((?:inst\["name"\]|base), ', src)]
    assert len(blocks) >= 5
    for b in blocks:
        assert "_AUTO_NOTE" in b, b[:120]


class _Req:
    def __init__(self, body): self._b, self.headers = body, {"authorization": "Bearer t"}
    async def json(self): return self._b


def _setup(monkeypatch, tmp_path, hold):
    import app
    posted, restarted, overrides = [], [], []
    monkeypatch.setattr(app, "config", {"agents": {"gemdev": {"command": "agy", "model": "gemini-4-hydrogen-high"},
                                                   "scout": {"command": "agy", "model": "gemini-4-hydrogen-high"}},
                                        "team": {"model_limit": {"hold": hold}}, "server": {"data_dir": str(tmp_path)}})
    monkeypatch.setattr(app, "_MODEL_FB", tmp_path / "fb.json")
    class _Reg:
        def resolve_token(self, t): return {"name": app._who, "base": app._who}
    monkeypatch.setattr(app, "registry", _Reg())
    class _Store:
        def add(self, sender, text, **k): posted.append((sender, text, k))
    monkeypatch.setattr(app, "store", _Store())
    monkeypatch.setattr(app._sc_team, "load_overrides", lambda: {})
    monkeypatch.setattr(app._sc_team, "set_override", lambda *a, **k: overrides.append(a[:3]))
    monkeypatch.setattr(app, "_sc_resume_text", lambda n: ("lumin-sotry-telling", f"@{n} 你刚被重启，手上的活没有丢：接着做行 2「Lumi 动画超亮一帧」。", None))
    async def _r(n): restarted.append(n)
    async def _b(): pass
    monkeypatch.setattr(app, "_sc_restart_quiet", _r)
    monkeypatch.setattr(app, "broadcast_team_changed", _b)
    return app, posted, restarted, overrides


def _check(app, who, text="This model's limit is reached, switch to a different model. Resets in 3h47m"):
    app._who = who
    r = asyncio.run(app.scranton_limit_check(_Req({"problem": "model_limit", "text": text, "channel": "lumin-sotry-telling"})))
    return json.loads(r.body)


def test_pr_coder_waits_and_pm_is_told_once(monkeypatch, tmp_path):
    app, posted, restarted, overrides = _setup(monkeypatch, tmp_path, ["gemdev"])
    out = _check(app, "gemdev")
    assert out == {"action": "switched", "held": True}
    assert overrides == [] and restarted == []                     # no weaker model, no restart
    assert len(posted) == 1 and posted[0][0] == "Scranton"
    assert posted[0][1].startswith("@pm gemdev") and "行 2「Lumi 动画超亮一帧」" in posted[0][1]
    _check(app, "gemdev")
    assert len(posted) == 1                                         # said once
    # After the reset it is started again on the same model and gets its row back.
    back = asyncio.run(app._sc_model_back_once(now=time.time() + 5 * 3600))
    assert back == ["gemdev"] and overrides == []
    assert json.loads((tmp_path / "fb.json").read_text()) == {}


def test_other_gemini_teammates_still_move_down(monkeypatch, tmp_path):
    app, posted, restarted, overrides = _setup(monkeypatch, tmp_path, ["gemdev"])
    out = _check(app, "scout")
    assert out["action"] == "switched" and out["model"] == "gemini-4-carbon-medium"
    assert overrides == [("scout", "model", "gemini-4-carbon-medium")]
    assert posted[0][0] == "scout" and posted[0][2]["metadata"] == {"auto": True}


def test_whole_google_account_out_hands_rows_to_stand_ins(monkeypatch, tmp_path):
    """Lu, 12-10 (A): "Individual quota reached" is the account. No moving down a Gemini model:
    every Gemini teammate waits, its open rows go to its stand-in, the PM is told once."""
    import mcp_bridge, scranton_board
    app, posted, restarted, overrides = _setup(monkeypatch, tmp_path, ["gemdev"])
    app.config["agents"].update({"dev": {"command": "claude"}, "research": {"command": "claude"}})
    app.config["team"]["model_limit"]["stand_in"] = {"gemdev": "dev", "scout": "research"}
    monkeypatch.setattr(app, "room_settings", {"channels": ["general", "dm-pm", "ai-pet"]})
    board = scranton_board.Board(tmp_path / "board.json")
    board.upsert("ai-pet", "pm", ask="喂食动画", who="gemdev", state="doing")
    board.upsert("ai-pet", "pm", ask="竞品", who="scout", state="todo")
    board.upsert("ai-pet", "pm", ask="上线了", who="gemdev", state="live")
    monkeypatch.setattr(mcp_bridge, "BOARD", board)
    out = _check(app, "scout", "⚠ Individual quota reached. Please upgrade your subscription. Resets in 167h43m18s.")
    assert out == {"action": "switched", "held": True}
    assert overrides == [] and restarted == []
    rows = {r["ask"]: r for r in board.rows("ai-pet")}
    assert rows["喂食动画"]["who"] == "dev" and rows["竞品"]["who"] == "research"
    assert rows["上线了"]["who"] == "gemdev"                      # finished rows stay where they were
    to_room = [p for p in posted if p[2].get("channel") == "ai-pet"]
    to_pm = [p for p in posted if p[2].get("channel") == "dm-pm"]
    assert len(to_room) == 1 and "@dev" in to_room[0][1] and "@research" in to_room[0][1]
    assert len(to_pm) == 1 and "gemdev → dev" in to_pm[0][1] and "scout → research" in to_pm[0][1]
    fb = json.loads((tmp_path / "fb.json").read_text())
    assert fb["gemdev"]["account"] and fb["scout"]["stand_in"] == "research"
    # Another Gemini teammate reports the same thing: nothing new is said.
    _check(app, "gemdev", "Individual quota reached. Resets in 160h")
    assert len(posted) == 2
    # An @ to it now tells the sender who stands in.
    monkeypatch.setattr(mcp_bridge, "__file__", str(tmp_path / "x" / "mcp_bridge.py"))
    (tmp_path / "x" / "data").mkdir(parents=True)
    (tmp_path / "x" / "data" / "model_fallback.json").write_text(json.dumps(fb))
    assert "@dev instead" in mcp_bridge._account_out_hint("@gemdev 做行 3")
    assert mcp_bridge._account_out_hint("@dev 做行 3") == ""
    # After the reset both start again.
    back = asyncio.run(app._sc_model_back_once(now=time.time() + 8 * 86400))
    assert sorted(back) == ["gemdev", "scout"]


def test_a_wait_of_days_set_earlier_is_handed_over_too(monkeypatch, tmp_path):
    import mcp_bridge, scranton_board
    app, posted, restarted, overrides = _setup(monkeypatch, tmp_path, ["gemdev"])
    app.config["agents"]["dev"] = {"command": "claude"}
    app.config["team"]["model_limit"]["stand_in"] = {"gemdev": "dev"}
    monkeypatch.setattr(app, "room_settings", {"channels": ["general", "dm-pm"]})
    monkeypatch.setattr(mcp_bridge, "BOARD", scranton_board.Board(tmp_path / "board.json"))
    now = time.time()
    (tmp_path / "fb.json").write_text(json.dumps({"gemdev": {"from": "m", "to": "m", "held": True, "since": now, "until": now + 6 * 86400}}))
    asyncio.run(app._sc_model_back_once(now=now + 60))
    fb = json.loads((tmp_path / "fb.json").read_text())
    assert fb["gemdev"]["account"] and fb["gemdev"]["stand_in"] == "dev"
    assert any("gemdev → dev" in p[1] for p in posted)
    asyncio.run(app._sc_model_back_once(now=now + 120))
    assert sum("gemdev → dev" in p[1] for p in posted) == 1
