"""Lessons routes: Lu's corrections become kept preferences per project.

Split out of app.py (12-04). The server's state lives in app and is set at startup, so it is read
from there at call time (A = app): tests that patch app.<name> still reach this code."""
from fastapi import APIRouter
from fastapi.requests import Request
from fastapi.responses import JSONResponse
import scranton_today as _sc_today_mod
import time

router = APIRouter()


def _app():
    import app
    return app


def _sc_lessons():
    import mcp_bridge
    return mcp_bridge.LESSONS


def _sc_lessons_tick(now: float | None = None) -> list[tuple[str, str]]:
    """Once a day per project, after 07:00: when she corrected the team at least twice there
    in the last week and at least one of those is new, ask one teammate to turn those into at most three preferences for her to keep."""
    A = _app()
    import scranton_lessons
    L, said = _sc_lessons(), A._sc_said()
    now = time.time() if now is None else now
    if L is None or said is None or time.localtime(now).tm_hour < 7:
        return []
    day = _sc_today_mod.day_of(now)
    agents = (A.config or {}).get("agents", {})
    handle = str((A.config or {}).get("team", {}).get("lessons_by", "") or "") or ("harness" if "harness" in agents else "pm")
    out = []
    for ch in A._project_channels():
        if ch.startswith("dm-") or ch in A._paused_channels() or not L.due(ch, day):
            continue
        L.mark_ran(ch, day)
        with said.lock:
            items = [dict(v) for v in said.items.values() if v.get("ch") == ch
                     and now - float(v.get("ts") or 0) < scranton_lessons.WINDOW_DAYS * 86400
                     and scranton_lessons.is_correction(str(v.get("text") or ""))]
        # Asked only when there is something new: corrections it was already asked about don't count again.
        fresh = [v for v in items if int(v["id"]) not in L.asked(ch)]
        if len(fresh) < scranton_lessons.MIN_CORRECTIONS:      # two new ones, not one new one beside thirty old
            continue
        items.sort(key=lambda v: v["ts"])
        L.set_batch(ch, [int(v["id"]) for v in items])
        L.mark_asked(ch, day)
        out.append((ch, scranton_lessons.request_text(ch, items, L.get(ch)["kept"], handle, L.dropped(ch))))
    return out


def _sc_catch_up(channel: str) -> dict:
    """接回: what happened since Lu last spoke here, and what waits for her. See scranton_catchup."""
    A = _app()
    import mcp_bridge, scranton_catchup as cu
    if channel not in A.room_settings.get("channels", ["general"]):
        return {"ok": False, "error": "no such channel"}
    now = time.time()
    if now - A._CATCHUP_AT.get(channel, 0) < cu.COOLDOWN:
        return {"ok": True, "state": "already asked"}
    owner = mcp_bridge._owner_name()
    msgs = A.store.get_recent(600, channel=channel)
    board = mcp_bridge.BOARD
    rows = [dict(r) for r in (board.rows(channel) if board is not None else [])]
    info = cu.gather(msgs, rows, owner, now)
    A._CATCHUP_AT[channel] = now
    if cu.nothing(info):
        A.store.add("Scranton", cu.quiet_text(info), channel=channel)
        return {"ok": True, "state": "nothing new"}
    agents = (A.config or {}).get("agents", {})
    to = channel[3:] if channel.startswith("dm-") and channel[3:] in agents else "pm"
    A.store.add("Scranton", cu.request_text(to, info), channel=channel)
    return {"ok": True, "state": "asked", "to": to, "messages": info["messages"], "for_her": len(info["for_her"])}


@router.post("/api/scranton/catch-up")
async def sc_catch_up(request: Request):
    try:
        body = await request.json()
    except Exception:
        body = {}
    out = _sc_catch_up(str((body or {}).get("channel") or "general"))
    return JSONResponse(out, status_code=200 if out.get("ok") else 400)


@router.post("/api/scranton/channel-groups")
async def sc_channel_groups(request: Request):
    """Her own headings in the sidebar: create, rename, delete, move a channel in or out, fold."""
    A = _app()
    import scranton_groups
    try:
        body = await request.json()
    except Exception:
        body = {}
    if not isinstance(body, dict):
        body = {}
    groups, err = scranton_groups.apply(A.room_settings.get("channel_groups"), list(A.room_settings.get("channels") or []),
                                        str(body.get("action") or ""), body)
    if err:
        return JSONResponse({"ok": False, "error": err, "groups": groups}, status_code=400)
    A.room_settings["channel_groups"] = groups
    A._save_settings()
    await A.broadcast_settings()
    return JSONResponse({"ok": True, "groups": groups})


@router.get("/api/scranton/lessons")
async def scranton_lessons_get(channel: str = ""):
    A = _app()
    L = _sc_lessons()
    if L is None:
        return JSONResponse({"kept": [], "pending": []})
    if channel:
        return JSONResponse({"channel": channel, **L.get(channel)})
    waiting = [{"channel": ch, "pending": len(L.get(ch)["pending"])} for ch in A.room_settings.get("channels", []) if L.get(ch)["pending"]]
    return JSONResponse({"waiting": waiting})


@router.post("/api/scranton/lessons")
async def scranton_lessons_post(request: Request):
    """keep / drop a proposed one, add one of her own, remove a kept one."""
    A = _app()
    L = _sc_lessons()
    body = await request.json()
    ch, action = str(body.get("channel") or ""), str(body.get("action") or "")
    if L is None or ch not in A.room_settings.get("channels", []):
        return JSONResponse({"error": "no such channel"}, status_code=404)
    if action in ("keep", "drop"):
        ok = L.decide(ch, int(body.get("id") or 0), action == "keep", text=str(body.get("text") or ""))
    elif action == "add":
        ok = bool(str(body.get("text") or "").strip()) and L.add(ch, str(body.get("text"))) is not None
    elif action == "remove":
        ok = L.remove(ch, int(body.get("id") or 0))
    elif action == "everywhere":
        ok = L.everywhere(ch, int(body.get("id") or 0), bool(body.get("on")))
    else:
        return JSONResponse({"error": "action is keep, drop, add, remove or everywhere"}, status_code=400)
    return JSONResponse({"ok": bool(ok), "channel": ch, **L.get(ch)})
