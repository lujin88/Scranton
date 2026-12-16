"""Report, presence, board and attention routes.

Split out of app.py (12-04). The server's state lives in app and is set at startup, so it is read
from there at call time (A = app): tests that patch app.<name> still reach this code."""
from fastapi import APIRouter
from fastapi import File
from fastapi import UploadFile
from fastapi.requests import Request
from fastapi.responses import JSONResponse
import asyncio
import json
import re as _re
import scranton_apikeys as _sc_keys
import scranton_backup as _sc_backup
import scranton_grok as _sc_grok
import scranton_ops as _scranton_ops
import scranton_presence as _sc_presence
import scranton_report as _sc_report
import scranton_shortcuts as _sc_shortcuts
import scranton_today as _sc_today_mod
import scranton_team as _sc_team
import sys

router = APIRouter()


def _app():
    import app
    return app


@router.post("/api/scranton/report/settings")
async def scranton_report_settings(request: Request):
    b = await request.json()
    try:
        return JSONResponse(_sc_report.set_minutes_per_pr(b.get("minutes_per_pr")))
    except (ValueError, TypeError) as e:
        return JSONResponse({"ok": False, "error": str(e)}, status_code=400)


def _pm_channel() -> str:
    """Where the project manager plans the day: the daily-plan schedule's channel."""
    A = _app()
    for item in (A.config or {}).get("team", {}).get("schedules", []) or []:
        if item.get("id") == "daily-plan" and item.get("channel"):
            return str(item["channel"])
    return "general"


@router.post("/api/scranton/presence")
async def scranton_presence(request: Request):
    """The page pings this while Lu is looking. Back after 2+ hours: ask the PM for one list."""
    A = _app()
    away = _sc_presence.seen()
    # Lu, 11-17: ask her which projects today before anyone is @'d. The PM is told when she answers.
    kept = A._sc_today().carry_over()
    if kept is not None:
        A.store.add("Scranton", _sc_today_mod.kept_text(kept), channel=A.SC_DM)
    elif A._sc_today().need_ask():
        A._sc_today_ask()
        return JSONResponse({"ok": True, "asked_today": True})
    state = A._sc_today().chosen()
    if away and state and (state[0] or state[1]) and "pm" in ((A.config or {}).get("agents") or {}):
        owner = A.room_settings.get("username") or "Lu"
        only = "" if state[0] else "、".join(state[1])
        ch = state[1][0] if (state[1] and not state[1][0].startswith("dm-")) else _pm_channel()
        A.store.add("Scranton", _sc_presence.catch_up_text(owner, away, only), channel=ch)
        return JSONResponse({"ok": True, "caught_up": True})
    return JSONResponse({"ok": True})


def _grok_labels() -> dict:
    A = _app()
    labels = {n: str(a.get("label") or n) for n, a in ((A.config or {}).get("agents") or {}).items()}
    labels[_sc_grok.HANDLE] = _sc_grok.LABEL
    return labels


@router.post("/api/scranton/grok/say")
async def scranton_grok_say(request: Request):
    """Grok Bot posts as 幕僚长 (Grok). Only into an existing channel or an agent's DM."""
    A = _app()
    b = await request.json()
    channel = str(b.get("channel") or "").strip().lstrip("#").lower()
    text = str(b.get("text") or "").strip()
    if not text:
        return JSONResponse({"ok": False, "error": "nothing to send"}, status_code=400)
    if len(text) > _sc_grok.MAX_TEXT:
        return JSONResponse({"ok": False, "error": f"too long (max {_sc_grok.MAX_TEXT} characters)"}, status_code=400)
    if channel not in A.room_settings.get("channels", []):
        return JSONResponse({"ok": False, "error": f"no channel #{channel}. Channels: " + ", ".join(
            c for c in A.room_settings.get("channels", []) if not c.startswith("dm-"))}, status_code=400)
    reply_to = b.get("reply_to")
    try:
        reply_to = int(reply_to) if reply_to not in (None, "") else None
    except (TypeError, ValueError):
        reply_to = None
    if reply_to is not None and not A.store.get_by_id(reply_to):
        reply_to = None
    if _re.match(r"^(?:@\S+\s+)*/", text):
        # /continue, /clear, /roastreview… are yours: Grok relays words, it doesn't run commands.
        return JSONResponse({"ok": False, "error": "Grok can't send commands (text starting with /). Ask Lu."}, status_code=400)
    text = _grok_handles(text)
    # Grok talks to the project manager only (Lu, 2026-11-08): two people giving the team
    # orders would clash. @Lu is fine; any other teammate is refused.
    lead = _grok_lead()
    others = sorted({m.lower() for m in _re.findall(r"@([\w-]+)", text)}
                    & {h.lower() for h in ((A.config or {}).get("agents") or {})} - {lead})
    if others:
        return JSONResponse({"ok": False, "error": f"Grok only @s the project manager (@{_grok_labels().get(lead, lead)}). "
                             f"Not: {', '.join('@' + o for o in others)}. Ask the project manager to pass it on."}, status_code=400)
    msg = A.store.add(_sc_grok.HANDLE, text, channel=channel, reply_to=reply_to)
    return JSONResponse({"ok": True, "id": msg["id"]})


def _grok_lead() -> str:
    """The one teammate Grok may @: the project manager (handle pm, else the first agent whose label says so)."""
    A = _app()
    agents = (A.config or {}).get("agents") or {}
    if "pm" in agents:
        return "pm"
    for h, a in agents.items():
        if "项目经理" in str(a.get("label") or "") or "project manager" in str(a.get("label") or "").lower():
            return h
    return "pm"


def _grok_handles(text: str) -> str:
    """Grok writes @项目经理 like Lu does; turn labels into handles so they reach the agent."""
    A = _app()
    for h, a in ((A.config or {}).get("agents") or {}).items():
        lab = str(a.get("label") or "")
        if lab and f"@{lab}" in text:
            text = text.replace(f"@{lab}", f"@{h}")
    return text


@router.get("/api/scranton/grok/read")
async def scranton_grok_read(channel: str = "", since: int = -1, limit: int = 30, mentions: bool = False):
    """Recent messages as plain lines. mentions=1: what @s grok or the owner, in any channel."""
    A = _app()
    limit = max(1, min(int(limit), 200))
    owner = str(A.room_settings.get("username") or "Lu")
    msgs = [m for m in A.store.get_since(int(since)) if m.get("type", "chat") == "chat"]
    if channel:
        ch = channel.strip().lstrip("#").lower()
        msgs = [m for m in msgs if m.get("channel", "general") == ch]
    if mentions:
        tag = _re.compile(r"@(" + _re.escape(_sc_grok.HANDLE) + "|" + _re.escape(owner) + r")(?![\w-])", _re.I)
        msgs = [m for m in msgs if tag.search(str(m.get("text") or ""))]
    labels = _grok_labels()
    labels[owner.lower()] = owner
    lines = [_sc_grok.line(m, labels) for m in msgs[-limit:]]
    return JSONResponse({"ok": True, "last_id": msgs[-1]["id"] if msgs else int(since), "lines": lines})


@router.get("/api/scranton/grok/status")
async def scranton_grok_status():
    """Channels and who's working, so Grok knows where to post."""
    A = _app()
    agents_cfg = (A.config or {}).get("agents") or {}
    import mcp_bridge
    def _state(h):
        if any(mcp_bridge._activity.get(n) for n in list(mcp_bridge._activity) if n.split("-")[0] == h):
            return "working"
        return "online" if A.agents and A.agents.is_available(h) else "not running"
    team = {h: {"label": a.get("label", h), "state": _state(h), "doing": A._sc_doing.get(h, "")} for h, a in agents_cfg.items()}
    return JSONResponse({"ok": True, "owner": A.room_settings.get("username"),
                         "channels": [c for c in A.room_settings.get("channels", []) if not c.startswith("dm-")], "team": team})


@router.get("/api/scranton/shortcuts")
async def scranton_shortcuts_get():
    return JSONResponse(_sc_shortcuts.load())


@router.post("/api/scranton/shortcuts")
async def scranton_shortcuts_set(request: Request):
    try:
        return JSONResponse(_sc_shortcuts.save((await request.json()).get("items")))
    except ValueError as e:
        return JSONResponse({"ok": False, "error": str(e)}, status_code=400)


@router.get("/api/scranton/catchup")
async def scranton_catchup_get():
    return JSONResponse(_sc_presence.settings())


@router.post("/api/scranton/catchup")
async def scranton_catchup_set(request: Request):
    b = await request.json()
    return JSONResponse(_sc_presence.set_enabled(bool(b.get("enabled", True))))


@router.get("/api/scranton/backup")
async def scranton_backup_get():
    return JSONResponse(_sc_backup.settings())


@router.post("/api/scranton/backup")
async def scranton_backup_set(request: Request):
    b = await request.json()
    try:
        return JSONResponse(_sc_backup.set_settings(
            enabled=b.get("enabled") if "enabled" in b else None,
            folder=b.get("folder") if "folder" in b else None))
    except ValueError as e:
        return JSONResponse({"ok": False, "error": str(e)}, status_code=400)


@router.post("/api/scranton/backup/now")
async def scranton_backup_now():
    return JSONResponse(await asyncio.to_thread(_sc_backup.backup_now))


@router.get("/api/scranton/backup/export")
async def scranton_backup_export():
    from fastapi.responses import Response
    raw = await asyncio.to_thread(_sc_backup.export_bytes)
    name = _sc_backup.file_name()
    return Response(raw, media_type="application/zip",
                    headers={"Content-Disposition": f'attachment; filename="{name}"'})


@router.post("/api/scranton/backup/import")
async def scranton_backup_import(file: UploadFile = File(...)):
    raw = await file.read(512 * 1024 * 1024 + 1)
    if len(raw) > 512 * 1024 * 1024:
        return JSONResponse({"ok": False, "error": "This file is larger than 512 MB."}, status_code=400)
    try:
        result = await asyncio.to_thread(_sc_backup.stage_import, raw)
    except ValueError as e:
        return JSONResponse({"ok": False, "error": str(e)}, status_code=400)
    _scranton_ops._restart_server_soon()
    return JSONResponse(result)


@router.get("/api/scranton/quiet")
async def scranton_quiet_get():
    return JSONResponse(_sc_team.quiet_hours())


@router.post("/api/scranton/quiet")
async def scranton_quiet_set(request: Request):
    b = await request.json()
    try:
        return JSONResponse(_sc_team.set_quiet_hours(b.get("enabled", True), str(b.get("from", "")), str(b.get("to", ""))))
    except ValueError as e:
        return JSONResponse({"ok": False, "error": str(e)}, status_code=400)


@router.get("/api/scranton/models/new")
async def scranton_models_new():
    """New models an app offers since you last looked (for the 'new model' card)."""
    return JSONResponse(await asyncio.to_thread(_sc_team.new_models))


@router.post("/api/scranton/models/{provider}/seen")
async def scranton_models_seen(provider: str):
    try:
        await asyncio.to_thread(_sc_team.mark_models_seen, provider)
    except ValueError as e:
        return JSONResponse({"ok": False, "error": str(e)}, status_code=400)
    return JSONResponse({"ok": True})


@router.post("/api/scranton/connections/{provider}/default")
async def scranton_connection_default(provider: str, request: Request):
    """Default model for this app's agents (applies the next time each one starts)."""
    body = await request.json()
    try:
        r = _sc_team.set_provider_default(provider, str(body.get("model", "")))
    except ValueError as e:
        return JSONResponse({"ok": False, "error": str(e)}, status_code=400)
    await broadcast_team_changed()
    return JSONResponse(r)


@router.get("/api/scranton/teammate/{name}")
async def scranton_teammate(name: str):
    A = _app()
    recent = []
    for m in reversed(A.store.get_since(-1)):
        if str(m.get("sender", "")).lower() == name or str(m.get("sender", "")).lower().startswith(name + "-"):
            recent.append({k: m.get(k) for k in ("id", "text", "channel", "time", "timestamp")})
            if len(recent) >= 20:
                break
    p = _sc_team.profile(name, A.config, A.room_settings.get("channel_members") or {}, recent)
    if not p:
        return JSONResponse({"error": "not found"}, status_code=404)
    p["running"] = A.agents.is_available(name)
    p["on_api"] = _sc_keys.on_api(name)
    p["has_backup_key"] = bool(_sc_keys.get_key(_sc_keys.provider_of_command(((A.config or {}).get("agents", {}).get(name) or {}).get("command", ""))))
    return JSONResponse(p)


def _sc_tmux_session(name: str) -> str:
    """The terminal of the instance that's actually running: 'help', or 'help-2' when the
    registry gave it a numbered slot. Falls back to the plain name."""
    A = _app()
    try:
        live = [n for n, d in A.registry.get_all().items()
                if d.get("base") == name and d.get("state", "active") == "active"]
    except Exception:
        live = []
    # A wrapper's terminal keeps the name it started with, even if the registry later renamed
    # it (claude -> claude-1), so use the first candidate whose terminal really exists.
    import subprocess as _sp
    for cand in ([name] if name in live else []) + sorted(live) + [name]:
        try:
            if _sp.run(["tmux", "has-session", "-t", f"=agentchattr-{cand}"], capture_output=True, timeout=3).returncode == 0:
                return f"agentchattr-{cand}"
        except Exception:
            break
    try:
        out = _sp.run(["tmux", "ls", "-F", "#S"], capture_output=True, text=True, timeout=3).stdout.split()
        found = sorted(s for s in out if _re.fullmatch(rf"agentchattr-{_re.escape(name)}(-\d+)?", s))
        if found:
            return found[0]
    except Exception:
        pass
    return f"agentchattr-{name}"


@router.get("/api/scranton/teammate/{name}/screen")
async def scranton_teammate_screen(name: str):
    """What the agent's terminal shows right now (read-only), so Lu can see a stuck prompt."""
    A = _app()
    if name not in (A.config or {}).get("agents", {}):
        return JSONResponse({"error": "not found"}, status_code=404)
    import subprocess as _sp
    def grab():
        r = _sp.run(["tmux", "capture-pane", "-p", "-J", "-t", f"={_sc_tmux_session(name)}:", "-S", "-60"],
                    capture_output=True, text=True, timeout=5)
        return r.returncode, r.stdout
    try:
        code, out = await asyncio.to_thread(grab)
    except Exception:
        code, out = 1, ""
    if code != 0:
        return JSONResponse({"running": False, "text": ""})
    text = _re.sub(r"\x1b\[[0-9;?]*[A-Za-z]", "", out).rstrip()
    return JSONResponse({"running": True, "text": "\n".join(text.splitlines()[-60:])})


@router.post("/api/scranton/teammate/{name}/keys")
async def scranton_teammate_keys(name: str, request: Request):
    """Answer a prompt on the agent's screen: Enter, Esc, arrows, 1-9, y/n. Nothing else can be typed."""
    A = _app()
    if name not in (A.config or {}).get("agents", {}):
        return JSONResponse({"error": "not found"}, status_code=404)
    key = str((await request.json()).get("key", ""))
    allowed = {"Enter": "Enter", "Escape": "Escape", "Up": "Up", "Down": "Down", "Left": "Left", "Right": "Right", "Tab": "Tab",
               **{str(i): str(i) for i in range(1, 10)}, "y": "y", "n": "n"}
    if key not in allowed:
        return JSONResponse({"error": "not allowed"}, status_code=400)
    import subprocess as _sp
    target = f"={_sc_tmux_session(name)}:"
    # Raw bytes, not tmux key names: an app that turned on extended keys (Antigravity's agy) gets
    # tmux's "Enter" as an escape sequence and ignores it (Lu, 11-10: Enter did nothing).
    raw = {"Enter": "0d", "Escape": "1b", "Tab": "09", "Up": "1b 5b 41", "Down": "1b 5b 42",
           "Right": "1b 5b 43", "Left": "1b 5b 44"}
    cmd = ["tmux", "send-keys", "-t", target] + (["-H", *raw[key].split()] if key in raw else ["-l", allowed[key]])
    r = await asyncio.to_thread(_sp.run, cmd, capture_output=True, text=True, timeout=5)
    if r.returncode != 0:
        return JSONResponse({"error": (r.stderr or "couldn't reach the terminal").strip()[:200]}, status_code=502)
    return JSONResponse({"ok": True})


@router.post("/api/scranton/teammate/{name}/open-terminal")
async def scranton_teammate_open_terminal(name: str):
    """Open the agent's real terminal in macOS Terminal (Lu, 11-10: "做成真的可以用的"). Only on the Mac
    Scranton runs on; the command is fixed (tmux attach to that agent), nothing from the request is run."""
    A = _app()
    if name not in (A.config or {}).get("agents", {}):
        return JSONResponse({"error": "not found"}, status_code=404)
    import shutil as _sh
    import subprocess as _sp
    if sys.platform != "darwin" or not _sh.which("osascript"):
        return JSONResponse({"error": "Opening a terminal works on the Mac Scranton runs on."}, status_code=400)
    session = _sc_tmux_session(name)
    if not _re.fullmatch(r"[A-Za-z0-9_.-]+", session):
        return JSONResponse({"error": "unexpected terminal name"}, status_code=400)
    tmux = _sh.which("tmux") or "tmux"
    # quoted: zsh reads a bare "=name" as "the path of command name" (Lu, 11-10: "agentchattr-visintern not found")
    script = f'tell application "Terminal" to do script "{tmux} attach -t \\"={session}\\""\ntell application "Terminal" to activate'
    r = await asyncio.to_thread(_sp.run, ["osascript", "-e", script], capture_output=True, text=True, timeout=10)
    if r.returncode != 0:
        return JSONResponse({"error": (r.stderr or "Terminal didn't open").strip()[:200]}, status_code=500)
    return JSONResponse({"ok": True})


@router.post("/api/scranton/teammate/{name}")
async def scranton_teammate_update(name: str, request: Request):
    """Change model / permissions / autostart, or start / stop / restart."""
    A = _app()
    body = await request.json()
    action = str(body.get("action", ""))
    try:
        if action == "set":
            entry = _sc_team.set_override(name, str(body.get("key", "")), body.get("value"), A.config)
            await broadcast_team_changed()
            return JSONResponse({"ok": True, "saved": entry, "restart_needed": A.agents.is_available(name)})
        if action == "plan":   # back to its plan from the backup API key
            _sc_keys.end_api(name)
            action = "restart"
        if action in ("stop", "restart"):
            await asyncio.to_thread(_sc_team.stop, name, A.config, _scranton_ops.RUN_DIR)
            # Free the name now, so the restarted agent comes back as itself (not "pm-2").
            _scranton_ops._starting.pop(name, None)
            import mcp_bridge
            for inst in [n for n, i in list(A.registry._instances.items()) if n == name or i.base == name]:
                if A.registry.deregister(inst):
                    mcp_bridge.purge_identity(inst)
                    A.registry.clean_renames_for(inst)
        if action in ("start", "restart"):
            A._sc_mark_fresh(name)
            res = await asyncio.to_thread(_scranton_ops.ensure_running, [name], A.config)
            if name in res.get("failed", {}):
                return JSONResponse({"ok": False, "error": res["failed"][name]})
            if action == "restart":
                asyncio.get_running_loop().create_task(A._sc_resume_soon(name))
        if action not in ("start", "stop", "restart"):
            return JSONResponse({"ok": False, "error": "unknown action"}, status_code=400)
        return JSONResponse({"ok": True})
    except ValueError as e:
        return JSONResponse({"ok": False, "error": str(e)}, status_code=400)


@router.get("/api/scranton/agents/library")
async def scranton_agent_library():
    A = _app()
    return JSONResponse(_sc_team.library(A.config))


@router.get("/api/scranton/agents/new")
async def scranton_agent_new_options():
    A = _app()
    return JSONResponse({"folders": _sc_team.project_folders(A.config), "avatars": _sc_team.avatars(),
                         "models": {p: _sc_team.models_for(p) for p in ("claude", "codex", "cursor")},
                         "channels": [c for c in A.room_settings.get("channels", []) if not c.startswith("dm-")]})


@router.post("/api/scranton/agents")
async def scranton_agents_change(request: Request):
    A = _app()
    body = await request.json()
    action = str(body.get("action", ""))
    try:
        if action == "add":
            a = _sc_team.add_agent(body, A.config)
            A.registry.seed({a["handle"]: A.config["agents"][a["handle"]]})
            A._on_registry_change()
            chans = [c for c in (body.get("channels") or []) if c in A.room_settings.get("channels", [])]
            for c in chans:
                A._add_members(c, [a["handle"]])
            A._save_settings()
            await A.broadcast_settings()
            await broadcast_team_changed()
            res = await asyncio.to_thread(_scranton_ops.ensure_running, [a["handle"]], A.config)
            return JSONResponse({"ok": True, "agent": a, "start": res})
        if action == "restore":
            name = str(body.get("name", ""))
            await asyncio.to_thread(_sc_team.restore_agent, name, A.config)
            A.registry.seed({name: A.config["agents"][name]})
            A._on_registry_change()
            await A.broadcast_settings()
            await broadcast_team_changed()
            return JSONResponse({"ok": True})
        if action == "delete":
            name = str(body.get("name", ""))
            await asyncio.to_thread(_sc_team.delete_agent, name, A.config, _scranton_ops.RUN_DIR)
            for ch, ns in (A.room_settings.get("channel_members") or {}).items():
                if name in ns:
                    ns.remove(name)
            A._save_settings()
            A._on_registry_change()
            await A.broadcast_settings()
            await broadcast_team_changed()
            return JSONResponse({"ok": True})
    except ValueError as e:
        return JSONResponse({"ok": False, "error": str(e)}, status_code=400)
    return JSONResponse({"ok": False, "error": "unknown action"}, status_code=400)


async def broadcast_team_changed():
    A = _app()
    data = json.dumps({"type": "scranton_team_changed"})
    for c in list(A.ws_clients):
        try:
            await c.send_text(data)
        except Exception:
            pass


@router.get("/api/scranton/search")
async def scranton_search(q: str = "", limit: int = 30):
    """Search message text and sender across all channels, newest first."""
    A = _app()
    needle = (q or "").strip().lower()[:200]
    if not needle:
        return JSONResponse([])
    limit = max(1, min(int(limit or 30), 100))
    hits = []
    for m in reversed(A.store.get_since(-1)):
        if m.get("sender") == "system" or m.get("type") == "system":
            continue
        if needle in str(m.get("text", "")).lower() or needle in str(m.get("sender", "")).lower():
            hits.append({k: m.get(k) for k in ("id", "sender", "text", "channel", "time", "timestamp", "reply_to")})
            if len(hits) >= limit:
                break
    return JSONResponse(hits)


@router.get("/api/roles")
async def get_roles():
    """Get all agent roles."""
    import mcp_bridge
    return mcp_bridge.get_all_roles()


@router.post("/api/roles/{agent_name}")
async def set_agent_role(agent_name: str, request: Request):
    """Set or clear an agent's role."""
    A = _app()
    import mcp_bridge
    try:
        body = await request.json()
    except Exception:
        return JSONResponse({"error": "invalid json"}, status_code=400)
    role = body.get("role", "").strip()
    mcp_bridge.set_role(agent_name, role)
    await A.broadcast_status()
    return JSONResponse({"ok": True, "role": role})
