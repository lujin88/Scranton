"""Rules API routes: list, propose, activate and edit the team's rules; agent heartbeat and identity.

Split out of app.py (12-04). The server's state lives in app and is set at startup, so it is read
from there at call time (A = app): tests that patch app.<name> still reach this code."""
from fastapi import APIRouter
from fastapi.requests import Request
from fastapi.responses import JSONResponse
import asyncio
import json
import scranton_report as _sc_report

router = APIRouter()


def _app():
    import app
    return app


@router.get("/api/rules")
async def get_rules():
    """Get all rules (all states)."""
    A = _app()
    return JSONResponse(A.rules.list_all())


@router.get("/api/rules/active")
async def get_active_rules():
    """Get compact active rules for agent injection."""
    A = _app()
    data = A.rules.active_list()
    data["refresh_interval"] = A.room_settings.get("rules_refresh_interval", 10)
    return JSONResponse(data)


@router.post("/api/rules/remind")
async def remind_agents():
    """Set remind flag — agents get rules on next trigger."""
    A = _app()
    A.rules.set_remind()
    remind_data = json.dumps({"type": "rules_remind", "data": {}})
    for client in list(A.ws_clients):
        try:
            await client.send_text(remind_data)
        except Exception:
            pass
    return JSONResponse({"ok": True})


@router.post("/api/rules/agent_sync/{agent_name}")
async def report_rule_sync(agent_name: str, request: Request):
    """Wrapper reports that an agent has seen rules at a given epoch."""
    A = _app()
    try:
        body = await request.json()
    except Exception:
        return JSONResponse({"error": "invalid json"}, status_code=400)
    epoch = body.get("epoch", 0)
    A.rules.report_agent_sync(agent_name, epoch)
    # Clear remind flag once any agent has seen the updated rules
    A.rules.clear_remind()
    return JSONResponse({"ok": True})


@router.get("/api/rules/freshness")
async def get_rules_freshness():
    """Get per-agent sync status."""
    A = _app()
    return JSONResponse(A.rules.agent_freshness())


@router.post("/api/register")
async def register_agent(request: Request):
    """Wrapper calls this to register a new agent instance."""
    A = _app()
    try:
        body = await request.json()
    except Exception:
        return JSONResponse({"error": "invalid JSON"}, status_code=400)
    base = body.get("base", "")
    label = body.get("label")
    if not base:
        return JSONResponse({"error": "base is required"}, status_code=400)
    result = A.registry.register(base, label)
    if result is None:
        return JSONResponse({"error": f"unknown base: {base}"}, status_code=400)
    # Touch presence so the instance doesn't immediately time out
    import mcp_bridge
    with mcp_bridge._presence_lock:
        mcp_bridge._presence[result["name"]] = __import__("time").time()
    # If slot 1 was renamed (e.g. "claude" → "claude-1"), migrate state
    renamed = result.pop("_renamed_slot1", None)
    if renamed:
        mcp_bridge.migrate_identity(renamed["old"], renamed["new"])
        A.store.rename_sender(renamed["old"], renamed["new"])
        A._migrate_agent_last_channel(renamed["old"], renamed["new"])
        if A._event_loop:
            rename_event = json.dumps({
                "type": "agent_renamed",
                "old_name": renamed["old"],
                "new_name": renamed["new"],
            })
            asyncio.run_coroutine_threadsafe(A._broadcast(rename_event), A._event_loop)
    # Broadcast pending_instance event so UI can show naming lightbox
    if result.get("state") == "pending" and A._event_loop:
        pending_event = json.dumps({
            "type": "pending_instance",
            "name": result["name"],
            "base": base,
            "label": result.get("label", result["name"]),
            "color": result.get("color", "#888"),
        })
        asyncio.run_coroutine_threadsafe(A._broadcast(pending_event), A._event_loop)
    return JSONResponse(result)


@router.post("/api/deregister/{name}")
async def deregister_agent(name: str, request: Request):
    """Wrapper calls this on shutdown to remove its instance."""
    A = _app()
    auth_inst = A._resolve_authenticated_agent(request)
    presented_token = A._extract_agent_token(request)
    if presented_token and not auth_inst:
        return JSONResponse({"error": "stale_session"}, status_code=409)
    if auth_inst:
        name = auth_inst["name"]
    elif A.registry and A.registry.is_agent_family(name):
        return JSONResponse({"error": "authenticated agent session required"}, status_code=403)

    result = A.registry.deregister(name)
    if result is None:
        return JSONResponse({"error": "not found"}, status_code=404)
    # Clean up runtime state (presence, activity, cursors, rename chains)
    import mcp_bridge
    mcp_bridge.purge_identity(name)
    A.registry.clean_renames_for(name)
    # If the remaining instance was renamed back (e.g. "claude-1" → "claude"), migrate state
    renamed = result.pop("_renamed_back", None)
    if renamed:
        mcp_bridge.migrate_identity(renamed["old"], renamed["new"])
        A.store.rename_sender(renamed["old"], renamed["new"])
        A._migrate_agent_last_channel(renamed["old"], renamed["new"])
        if A._event_loop:
            rename_event = json.dumps({
                "type": "agent_renamed",
                "old_name": renamed["old"],
                "new_name": renamed["new"],
            })
            asyncio.run_coroutine_threadsafe(A._broadcast(rename_event), A._event_loop)
    return JSONResponse({"ok": True})


@router.post("/api/label/{name}")
async def rename_agent_label(name: str, request: Request):
    """Rename an agent (human-initiated from UI). Changes identity + label."""
    A = _app()
    try:
        body = await request.json()
    except Exception:
        return JSONResponse({"error": "invalid JSON"}, status_code=400)
    label = body.get("label", "").strip()
    if not label:
        return JSONResponse({"error": "label is required"}, status_code=400)

    import re as _re
    new_id = _re.sub(r'[^a-z0-9-]', '', label.lower().replace(' ', '-')).strip('-')
    if not new_id:
        new_id = name

    if new_id == name:
        # Same ID — label-only change
        if A.registry.set_label(name, label):
            return JSONResponse({"ok": True})
        return JSONResponse({"error": "not found"}, status_code=404)

    result = A.registry.rename(name, new_id, label)
    if isinstance(result, str):
        # Rename failed — try label-only as fallback
        if A.registry.set_label(name, label):
            return JSONResponse({"ok": True, "warning": result})
        return JSONResponse({"error": result}, status_code=400)

    import mcp_bridge
    mcp_bridge.migrate_identity(name, new_id)
    # Update sender on all historical messages
    A.store.rename_sender(name, new_id)
    A._migrate_agent_last_channel(name, new_id)
    return JSONResponse({"ok": True, "new_name": new_id})


async def _broadcast_json(payload: dict):
    A = _app()
    data = json.dumps(payload)
    dead = set()
    for client in list(A.ws_clients):
        try:
            await client.send_text(data)
        except Exception:
            dead.add(client)
    A.ws_clients.difference_update(dead)


@router.post("/api/heartbeat/{agent_name}")
async def heartbeat(agent_name: str, request: Request):
    """Wrapper calls this to keep presence alive and report activity.

    Returns the canonical name from the registry so the wrapper can
    detect renames (e.g. claim renamed 'claude-2' to 'claude-music').
    """
    A = _app()
    import mcp_bridge
    auth_inst = A._resolve_authenticated_agent(request)
    presented_token = A._extract_agent_token(request)
    if presented_token and not auth_inst:
        return JSONResponse({"error": "stale_session"}, status_code=409)
    if A.registry and A.registry.is_agent_family(agent_name) and not auth_inst:
        return JSONResponse({"error": "authenticated agent session required"}, status_code=403)

    current_name = auth_inst["name"] if auth_inst else agent_name
    with mcp_bridge._presence_lock:
        mcp_bridge._presence[current_name] = __import__("time").time()
    # Optional activity report from wrapper's terminal monitor
    _activity_changed = False
    try:
        body = await request.json()
        if "active" in body:
            active_val = bool(body["active"])
            was_active = mcp_bridge._activity.get(current_name, False)
            mcp_bridge.set_active(current_name, active_val)
            _activity_changed = was_active != active_val
            if active_val:
                A._sc_idle_since.pop(current_name, None)
            else:
                A._sc_idle_since.setdefault(current_name, __import__("time").time())
        if "active" in body:
            _sc_report.note_active(current_name, bool(body["active"]))
        # Scranton: a few words on what it's doing ("Reading page.tsx"), for "X is working · …"
        if "doing" in body:
            doing = str(body.get("doing") or "")[:80] if body.get("active") else ""
            if A._sc_doing.get(current_name, "") != doing:
                A._sc_doing[current_name] = doing
                await _broadcast_json({"type": "scranton_doing", "agent": current_name, "text": doing})
    except Exception:
        pass  # No body = plain heartbeat
    # Immediately broadcast on activity state change (don't wait for background checker)
    if _activity_changed:
        await A.broadcast_status()
    # Return canonical name so wrapper can track renames
    resp = {"ok": True, "name": current_name}
    if A.registry:
        # Follow rename chain (e.g. claude-2 was renamed to claude-music)
        canonical = A.registry.resolve_name(current_name)
        inst = A.registry.get_instance(canonical)
        # If rename chain didn't help, try family-based lookup
        # (handles case where _renames was cleared by server restart but
        # the instance was claimed/renamed via MCP)
        if not inst:
            base = current_name.split("-")[0] if "-" in current_name else current_name
            family_inst = A.registry.get_family_instance(base)
            if family_inst:
                inst = family_inst
                canonical = inst["name"]
        if inst:
            resp["name"] = inst["name"]
            resp["pending"] = inst.get("state") == "pending"
            # Also update presence under the canonical name
            if canonical != current_name:
                now = __import__("time").time()
                with mcp_bridge._presence_lock:
                    mcp_bridge._presence[canonical] = now
    return resp
