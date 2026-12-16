"""The Connections card says "Sign-in expired" only for the app whose sign-in ran out (12-16 evening:
review, moved to ChatGPT on paper, kept posting Claude's sign-in stop and turned the ChatGPT card red)."""
import time
import types
import threading

import scranton_routes_jobs as J

STOP = "I stopped: {} needs you to sign in again. Settings → Connections → Switch account."


def _run(monkeypatch, msgs, conns):
    store = types.SimpleNamespace(_lock=threading.Lock(), _messages=msgs)
    monkeypatch.setattr(J, "_app", lambda: types.SimpleNamespace(store=store))
    J._sign_in_stopped(conns, time.time())
    return {c["id"]: c["connected"] for c in conns}


def test_only_the_app_named_in_the_stop_turns_expired(monkeypatch):
    now = time.time()
    msgs = [{"sender": "review", "timestamp": now - 60, "text": STOP.format("Claude")},
            {"sender": "pm", "timestamp": now - 600, "text": "行 9 已核对"}]
    conns = [{"id": "codex", "connected": True, "teammates": ["pm", "review"]},
             {"id": "claude", "connected": True, "teammates": []}]
    assert _run(monkeypatch, msgs, conns) == {"codex": True, "claude": True}


def test_real_expiry_still_shows(monkeypatch):
    now = time.time()
    msgs = [{"sender": "pm", "timestamp": now - 900, "text": "ok"},
            {"sender": "pm", "timestamp": now - 60, "text": STOP.format("ChatGPT")}]
    conns = [{"id": "codex", "connected": True, "teammates": ["pm"]}]
    assert _run(monkeypatch, msgs, conns) == {"codex": "expired"}
