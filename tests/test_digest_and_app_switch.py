"""Lu, 11-29: asked twice a day outside the interview projects; and the app switch that left four
Gemini teammates starting Claude with a Gemini model."""
import json, time

import mcp_bridge as B


class _Store:
    def __init__(self, msgs=()): self.msgs = list(msgs)
    def get_recent(self, count=50, channel=None): return [m for m in self.msgs if m.get("channel") == channel][-count:]
    def get_by_id(self, i): return next((m for m in self.msgs if m.get("id") == i), None)


def _setup(monkeypatch, msgs=()):
    monkeypatch.setattr(B, "config", {"team": {"lead": "pm", "digest": {
        "times": ["09:00", "18:00"], "window_minutes": 45, "except_channels": ["lu-portfolio", "general"]}}})
    monkeypatch.setattr(B, "store", _Store(msgs))
    monkeypatch.setattr(B, "_owner_name", lambda: "Lu")


def _at(hhmm):
    lt = time.localtime()
    h, m = int(hhmm[:2]), int(hhmm[3:])
    return time.mktime((lt.tm_year, lt.tm_mon, lt.tm_mday, h, m, 0, 0, 0, -1))


def test_pm_is_held_between_the_two_lists(monkeypatch):
    _setup(monkeypatch)
    err = B._digest_hold("pm", "@Lu Gratula 行 11 要你选 A/B", "gratula", None, now=_at("14:10"))
    assert err.startswith("Not sent.") and "next: 18:00" in err and "急：" in err
    assert "next: 09:00" in B._digest_hold("pm", "@Lu 行 3", "gratula", None, now=_at("22:30"))
    assert B._digest_hold("pm", "@Lu 今天要你定的 3 件", "gratula", None, now=_at("18:20")) == ""     # inside the window
    assert B._digest_hold("pm", "@Lu 今天要你定的 3 件", "gratula", None, now=_at("09:00")) == ""
    assert B._digest_hold("pm", "@Lu 行 3", "gratula", None, now=_at("18:50")).startswith("Not sent.")  # window is over


def test_what_still_goes_through(monkeypatch):
    now = _at("14:10")
    _setup(monkeypatch, [{"id": 7, "sender": "Lu", "text": "这个颜色不对", "channel": "ai-pet", "timestamp": time.time() - 600},
                         {"id": 8, "sender": "Lu", "text": "？", "channel": "gratula", "timestamp": time.time() - 9000}])
    ok = lambda who, text, ch, rid=None: B._digest_hold(who, text, ch, rid, now=now) == ""
    assert ok("pm", "@Lu 行 12 合并卡", "lu-portfolio")                 # interview project
    assert ok("pm", "@Lu 今天的清单", "dm-pm")                           # where the list goes
    assert ok("pm", "@dev 照做｜行 3", "gratula")                        # not to her
    assert ok("pm", "@Lu 急：线上邀请链接打不开，今晚 20:00 有人要用", "gratula")
    assert ok("pm", "@Lu 回你上面那句", "ai-pet")                        # she is in the channel
    assert ok("pm", "@Lu 回 #8", "gratula", 8)                          # answering her message
    assert ok("Lu", "@pm @Lu 自己记一下", "gratula")
    err = B._digest_hold("visual", "@Lu Pip 第 4 版好了", "gratula", None, now=now)
    assert err.startswith("Not sent.") and "Send this to @pm instead" in err


def test_off_without_times(monkeypatch):
    _setup(monkeypatch)
    monkeypatch.setattr(B, "config", {"team": {"lead": "pm"}})
    assert B._digest_hold("pm", "@Lu 行 3", "gratula", None, now=_at("14:10")) == ""


def test_moved_to_another_app_does_not_keep_the_old_apps_model(tmp_path):
    """11-29 02:00: teammates.json said {"gemdev": {"command": "claude"}}; config.toml still said
    model = gemini-4-argon; the next start ran Claude with a Gemini model."""
    import config_loader, shutil
    from pathlib import Path
    root = Path(config_loader.__file__).parent
    for f in ("config.toml",):
        shutil.copy(root / f, tmp_path / f)
    (tmp_path / "roles").symlink_to(root / "roles")
    (tmp_path / "data").mkdir()
    (tmp_path / "data" / "teammates.json").write_text(json.dumps({
        "gemdev": {"command": "claude"}, "scout": {"command": "claude", "model": "claude-sonnet-5-5"},
        "motionintern": {"model": "gemini-4-neon"}}))
    cfg = config_loader.load_config(tmp_path)
    a = cfg["agents"]
    assert a["gemdev"]["command"] == "claude" and "model" not in a["gemdev"] and "effort" not in a["gemdev"]
    assert a["scout"]["model"] == "claude-sonnet-5-5"
    assert a["motionintern"]["command"] == "agy" and a["motionintern"]["model"] == "gemini-4-neon"   # same app: its own pick
    assert a["visintern"]["command"] == "agy" and a["visintern"]["model"].startswith("gemini")       # untouched


def test_moving_back_where_it_came_from_restores_the_first_home(monkeypatch):
    """11-28 00:13 the PM moved four Gemini teammates to Claude, 00:16 moved them "to Gemini"
    again: a second move that recorded Claude as home."""
    import asyncio, threading
    import app
    loop = asyncio.new_event_loop()
    threading.Thread(target=loop.run_forever, daemon=True).start()
    calls, posted = [], []

    class _St:
        moved = {"gemdev": {"provider": "gemini", "model": "gemini-4-neon", "effort": "high", "until": time.time() + 9e5}}
        def save(self): pass
    st = _St()

    class _S:
        def get_by_id(self, i): return {"id": 26620, "sender": "Lu", "text": "@pm 把他们恢复一下，改回 Gemini", "timestamp": time.time(), "channel": "dm-pm"}
        def add(self, sender, text, **k): posted.append((sender, text))
    async def _noop(*a, **k): pass
    monkeypatch.setattr(app, "_event_loop", loop)
    monkeypatch.setattr(app, "store", _S())
    monkeypatch.setattr(app, "config", {"agents": {"gemdev": {"command": "claude"}, "pm": {}}, "team": {}})
    monkeypatch.setattr(app, "room_settings", {"username": "Lu", "channels": ["general"]})
    monkeypatch.setattr(app, "_mentions_from", lambda: "pm")
    monkeypatch.setattr(app, "_sc_qa", lambda: st)
    monkeypatch.setattr(app, "_current_model", lambda b: ("claude", ""))
    monkeypatch.setattr(app._sc_quota, "provider_usage", lambda *a, **k: None)
    monkeypatch.setattr(app._sc_team, "set_override", lambda name, key, value, cfg: calls.append((name, key, value)))
    monkeypatch.setattr(app, "broadcast_team_changed", _noop)
    monkeypatch.setattr(app, "_sc_restart_quiet", _noop)
    try:
        out = app.sc_lead_move("pm", "gemdev", "gemini", 26620)
    finally:
        loop.call_soon_threadsafe(loop.stop)
    assert out.startswith("Done: gemdev is back on")
    assert calls == [("gemdev", "provider", "gemini"), ("gemdev", "model", "gemini-4-neon"), ("gemdev", "effort", "high")]
    assert "gemdev" not in st.moved and "换回原来的应用" in posted[0][1]
