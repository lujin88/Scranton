"""Export and import routes: the room's messages, jobs and settings as a file.

Split out of app.py (12-04). The server's state lives in app and is set at startup, so it is read
from there at call time (A = app): tests that patch app.<name> still reach this code."""
from fastapi import APIRouter
from fastapi import File
from fastapi import UploadFile
from fastapi.requests import Request
from fastapi.responses import JSONResponse
from fastapi.responses import Response
import json

router = APIRouter()


def _app():
    import app
    return app


@router.get("/api/export")
async def export_history():
    """Download a zip archive of project history."""
    A = _app()
    import archive as _archive
    import time as _time
    try:
        zip_bytes = _archive.build_export(
            A.store, A.jobs, A.rules, A.summaries,
            app_version=A.config.get("server", {}).get("version", ""),
        )
    except Exception as exc:
        return JSONResponse({"error": f"export failed: {exc}"}, status_code=500)
    filename = f"agentchattr-export-{_time.strftime('%Y%m%d-%H%M%S')}.zip"
    return Response(
        content=zip_bytes,
        media_type="application/zip",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.post("/api/import")
async def import_history(file: UploadFile = File(...)):
    """Upload a zip archive and merge it into current stores."""
    A = _app()
    import archive as _archive
    if not file.filename or not file.filename.lower().endswith(".zip"):
        return JSONResponse({"error": "unsupported file type: expected .zip"}, status_code=400)
    content = await file.read()
    if len(content) > _archive.MAX_IMPORT_SIZE:
        return JSONResponse(
            {"error": f"file too large (max {_archive.MAX_IMPORT_SIZE // 1024 // 1024}MB)"},
            status_code=400,
        )
    channel_list = list(A.room_settings.get("channels", ["general"]))
    max_ch = A.room_settings.get("max_channels", 8)
    report = _archive.import_archive(
        content, A.store, A.jobs, A.rules, A.summaries,
        channel_list, max_channels=max_ch,
    )
    if not report.get("ok"):
        error = report.get("error", "import failed")
        status = 409 if "already running" in error else 400
        return JSONResponse({"error": error}, status_code=status)
    # Update channel list if new channels were created
    if report["channels"]["created"]:
        A.room_settings["channels"] = channel_list
        A._save_settings()
        await A.broadcast_settings()
    # Tell all connected clients to reload (picks up imported messages)
    data = json.dumps({"type": "reload"})
    dead = set()
    for client in list(A.ws_clients):
        try:
            await client.send_text(data)
        except Exception:
            dead.add(client)
    A.ws_clients.difference_update(dead)
    return JSONResponse(report)


@router.get("/api/messages")
async def get_messages(since_id: int = 0, limit: int = 50, channel: str = "", ids: str = ""):
    A = _app()
    if ids:
        # a thread's older messages the page doesn't have yet (Lu, 12-04: replies to an old thread vanished)
        want = [int(x) for x in ids.split(",") if x.strip().isdigit()][:20]
        return [m for m in (A.store.get_by_id(i) for i in want) if m]
    ch = channel if channel else None
    if since_id:
        return A.store.get_since(since_id, channel=ch)
    return A.store.get_recent(limit, channel=ch)


@router.post("/api/send")
async def api_send(request: Request):
    """REST endpoint for API agents to send messages without WebSocket.

    Authenticated via Bearer registration token. Sender is resolved from
    the token — the agent cannot impersonate another identity.
    """
    A = _app()
    auth = request.headers.get("authorization", "")
    if not auth.lower().startswith("bearer "):
        return JSONResponse({"error": "missing Authorization: Bearer <token>"}, status_code=401)
    token = auth[7:].strip()
    inst = A.registry.resolve_token(token) if A.registry else None
    if not inst:
        return JSONResponse({"error": "invalid or expired token"}, status_code=403)

    sender = inst["name"]
    body = await request.json()
    text = body.get("text", "").strip()
    if not text:
        return JSONResponse({"error": "text is required"}, status_code=400)
    channel = body.get("channel", "general")

    reply_to = body.get("reply_to")
    try:
        reply_to = int(reply_to) if reply_to is not None else None
    except (TypeError, ValueError):
        reply_to = None
    msg = A.store.add(sender, text, channel=channel, reply_to=reply_to)
    return JSONResponse(msg)


@router.get("/api/status")
async def get_status():
    A = _app()
    status = A.agents.get_status()
    status["paused"] = any(A.router.is_paused(ch) for ch in A.room_settings.get("channels", ["general"]))
    tp = A._team_paused()
    status["team_paused"] = {"since": tp["since"], "held": A._team_held_count()} if tp else None
    return status


@router.get("/api/settings")
async def get_settings():
    A = _app()
    return A.room_settings


@router.delete("/api/hat/{agent_name}")
async def delete_hat(agent_name: str):
    """Remove an agent's hat (called by the trash-can UI)."""
    A = _app()
    A.clear_agent_hat(agent_name)
    return JSONResponse({"ok": True})
