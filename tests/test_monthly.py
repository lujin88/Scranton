"""Monthly review (Lu, 12-03): returns, corrections and nudges per teammate, read from Scranton's messages."""
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import scranton_monthly as mo

TEAM = {n: {"label": n, "command": "claude"} for n in ("pm", "dev", "visual", "qa", "visualqa", "review", "legal")}
S, E = mo.month_bounds("2026-11")
T = S + 86400
PR = "https://github.com/lujin88/LuJin-Portfolio/pull/90"


def msgs():
    out, i = [], 0

    def add(sender, text, reply_to=None, t=T, channel="lu-portfolio"):
        nonlocal i
        i += 1
        out.append({"id": i, "sender": sender, "text": text, "reply_to": reply_to, "timestamp": t + i, "channel": channel})
        return i
    add("dev", f"@qa 请审 {PR}")
    add("qa", f"QA 要改 abc1234 {PR}")
    add("qa", f"QA 要改 abc1234 {PR}")                          # the same verdict twice counts once
    add("qa", f"QA 通过 def5678 {PR}")
    add("visualqa", f"视觉通过 def5678 {PR}")
    add("pm", "QA 要改 abc1234，dev 在改")                        # the PM relaying a verdict is not one
    add("visualqa", "@visual @pm 首版视觉要改：墙角出框")          # picture without a commit
    add("visualqa", "@visual 收到，不写视觉通过，等你交新图")       # talk about a verdict, not one
    hand_in = add("visual", "@pm 行 3 第二版好了，见图")
    card = add("pm", "@Lu 行 3：visual 交了第二版，A 用 B 再改", reply_to=hand_in)
    add("Lu", "@pm A：用这版", reply_to=card)                     # a decision
    add("Lu", "@pm 合", reply_to=card)                           # a merge
    add("Lu", "@pm 左边的透视又不对，重做", reply_to=card)          # correction about visual's work
    add("Lu", "@pm 进度怎么样了？", reply_to=card)                  # nudge
    add("Lu", "还不行：猫的手是歪的", reply_to=hand_in)             # Needs changes button
    add("Lu", "@dev 这个按钮太小了")                               # correction, named directly
    add("Lu", "@pm 下周的计划呢")                                  # about the PM itself
    add("qa", "QA 要改 0000000 something", t=E + 10)               # December: not this month
    return out


def test_counts_per_teammate():
    r = mo.build(msgs(), TEAM, "Lu", S, E)
    by = {x["name"]: x for x in r["teammates"]}
    assert by["dev"]["verdicts"] == {"QA要改": 1, "QA通过": 1, "视觉通过": 1}
    assert by["dev"]["reviewed"] == 3 and by["dev"]["returned"] == 1 and by["dev"]["return_pct"] == 33
    assert by["visual"]["verdicts"] == {"视觉看图要改": 1}
    assert by["visual"]["lu_about"] == 3 and by["visual"]["corrections"] == 2 and by["visual"]["nudges"] == 1
    assert by["dev"]["lu_about"] == 1 and by["dev"]["corrections"] == 1
    assert by["pm"]["lu_about"] == 1 and by["pm"]["corrections"] == 0
    assert r["you"]["decisions"] == {"choice": 1, "merge": 1, "feedback": 3, "nudge": 1, "other": 1}


def test_models_and_dollars_come_from_the_token_report_when_there_is_one():
    day = time.strftime("%Y-%m-%d", time.localtime(T))
    r = mo.build(msgs(), {**TEAM, "dev": {"label": "dev", "command": "claude", "model": "claude-sonnet-5-5"}}, "Lu", S, E,
                 {"dev": {day: {"claude-opus-5-5": [300, 1.5], "claude-sonnet-5-5": [100, 0.25]}}})
    dev = next(x for x in r["teammates"] if x["name"] == "dev")
    assert dev["models"] == [{"model": "claude-opus-5-5", "share": 75}, {"model": "claude-sonnet-5-5", "share": 25}]
    assert dev["usd"] == 1.75 and dev["model_from"] == "log"
    visual = next(x for x in r["teammates"] if x["name"] == "visual")
    assert visual["model_from"] == "setting" and visual["usd"] is None      # no log: no dollars made up


def test_summary_lines_name_only_what_stands_out():
    cur = {"teammates": [
        {"name": "visintern", "label": "视觉实习生", "reviewed": 38, "returned": 28, "return_pct": 74, "lu_about": 5,
         "correction_pct": 20, "models": [{"model": "gemini-4-carbon"}], "usd": None},
        {"name": "dev", "label": "开发", "reviewed": 50, "returned": 5, "return_pct": 10, "lu_about": 30,
         "correction_pct": 10, "models": [{"model": "claude-sonnet-5-5"}], "usd": 10.0}],
        "you": {"decisions": {"merge": 25}}}
    prev = {"teammates": [{"name": "dev", "reviewed": 40, "return_pct": 20, "models": [{"model": "claude-opus-5-5"}]}]}
    lines = mo.summary_lines(cur, prev)
    assert any("视觉实习生" in l and "74%" in l for l in lines)
    assert any("开发 换了模型" in l and "保留" in l for l in lines)
    assert any("25 次「合」" in l for l in lines)
    cur["teammates"][1]["nudges"] = 30
    assert any("你催了开发 30 次" in l for l in mo.summary_lines(cur, prev))
    assert not any(l.startswith("开发：") for l in lines)                   # 10% is not a problem
    assert mo.summary_lines({"teammates": [], "you": {}}) == []


def test_month_bounds():
    s, e = mo.month_bounds("2026-12")
    assert time.localtime(s).tm_mon == 12 and time.localtime(e).tm_year == 2027 and time.localtime(e).tm_mon == 1
    assert mo.previous_month("2027-01") == "2026-12" and mo.previous_month("2026-11") == "2026-10"


def test_list_runs_only_when_something_waits_on_lu(tmp_path, monkeypatch):
    import app
    import mcp_bridge
    from scranton_board import Board
    from store import MessageStore
    b = Board(tmp_path / "board.json")
    st = MessageStore(str(tmp_path / "log.jsonl"))
    monkeypatch.setattr(mcp_bridge, "BOARD", b)
    monkeypatch.setattr(app, "store", st)
    monkeypatch.setitem(app.room_settings, "username", "Lu")
    assert app._lu_has_waiting(0) is False
    st.add("pm", "进度正常", channel="general")
    assert app._lu_has_waiting(0) is False
    st.add("pm", "@Lu 选 A 还是 B", channel="general")
    assert app._lu_has_waiting(0) is True
    assert app._lu_has_waiting(time.time() + 5) is False                 # older than the last run
    b.upsert("general", "pm", ask="看图", state="waiting_lu")
    assert app._lu_has_waiting(time.time() + 5) is True


def test_schedule_migration_runs_once(tmp_path, monkeypatch):
    import app
    import schedules as sm
    cls = next(v for v in vars(sm).values() if isinstance(v, type) and hasattr(v, "set_fields"))
    sc = cls(str(tmp_path / "s.json"))
    a = sc.create("09:00 的清单：…", ["pm"], daily_at="09:00")
    low = sc.create("低优先级项目（…）今天攒下的", ["pm"], daily_at="18:00")
    plan = sc.create("今日计划：…", ["pm"], daily_at="09:30")
    monkeypatch.setattr(app, "schedules", sc)
    monkeypatch.setattr(app, "_save_settings", lambda: None)
    monkeypatch.setattr(app, "room_settings", {})
    app._sc_schedule_migrate()
    assert sc.get(a["id"])["only_if"] == "waiting_lu"
    assert sc.get(low["id"])["active"] is False                        # off, still there
    assert "only_if" not in sc.get(plan["id"]) and sc.get(plan["id"])["active"]
    sc.toggle(low["id"])                                               # Lu turns it back on
    app._sc_schedule_migrate()
    assert sc.get(low["id"])["active"] is True


def test_first_of_month_post_goes_out_once(tmp_path, monkeypatch):
    import asyncio
    import app
    import scranton_routes_monthly as rm
    from store import MessageStore
    st = MessageStore(str(tmp_path / "log.jsonl"))
    monkeypatch.setattr(app, "store", st)
    monkeypatch.setattr(app, "config", {"server": {"data_dir": str(tmp_path)}, "agents": {}})
    monkeypatch.setattr(rm, "_monthly_compute", lambda m: {"month": m, "lines": ["视觉实习生：…"], "you": {"decisions": {"merge": 3}}})
    first = time.struct_time((2027, 1, 1, 9, 5, 0, 4, 1, 0))
    monkeypatch.setattr(rm.time, "localtime", lambda *a: first)
    monkeypatch.setattr(rm.time, "strftime", lambda fmt, *a: "2027-01")
    asyncio.run(rm._sc_monthly_post_tick())
    asyncio.run(rm._sc_monthly_post_tick())
    posts = [m for m in st.get_recent(10) if "月度回顾" in m["text"]]
    assert len(posts) == 1 and posts[0]["text"].startswith("2026-12 月度回顾") and posts[0]["channel"] == "general"


def test_label_of_second_instance_uses_the_teammates_name(monkeypatch):
    import app
    monkeypatch.setattr(app, "config", {"agents": {"pm": {"label": "项目经理"}}})
    assert app._label_of("pm") == "项目经理" and app._label_of("pm-2") == "项目经理" and app._label_of("x") == "x"
