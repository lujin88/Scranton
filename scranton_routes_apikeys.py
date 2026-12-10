"""Backup API key routes (Lu, 11-10).

Split out of app.py (12-04). The server's state lives in app and is set at startup, so it is read
from there at call time (A = app): tests that patch app.<name> still reach this code."""
from fastapi import APIRouter
from fastapi.requests import Request
from fastapi.responses import JSONResponse
import asyncio
import scranton_apikeys as _sc_keys
import scranton_image as _sc_image
import scranton_ops as _scranton_ops
import scranton_quota as _sc_quota
import scranton_team as _sc_team
import time

router = APIRouter()


def _app():
    import app
    return app


# ---------------------------------------------------------------- backup API keys (Lu, 11-10)
def _api_backup_on() -> bool:
    """Lu's switch (11-11): keys stay saved, but nobody moves to one while it's off (the default)."""
    A = _app()
    return bool(A.room_settings.get("api_backup_enabled", False))


def _api_allowed(provider: str) -> bool:
    """The switch, or Lu picked "API first" for this plan when it reached 98% (until it resets)."""
    A = _app()
    return _api_backup_on() or A._sc_qa().api_ok(provider)


@router.get("/api/scranton/api-keys")
async def scranton_api_keys_get():
    return JSONResponse({"keys": _sc_keys.summary(), "on_api": _sc_keys.all_on_api(), "enabled": _api_backup_on()})


@router.post("/api/scranton/api-keys")
async def scranton_api_keys_set(request: Request):
    A = _app()
    body = await request.json()
    if "enabled" in body and "provider" not in body:
        A.room_settings["api_backup_enabled"] = bool(body.get("enabled"))
        A._save_settings()
        if not _api_backup_on():
            await A._sc_api_heal()
        return JSONResponse({"ok": True, "enabled": _api_backup_on(), "keys": _sc_keys.summary(), "on_api": _sc_keys.all_on_api()})
    err = _sc_keys.set_key(str(body.get("provider", "")), str(body.get("key", "")))
    if err:
        return JSONResponse({"ok": False, "error": err}, status_code=400)
    return JSONResponse({"ok": True, "keys": _sc_keys.summary()})


# ---------------------------------------------------------------- pictures: Nano Banana 3 (Lu, 12-10)
@router.get("/api/scranton/image-gen")
async def scranton_image_gen_get():
    return JSONResponse(_sc_image.summary())


@router.post("/api/scranton/image-gen")
async def scranton_image_gen_set(request: Request):
    body = await request.json()
    if "key" in body:
        err = _sc_image.set_key(str(body.get("key") or ""))
        if err:
            return JSONResponse({"ok": False, "error": err}, status_code=400)
    if "daily_usd" in body:
        _sc_image.save_settings(daily_usd=body.get("daily_usd"))
    return JSONResponse({"ok": True, **_sc_image.summary()})


def _sc_mark_fresh(name: str) -> None:
    """A teammate was restarted, or moved to another app or model. Whatever it said it was stuck on
    before this moment is over (Lu, 11-19: she had webdev switched and its three "I stopped"
    notices stayed in Activity)."""
    A = _app()
    d = A.room_settings.setdefault("fresh", {})
    d[name] = time.time()
    for k in [k for k, v in d.items() if time.time() - float(v or 0) > 3 * 86400]:
        d.pop(k, None)
    A._save_settings()


def _sc_resume_text(name: str) -> tuple[str, str, int | None] | None:
    """What a restarted teammate goes back to: the row it had in 在做 (newest first; then one with a
    promised time). None when it holds nothing, so an idle teammate is not woken for nothing."""
    A = _app()
    import mcp_bridge, scranton_board
    board = mcp_bridge.BOARD
    if board is None:
        return None
    with board.lock:
        mine = [(ch, dict(r)) for ch, rows in board.data.items() if not A._quiet_channel(ch) for r in rows
                if str(r.get("who") or "").lower() == name and r.get("state") in ("doing", "todo")]
    doing = sorted([x for x in mine if x[1]["state"] == "doing"], key=lambda x: -float(x[1].get("at") or 0))
    promised = sorted([x for x in mine if x[1]["state"] == "todo" and scranton_board.due_ts(x[1])], key=lambda x: scranton_board.due_ts(x[1]))
    pick = (doing or promised)[:1]
    if not pick:
        return None
    ch, r = pick[0]
    rest = [f"行 {x[1].get('id')}" + (f"（#{x[0]}）" if x[0] != ch else "") for x in (doing + promised) if x[1] is not r][:4]
    return (ch, f"@{name} 你刚被重启，手上的活没有丢：接着做行 {r.get('id')}「{str(r.get('ask') or '')[:50]}」"
                + (f"（交 {r.get('due')}）" if r.get("due") else "")
                + "。先看这条消息开头 Scranton 给你的记录和你工作目录里没提交的改动，从停下的地方继续，不要从头重做；已经做完就把看板改掉。"
                + (f"之后是 {'、'.join(rest)}。" if rest else ""),
            r.get("msg") if isinstance(r.get("msg"), int) else None)


async def _sc_resume_soon(name: str) -> None:
    """Lu, 11-20: "重启以后自动 resume task". A restart used to leave the teammate empty at its
    prompt until someone @-ed it; at night nobody did."""
    A = _app()
    await asyncio.sleep(A.RESUME_AFTER)
    try:
        got = _sc_resume_text(name)
        if got:
            A.store.add("Scranton", got[1], channel=got[0], reply_to=got[2])
    except Exception:
        A._log_rate_limited("resume after restart failed")


async def _sc_restart_quiet(name: str) -> None:
    A = _app()
    _sc_mark_fresh(name)
    asyncio.get_running_loop().create_task(_sc_resume_soon(name))
    await asyncio.to_thread(_sc_team.stop, name, A.config, _scranton_ops.RUN_DIR)
    _scranton_ops._starting.pop(name, None)
    import mcp_bridge
    for inst in [n for n, i in list(A.registry._instances.items()) if n == name or i.base == name]:
        if A.registry.deregister(inst):
            mcp_bridge.purge_identity(inst)
            A.registry.clean_renames_for(inst)
    await asyncio.to_thread(_scranton_ops.ensure_running, [name], A.config)


@router.post("/api/scranton/api-fallback")
async def scranton_api_fallback(request: Request):
    """A teammate's wrapper says its plan is out. With a backup key for that app it restarts on
    the key and says so; otherwise the wrapper reports the limit as before."""
    A = _app()
    auth = request.headers.get("authorization", "")
    inst = A.registry.resolve_token(auth[7:].strip()) if auth.lower().startswith("bearer ") else None
    if not inst:
        return JSONResponse({"switching": False}, status_code=403)
    base = inst.get("base") or inst["name"]
    cfg = (A.config or {}).get("agents", {}).get(base, {})
    provider = _sc_keys.provider_of_command(cfg.get("command", ""))
    # Only when the real numbers say the plan is out (11-11: pm was moved to a key with no money
    # because it had quoted "hit its usage limit" in a reply, with 77% of the week used).
    if not _api_allowed(provider or ""):
        return JSONResponse({"switching": False, "off": True})
    usage = _sc_quota.provider_usage(provider or "", A._current_model(base)[1])
    if not usage or usage["pct"] < 99:
        return JSONResponse({"switching": False, "pct": (usage or {}).get("pct")})
    if not provider or _sc_keys.on_api(base):
        return JSONResponse({"switching": False})
    if not _sc_keys.start_api(base, provider):
        # No key: Lu's "then another app" still applies.
        moved = await A._sc_qa_move_if_planned(base, provider, str((await request.json()).get("channel") or "general"))
        return JSONResponse({"switching": moved})
    body = await request.json()
    app_name = {"claude": "Claude", "codex": "ChatGPT"}[provider]
    A.store.add(inst["name"], f"My {app_name} plan has hit its limit, so I'm carrying on with the backup API key "
                            f"(pay per use) and will go back to the plan in about 5 hours.",
              channel=str(body.get("channel") or "general"),
              reply_to=body.get("thread") if isinstance(body.get("thread"), int) else None, metadata=A._AUTO_NOTE)
    asyncio.create_task(_sc_restart_quiet(base))
    return JSONResponse({"switching": True})
