"""Lu, 11-30: each teammate has a backup model for when its own runs out; the Report shows use
per model with what it would cost at API list prices."""
import json
import sys
import tempfile
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import scranton_prices as pr
import scranton_tokens as tk


def test_price_only_for_models_on_the_list():
    assert pr.known("claude-opus-5-5") == "claude-opus-5-5"
    assert pr.known("claude-sonnet-5-5-20260928") == "claude-sonnet-5-5"
    assert pr.known("claude-opus-5-5[1m]") == "claude-opus-5-5"
    assert pr.known("claude-opus-5-9") is None          # not "claude-opus-5" with something after it
    assert pr.known("gemini-4-neon") is None
    assert pr.known("") is None
    assert pr.cost("gemini-4-neon", 1000, 0, 0) is None


def test_cost_adds_up():
    # Opus 5.5: $4 in, $0.20 cache read, $20 out, $5 / $8 cache writes, per million
    c = pr.cost("claude-opus-5-5", fresh=1_000_000, cached=1_000_000, out=1_000_000, write5=400_000, write1h=100_000)
    assert c == pytest.approx(0.5 * 4 + 0.2 + 20 + 0.4 * 5 + 0.1 * 8)
    # GPT-6 Astra: $10 / $1 / $50
    assert pr.cost("gpt-6-astra", 1_000_000, 2_000_000, 100_000) == pytest.approx(10 + 2 + 5)
    # Haiku 5.5 pays the higher row once the prompt is over 100,000 tokens
    assert pr.cost("claude-haiku-5-5", 50_000, 0, 0) == pytest.approx(0.005)
    assert pr.cost("claude-haiku-5-5", 150_000, 0, 0) == pytest.approx(0.075)


def test_report_splits_by_model_and_prices_it():
    now = time.time()
    iso = lambda t: time.strftime("%Y-%m-%dT%H:%M:%S.000Z", time.gmtime(t))  # noqa: E731
    with tempfile.TemporaryDirectory() as d:
        home = Path(d)
        cl = home / ".claude" / "projects" / "x"; cl.mkdir(parents=True)
        mk = lambda i, model, t: {"type": "assistant", "timestamp": iso(now - t), "requestId": f"r{i}", "message": {  # noqa: E731
            "id": f"m{i}", "model": model, "content": [{"type": "tool_use", "input": {"sender": "pm"}}],
            "usage": {"input_tokens": 1000, "cache_creation_input_tokens": 0, "cache_read_input_tokens": 1_000_000, "output_tokens": 10_000}}}
        (cl / "s.jsonl").write_text("\n".join(json.dumps(x) for x in (mk(1, "claude-opus-5-5", 50), mk(2, "claude-sonnet-5-5", 40), mk(3, "<synthetic>", 30))))
        cx = home / ".codex" / "sessions" / "2026"; cx.mkdir(parents=True)
        rows = [{"timestamp": iso(now - 45), "type": "turn_context", "payload": {"cwd": "/x", "model": "gpt-6-astra"}},
                {"timestamp": iso(now - 40), "type": "response_item", "payload": {"type": "function_call", "arguments": json.dumps({"sender": "visual"})}},
                {"timestamp": iso(now - 30), "type": "event_msg", "payload": {"type": "token_count", "info": {
                    "last_token_usage": {"input_tokens": 1_100_000, "cached_input_tokens": 1_000_000, "output_tokens": 10_000}}}}]
        (cx / "rollout-a.jsonl").write_text("\n".join(json.dumps(x) for x in rows))
        team = {"pm": {"command": "claude"}, "visual": {"command": "codex"}, "web": {"command": "agent"}, "gemdev": {"command": "agy"}}
        tk._cache.clear(); tk._files_seen.clear()
        r = tk.build([], team, "Lu", 7, home=home)
    by = {m["model"]: m for m in r["by_model"]}
    assert by["claude-opus-5-5"]["usd"] == pytest.approx(0.004 + 0.2 + 0.2, abs=0.01)
    assert by["claude-sonnet-5-5"]["usd"] == pytest.approx(0.002 + 0.1 + 0.1, abs=0.01)
    assert by["gpt-6-astra"]["usd"] == pytest.approx(1.0 + 1.0 + 0.5, abs=0.01)
    assert by[""]["priced"] is False and "usd" not in by[""]       # a reply with no real model: no price made up
    assert r["usd"] == pytest.approx(by["claude-opus-5-5"]["usd"] + by["claude-sonnet-5-5"]["usd"] + by["gpt-6-astra"]["usd"], abs=0.01)
    assert r["unpriced_tokens"] == 1000 + 1_000_000 + 10_000
    pm = next(a for a in r["agents"] if a["agent"] == "pm")
    assert {m["model"] for m in pm["models"]} == {"claude-opus-5-5", "claude-sonnet-5-5", ""}
    assert r["not_counted"] == ["gemdev", "web"]                    # Gemini is not counted either, and says so


# ------------------------------------------------------------------ backup model
@pytest.fixture
def room(tmp_path, monkeypatch):
    import app
    import scranton_team as team
    monkeypatch.setattr(team, "OVERRIDES", tmp_path / "teammates.json")
    monkeypatch.setattr(app, "_MODEL_FB", tmp_path / "model_fallback.json")
    cfg = {"agents": {"dev": {"command": "claude", "model": "claude-opus-5-5"},
                      "gemdev": {"command": "agy", "model": "gemini-4-neon"}},
           "team": {"model_limit": {"hold": ["gemdev"]}}}
    monkeypatch.setattr(app, "config", cfg)
    return app, team, cfg


def test_backup_model_is_saved_checked_and_dropped_with_the_app(room):
    app, team, cfg = room
    team.set_override("dev", "backup_model", "claude-sonnet-5-5", cfg)
    assert cfg["agents"]["dev"]["backup_model"] == "claude-sonnet-5-5"
    with pytest.raises(ValueError):
        team.set_override("dev", "backup_model", "rm -rf /", cfg)
    team.set_override("dev", "provider", "codex", cfg)              # another app: its model names differ
    assert "backup_model" not in cfg["agents"]["dev"]


def test_backup_is_used_once_then_the_chain_is_over(room):
    app, team, cfg = room
    assert app._backup_model("dev", "claude-opus-5-5") is None      # none picked
    team.set_override("dev", "backup_model", "claude-sonnet-5-5", cfg)
    assert app._backup_model("dev", "claude-opus-5-5") == "claude-sonnet-5-5"
    assert app._backup_model("dev", "claude-sonnet-5-5") is None    # the backup itself ran out
    # already standing in on some other model: no second hop
    app._model_fb_save({"dev": {"from": "claude-opus-5-5", "to": "claude-haiku-5-5", "until": time.time() + 999}})
    assert app._backup_model("dev", "claude-haiku-5-5") is None


# ------------------------------------------------------------------ the limit check itself
class _Req:
    def __init__(self, body): self._b, self.headers = body, {"authorization": "Bearer t"}
    async def json(self): return self._b


def _limit_room(monkeypatch, tmp_path, agents, hold=()):
    import app
    posted, restarted, overrides = [], [], []
    monkeypatch.setattr(app, "config", {"agents": agents, "team": {"model_limit": {"hold": list(hold)}},
                                        "server": {"data_dir": str(tmp_path)}})
    monkeypatch.setattr(app, "_MODEL_FB", tmp_path / "fb.json")
    class _Reg:
        def resolve_token(self, t): return {"name": app._who, "base": app._who}
    monkeypatch.setattr(app, "registry", _Reg())
    class _Store:
        def add(self, sender, text, **k): posted.append((sender, text, k))
    monkeypatch.setattr(app, "store", _Store())
    monkeypatch.setattr(app._sc_team, "load_overrides", lambda: {})
    monkeypatch.setattr(app._sc_team, "set_override", lambda *a, **k: overrides.append(a[:3]))
    async def _r(n): restarted.append(n)
    async def _b(): pass
    monkeypatch.setattr(app, "_sc_restart_quiet", _r)
    monkeypatch.setattr(app, "broadcast_team_changed", _b)
    moved = []
    async def _move(*a, **k):
        moved.append(a)
        return True
    monkeypatch.setattr(app, "_sc_qa_move_if_planned", _move)
    monkeypatch.setattr(app._sc_quota, "provider_usage", lambda *a, **k: {"pct": 100, "label": "week", "resets": None})
    return app, posted, restarted, overrides, moved


def _hit(app, who, problem="limit"):
    import asyncio
    app._who = who
    r = asyncio.run(app.scranton_limit_check(_Req({"problem": problem, "text": "limit reached", "channel": "c"})))
    return json.loads(r.body)


def test_claude_teammate_moves_to_its_backup_model_and_stays_on_its_app(monkeypatch, tmp_path):
    app, posted, restarted, overrides, moved = _limit_room(monkeypatch, tmp_path, {
        "dev": {"command": "claude", "model": "claude-opus-5-5", "backup_model": "claude-sonnet-5-5"}})
    class _QA:
        approved = {"claude": {"mode": "move"}}                     # she once said: move to another app at the limit
    monkeypatch.setattr(app, "_sc_qa", lambda: _QA())
    got = _hit(app, "dev")
    assert got == {"action": "switched", "model": "claude-sonnet-5-5"}
    assert overrides == [("dev", "model", "claude-sonnet-5-5")] and restarted == ["dev"]
    assert moved == []                                              # no app move
    fb = json.loads((tmp_path / "fb.json").read_text())
    assert fb["dev"]["from"] == "claude-opus-5-5" and fb["dev"]["to"] == "claude-sonnet-5-5"


def test_without_a_backup_nothing_changes_for_claude(monkeypatch, tmp_path):
    app, posted, restarted, overrides, moved = _limit_room(monkeypatch, tmp_path, {
        "dev": {"command": "claude", "model": "claude-opus-5-5"}})
    class _QA:
        approved = {}
        def api_ok(self, p): return False
    monkeypatch.setattr(app, "_sc_qa", lambda: _QA())
    assert _hit(app, "dev")["action"] == "report"
    assert overrides == [] and restarted == []


def test_her_backup_pick_beats_the_hold(monkeypatch, tmp_path):
    app, posted, restarted, overrides, moved = _limit_room(monkeypatch, tmp_path, {
        "gemdev": {"command": "agy", "model": "gemini-4-neon", "backup_model": "gemini-4-argon"}}, hold=["gemdev"])
    got = _hit(app, "gemdev", "model_limit")
    assert got == {"action": "switched", "model": "gemini-4-argon"}
    assert overrides == [("gemdev", "model", "gemini-4-argon")]


def test_second_hop_still_goes_back_to_the_first_model(monkeypatch, tmp_path):
    app, posted, restarted, overrides, moved = _limit_room(monkeypatch, tmp_path, {
        "scout": {"command": "agy", "model": "gemini-4-neon", "backup_model": "gemini-4-argon"}})
    _hit(app, "scout", "model_limit")
    app.config["agents"]["scout"]["model"] = "gemini-4-argon"       # what the override would have done
    monkeypatch.setattr(app, "_current_model", lambda b: ("gemini", app.config["agents"][b]["model"]))
    got = _hit(app, "scout", "model_limit")                         # Argon is out too: the built-in step to Flash
    assert got["model"] == "gemini-3.8-flash"
    fb = json.loads((tmp_path / "fb.json").read_text())
    assert fb["scout"]["from"] == "gemini-4-neon"                   # not Argon


def test_hold_after_backup_still_goes_back_to_the_first_model(monkeypatch, tmp_path):
    """gemdev is on [team.model_limit] hold. Backup beats hold once; Argon then running out used
    to overwrite `from` with Argon, so the reset left it on the backup forever."""
    import asyncio
    app, posted, restarted, overrides, moved = _limit_room(monkeypatch, tmp_path, {
        "gemdev": {"command": "agy", "model": "gemini-4-neon", "backup_model": "gemini-4-argon"}}, hold=["gemdev"])
    assert _hit(app, "gemdev", "model_limit") == {"action": "switched", "model": "gemini-4-argon"}
    app.config["agents"]["gemdev"]["model"] = "gemini-4-argon"
    monkeypatch.setattr(app, "_current_model", lambda b: ("gemini", app.config["agents"][b]["model"]))
    got = _hit(app, "gemdev", "model_limit")
    assert got == {"action": "switched", "held": True}
    fb = json.loads((tmp_path / "fb.json").read_text())
    assert fb["gemdev"]["from"] == "gemini-4-neon" and fb["gemdev"]["to"] == "gemini-4-argon" and fb["gemdev"]["held"]
    back = asyncio.run(app._sc_model_back_once(now=time.time() + 6 * 3600))
    assert back == ["gemdev"]
    assert ("gemdev", "model", "gemini-4-neon") in overrides
    assert json.loads((tmp_path / "fb.json").read_text()) == {}
