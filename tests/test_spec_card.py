"""定稿卡 (Lu, 12-11, A): written after Lu approves, read before the next version."""
import scranton_spec as sp


def test_write_read_replace_and_history(tmp_path, monkeypatch):
    monkeypatch.setattr(sp, "ROOT", tmp_path)
    assert sp.write("ai-pet", "pm", "")[1]
    assert sp.write("ai-pet", "pm", "\n".join(f"line {i}" for i in range(9)))[1]
    text, err = sp.write("ai-pet", "pm", "- 主色 #1F6FEB\n2. 小猫：圆脸、左耳一块橙斑\n· 16:9，主体在左三分之一", row="12")
    assert not err and "行 12" in text
    assert sp.lines("ai-pet") == ["主色 #1F6FEB", "小猫：圆脸、左耳一块橙斑", "16:9，主体在左三分之一"]
    sp.write("ai-pet", "pm", "主色 #0B5FFF")
    assert sp.lines("ai-pet") == ["主色 #0B5FFF"]
    assert "#1F6FEB" in (tmp_path / "ai-pet.history.md").read_text()


def test_delivery_hint(tmp_path, monkeypatch):
    monkeypatch.setattr(sp, "ROOT", tmp_path)
    assert sp.delivery_hint("visual", "ai-pet", "v3 在这", image_path="/x/a.png") == ""   # no card yet
    sp.write("ai-pet", "pm", "主色 #1F6FEB\n小猫圆脸")
    assert "定稿卡 (2 lines" in sp.delivery_hint("visual", "ai-pet", "v3 在这", image_path="/x/a.png")
    assert "定稿卡" in sp.delivery_hint("motion-2", "ai-pet", "v3", file_path="/x/v3.mp4")
    assert sp.delivery_hint("visual", "ai-pet", "v3：卡上 1、2 条都保留，只改了背景", image_path="/x/a.png") == ""
    assert sp.delivery_hint("visual", "ai-pet", "看了一下", file_path="") == ""             # no media
    assert sp.delivery_hint("dev", "ai-pet", "截图", image_path="/x/a.png") == ""           # not a maker
    assert sp.delivery_hint("visual", "general", "v3", image_path="/x/a.png") == ""         # other channel


def test_only_pm_writes_and_pm_is_asked_after_lu_approves(tmp_path, monkeypatch):
    import mcp_bridge, app
    monkeypatch.setattr(sp, "ROOT", tmp_path)
    monkeypatch.setattr(mcp_bridge, "_resolve_tool_identity", lambda s, ctx, **k: (s, None))
    assert "Only @pm" in mcp_bridge.spec_card("visual", "ai-pet", "主色 红")
    assert "Saved" in mcp_bridge.spec_card("pm", "ai-pet", "主色 红", "3")
    assert "主色 红" in mcp_bridge.spec_card("visual", "ai-pet")
    assert "No 定稿卡" in mcp_bridge.spec_card("visual", "gratula")
    posted = []

    class _Store:
        def add(self, sender, text, **k): posted.append((sender, text, k))
    monkeypatch.setattr(app, "store", _Store())
    app._sc_spec_ask({"by": "visual", "channel": "ai-pet", "row": 3, "target": 10, "approval": 11})
    app._sc_spec_ask({"by": "dev", "channel": "ai-pet", "row": 4, "target": 12, "approval": 13})
    assert len(posted) == 1 and posted[0][1].startswith("@pm Lu 认可了 visual 的 行 3") and "替换现在那张" in posted[0][1]
    assert posted[0][2] == {"channel": "ai-pet", "reply_to": 11}


def test_motion_tune_line_goes_on_the_card(tmp_path, monkeypatch):
    import asyncio, json, app

    class _R:
        def __init__(self, b): self._b = b
        async def json(self): return self._b
    monkeypatch.setattr(sp, "ROOT", tmp_path)
    monkeypatch.setattr(app, "room_settings", {"channels": ["ai-pet"], "username": "Lu"})
    call = lambda b: json.loads(asyncio.run(app.scranton_spec_line(_R(b))).body)
    sp.write("ai-pet", "pm", "主色 #1F6FEB")
    assert call({"channel": "ai-pet", "row": "4", "line": "动效：淡入，时长 600ms"})["lines"] == 2
    assert call({"channel": "ai-pet", "row": "4", "line": "动效：淡入，时长 400ms"})["lines"] == 2   # same row: replaced
    assert sp.lines("ai-pet") == ["主色 #1F6FEB", "行 4 动效：淡入，时长 400ms"]
    assert not call({"channel": "nope", "line": "动效：x"})["ok"]
    assert not call({"channel": "ai-pet", "line": "主色 红"})["ok"]


def test_monthly_skill_checkup_is_scheduled_once(monkeypatch):
    import app
    made = []

    class _S:
        def create(self, prompt, targets, **k): made.append((prompt, targets, k)); return {"id": "x"}
        def set_fields(self, i, **f): made.append(("set", i, f))
    monkeypatch.setattr(app, "schedules", _S())
    monkeypatch.setattr(app, "config", {"agents": {"harness": {}}})
    monkeypatch.setattr(app, "room_settings", {})
    monkeypatch.setattr(app, "_save_settings", lambda: None)
    app._sc_schedule_skills_checkup()
    app._sc_schedule_skills_checkup()
    assert len(made) == 2 and made[0][1] == ["harness"] and made[0][2]["channel"] == "dm-harness"
    assert made[1] == ("set", "x", {"only_if": "first_of_month"})
    assert "不改任何 skill" in made[0][0]
