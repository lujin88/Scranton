"""Jobs and schedules API, plus the team, avatar, connection, daily, channel-about, handover, decisions, recap and inbox-feed routes.

Split out of app.py (12-04). The server's state lives in app and is set at startup, so it is read
from there at call time (A = app): tests that patch app.<name> still reach this code."""
from fastapi import APIRouter
from fastapi.requests import Request
from fastapi.responses import JSONResponse
from pathlib import Path
from safe_io import atomic_write
from schedules import parse_schedule_spec
import asyncio
import json
import re as _re
import scranton_avatar_gen as _sc_avgen
import scranton_said as _sc_said_mod
import scranton_team as _sc_team
import time
import time as _time_feed
import time as _time_pr

router = APIRouter()


def _app():
    import app
    return app


@router.get("/api/schedules")
async def get_schedules():
    A = _app()
    return A.schedules.list_all()


@router.post("/api/schedules")
async def create_schedule(request: Request):
    A = _app()
    body = await request.json()
    prompt = body.get("prompt", "")
    targets = body.get("targets", [])
    channel = body.get("channel", "general")
    spec = body.get("spec", "")
    one_shot = bool(body.get("one_shot", False))
    send_at_date = body.get("send_at_date", "")  # "YYYY-MM-DD" for one-shot
    created_by = body.get("created_by", "user")
    if not prompt or not targets or not spec:
        return JSONResponse({"error": "prompt, targets, and spec are required"}, status_code=400)
    # A relative send ("in 2h 30m") is resolved by the client, which posts the
    # resulting moment directly; there is no recurrence to parse out of it.
    # A send_at names a single moment, so it only means anything for a one-shot.
    # A recurring request ignores it, exactly as it did before the field
    # existed; that keeps an unparseable spec falling through to the 400 below
    # instead of being stored as an unasked-for daily repeat.
    explicit_send_at = None
    if one_shot and body.get("send_at") is not None:
        try:
            explicit_send_at = float(body["send_at"])
        except (TypeError, ValueError, OverflowError):
            return JSONResponse(
                {"error": "send_at must be an epoch timestamp"}, status_code=400
            )
    interval_sec, daily_at = parse_schedule_spec(spec)
    if interval_sec is None and explicit_send_at is None:
        return JSONResponse({"error": f"Invalid schedule spec: {spec}"}, status_code=400)
    # For one-shot, compute exact send_at timestamp from date + daily_at time
    send_at = explicit_send_at
    if send_at is None and one_shot and daily_at and send_at_date:
        import datetime as _dt
        try:
            dt = _dt.datetime.strptime(f"{send_at_date} {daily_at}", "%Y-%m-%d %H:%M")
            send_at = dt.timestamp()
        except ValueError:
            pass
    try:
        s = A.schedules.create(
            prompt=prompt, targets=targets, channel=channel,
            interval_seconds=interval_sec, daily_at=daily_at,
            one_shot=one_shot, send_at=send_at,
            created_by=created_by,
        )
    except ValueError as exc:
        return JSONResponse({"error": str(exc)}, status_code=400)
    return JSONResponse(s)


@router.delete("/api/schedules/{schedule_id}")
async def delete_schedule(schedule_id: str):
    A = _app()
    removed = A.schedules.delete(schedule_id)
    if not removed:
        return JSONResponse({"error": "not found"}, status_code=404)
    return JSONResponse({"ok": True})


@router.patch("/api/schedules/{schedule_id}/toggle")
async def toggle_schedule(schedule_id: str):
    A = _app()
    result = A.schedules.toggle(schedule_id)
    if not result:
        return JSONResponse({"error": "not found"}, status_code=404)
    return JSONResponse(result)


@router.get("/api/jobs")
async def get_jobs(channel: str = "", status: str = ""):
    """List jobs, optionally filtered."""
    A = _app()
    ch = channel if channel else None
    st = status if status else None
    return A.jobs.list_all(channel=ch, status=st)


@router.post("/api/messages/{msg_id}/demote")
async def demote_proposal(msg_id: int):
    """Demote a proposal-style message back to a regular chat message."""
    A = _app()
    msg = A.store.get_by_id(msg_id)
    if not msg:
        return JSONResponse({"error": "message not found"}, status_code=404)
    msg_type = msg.get("type")
    if msg_type not in {"job_proposal", "session_draft"}:
        return JSONResponse({"error": "not a proposal"}, status_code=400)
    meta = msg.get("metadata", {})
    updated_fields = {"type": "chat", "metadata": {}}

    if msg_type == "job_proposal":
        body_text = meta.get("body", "")
        title = meta.get("title", "")
        plain_text = f"**{title}**\n\n{body_text}" if title else body_text or msg.get("text", "")
        updated_fields["text"] = plain_text
    else:
        tmpl = meta.get("template")
        errors = meta.get("errors", []) or []
        proposed_by = meta.get("proposed_by") or msg.get("sender", "system")
        parts = []

        if isinstance(tmpl, dict):
            name = str(tmpl.get("name", "")).strip()
            desc = str(tmpl.get("description", "")).strip()
            if name:
                parts.append(f"**{name}**")
            if desc:
                parts.append(desc)
            phases = tmpl.get("phases") or []
            if phases:
                lines = []
                for i, ph in enumerate(phases, 1):
                    ph_name = ph.get("name", f"Round {i}")
                    participants = ", ".join(ph.get("participants", []))
                    line = f"{i}. {ph_name}"
                    if participants:
                        line += f" -- {participants}"
                    prompt = (ph.get("prompt") or "").strip()
                    if prompt:
                        line += f"\n   {prompt}"
                    lines.append(line)
                parts.append("\n".join(lines))
        else:
            label = str(msg.get("text", "")).strip() or "Session draft"
            parts.append(label)
            if errors:
                parts.append("\n".join(f"- {e}" for e in errors))

        updated_fields["sender"] = proposed_by
        updated_fields["text"] = "\n\n".join(p for p in parts if p).strip()

    updated = A.store.update_message(msg_id, updated_fields)
    if updated:
        # Broadcast the updated message to all clients
        payload = json.dumps({"type": "edit", "message": updated})
        dead = set()
        for client in list(A.ws_clients):
            try:
                await client.send_text(payload)
            except Exception:
                dead.add(client)
        A.ws_clients.difference_update(dead)
    return updated or {"ok": True}


@router.post("/api/messages/{msg_id}/resolve_decision")
async def resolve_decision(msg_id: int, request: Request):
    """Resolve an inline decision card by recording the chosen option."""
    A = _app()
    body = await request.json()
    chosen = str(body.get("choice", "") or "").strip()[:500]
    other = bool(body.get("other"))   # typed in the card's "Something else" row
    if not chosen:
        return JSONResponse({"error": "choice is required"}, status_code=400)
    # Atomic check + resolve under lock to prevent double-click race
    error = None
    channel = "general"
    sender = ""
    with A.store._lock:
        msg = None
        for m in A.store._messages:
            if m["id"] == msg_id:
                msg = m
                break
        if not msg:
            error = ("message not found", 404)
        elif msg.get("type") != "decision":
            error = ("not a decision message", 400)
        else:
            meta = msg.get("metadata") or {}
            if meta.get("resolved"):
                error = ("already resolved", 400)
            else:
                valid_choices = meta.get("choices", [])
                if valid_choices and not other and chosen not in valid_choices:
                    error = (f"invalid choice. Valid: {valid_choices}", 400)
                else:
                    meta["resolved"] = True
                    meta["chosen"] = chosen
                    if other:
                        meta["other"] = True
                    msg["metadata"] = meta
                    channel = msg.get("channel", "general")
                    sender = msg.get("sender", "")
                    A.store._rewrite()
    if error:
        return JSONResponse({"error": error[0]}, status_code=error[1])
    # Post the chosen answer as a regular chat message tagged @sender
    username = A.room_settings.get("username", "user")
    # Same shape as clicking an "A. …" option card: "@pm B：text" (the letter tells which row).
    _opts = list((msg or {}).get("metadata", {}).get("choices") or [])
    _letter = chr(65 + (len(_opts) if other or chosen not in _opts else _opts.index(chosen)))
    reply_text = f"@{sender} {_letter}：{chosen}" if sender else chosen
    try:
        A._sc_qa_apply((msg or {}).get("metadata") or {}, chosen)
    except Exception:
        A._log_rate_limited("quota ask apply failed")
    try:
        A.store.add(username, reply_text, reply_to=msg_id, channel=channel)
    except Exception:
        import traceback; traceback.print_exc()
    # "@Scranton A：…" above is handled like any "@Scranton …" Lu types (_handle_new_message).
    # Broadcast updated decision card so the UI swaps buttons to resolved state
    updated = A.store.get_by_id(msg_id)
    if updated:
        await A._broadcast(json.dumps({"type": "message_update", "message": updated}))
    return {"ok": True, "chosen": chosen}


@router.post("/api/messages/{msg_id}/resolve_rule_proposal")
async def resolve_rule_proposal(msg_id: int, request: Request):
    """Activate or dismiss a rule proposal."""
    A = _app()
    msg = A.store.get_by_id(msg_id)
    if not msg:
        return JSONResponse({"error": "message not found"}, status_code=404)
    if msg.get("type") != "rule_proposal":
        return JSONResponse({"error": "not a rule proposal"}, status_code=400)
    body = await request.json()
    action = body.get("action", "")
    meta = dict(msg.get("metadata") or {})
    rule_id = meta.get("rule_id")

    if action == "activate" and rule_id is not None:
        if not A.rules.activate(int(rule_id)):
            return JSONResponse({"error": "Rule no longer exists."}, status_code=409)
        meta["status"] = "activated"
    elif action == "draft" and rule_id is not None:
        if not A.rules.make_draft(int(rule_id)):
            return JSONResponse({"error": "Rule no longer exists."}, status_code=409)
        meta["status"] = "drafted"
    elif action == "dismiss" and rule_id is not None:
        A.rules.delete(int(rule_id))
        meta["status"] = "dismissed"
    else:
        return JSONResponse({"error": "invalid action"}, status_code=400)

    updated = A.store.update_message(msg_id, {"metadata": meta})
    if updated:
        # Broadcast the updated message so all clients re-render the card
        payload = json.dumps({"type": "edit", "message": updated})
        dead = set()
        for client in list(A.ws_clients):
            try:
                await client.send_text(payload)
            except Exception:
                dead.add(client)
        A.ws_clients.difference_update(dead)
    return updated or {"ok": True}


@router.post("/api/messages/{msg_id}/demote_rule_proposal")
async def demote_rule_proposal(msg_id: int):
    """Demote a rule_proposal message back to a regular chat message and delete the rule."""
    A = _app()
    msg = A.store.get_by_id(msg_id)
    if not msg:
        return JSONResponse({"error": "message not found"}, status_code=404)
    if msg.get("type") != "rule_proposal":
        return JSONResponse({"error": "not a rule proposal"}, status_code=400)
    meta = msg.get("metadata", {})
    rule_id = meta.get("rule_id")
    if rule_id is not None:
        A.rules.delete(int(rule_id))
    text = meta.get("text", msg.get("text", ""))
    updated = A.store.update_message(msg_id, {
        "type": "chat",
        "text": text,
        "metadata": {},
    })
    if updated:
        payload = json.dumps({"type": "edit", "message": updated})
        dead = set()
        for client in list(A.ws_clients):
            try:
                await client.send_text(payload)
            except Exception:
                dead.add(client)
        A.ws_clients.difference_update(dead)
    return updated or {"ok": True}


@router.post("/api/trigger-agent")
async def trigger_agent_silent(request: Request):
    """Silently trigger an agent with a message (no chat message posted)."""
    A = _app()
    body = await request.json()
    agent_name = body.get("agent", "").strip()
    message = body.get("message", "").strip()
    channel = body.get("channel", "general")
    source_msg_id = body.get("source_msg_id")
    if not agent_name or not message:
        return JSONResponse({"error": "agent and message required"}, status_code=400)

    custom_prompt = body.get("prompt", "").strip()
    if not custom_prompt:
        if source_msg_id is not None:
            custom_prompt = (
                f"use mcp to read #{channel} - you're mentioned, take appropriate action and respond "
                f"- conversion request: use chat history to find message #{source_msg_id} "
                f"and use chat_propose_job to propose it as a job with title<=80 chars and body<=500 chars."
            )
        else:
            custom_prompt = (
                f"use mcp to read #{channel} - you're mentioned, take appropriate action and respond "
                f"- conversion request: use chat_propose_job to propose a job from the referenced message."
            )
    # Resolve to instances if multi-instance
    targets = [agent_name]
    if A.registry:
        resolved = A.registry.resolve_to_instances(agent_name)
        if resolved:
            targets = resolved
    for target in targets:
        if A.agents.is_available(target):
            await A.agents.trigger(target, message=message, channel=channel, prompt=custom_prompt)
    return {"ok": True, "triggered": targets}


@router.post("/api/jobs")
async def create_job(request: Request):
    """Create a new job."""
    A = _app()
    body = await request.json()
    title = body.get("title", "").strip()
    if not title:
        return JSONResponse({"error": "title required"}, status_code=400)
    job_type = body.get("type", "job")
    channel = body.get("channel", "general")
    created_by = body.get("created_by", "user")
    anchor_msg_id = body.get("anchor_msg_id")
    assignee = body.get("assignee", "")
    job_body = body.get("body", "")
    result = A.jobs.create(
        title=title, job_type=job_type, channel=channel,
        created_by=created_by, anchor_msg_id=anchor_msg_id,
        assignee=assignee, body=job_body,
    )
    # Mark the proposal message as accepted so it persists across refresh
    if anchor_msg_id:
        anchor_msg = A.store.get_by_id(anchor_msg_id)
        if anchor_msg and anchor_msg.get("type") == "job_proposal":
            meta = dict(anchor_msg.get("metadata", {}))
            meta["status"] = "accepted"
            updated_msg = A.store.update_message(anchor_msg_id, {"metadata": meta})
            if updated_msg:
                payload = json.dumps({"type": "edit", "message": updated_msg})
                dead = set()
                for client in list(A.ws_clients):
                    try:
                        await client.send_text(payload)
                    except Exception:
                        dead.add(client)
                A.ws_clients.difference_update(dead)
    # Post breadcrumb in main timeline with job_id for clickable link
    A.store.add(created_by, f"Job created: {title}", msg_type="job_created",
              channel=channel, metadata={"job_id": result["id"]})
    return result


@router.patch("/api/jobs/{job_id}")
async def update_job(job_id: int, request: Request):
    """Update a job's status, title, or assignee."""
    A = _app()
    body = await request.json()
    result = None
    if "status" in body:
        result = A.jobs.update_status(job_id, body["status"])
    if "title" in body:
        result = A.jobs.update_title(job_id, body["title"])
    if "assignee" in body:
        result = A.jobs.update_assignee(job_id, body["assignee"])
    if result is None:
        return JSONResponse({"error": "not found or invalid"}, status_code=404)
    return result


@router.post("/api/jobs/reorder")
async def reorder_jobs(request: Request):
    """Reorder jobs within a status group (globally, not per-channel)."""
    A = _app()
    body = await request.json()
    status = body.get("status", "open")
    ordered_ids = body.get("ordered_ids", [])
    if not isinstance(ordered_ids, list) or len(ordered_ids) == 0:
        return JSONResponse({"error": "ordered_ids required"}, status_code=400)
    updated = A.jobs.reorder(status=status, ordered_ids=ordered_ids)
    return {"ok": True, "updated": len(updated)}


@router.get("/api/jobs/{job_id}/messages")
async def get_job_messages(job_id: int):
    """Get all messages in a job."""
    A = _app()
    msgs = A.jobs.get_messages(job_id)
    if msgs is None:
        return JSONResponse({"error": "not found"}, status_code=404)
    return msgs


@router.post("/api/jobs/{job_id}/messages")
async def post_job_message(job_id: int, request: Request):
    """Post a message to a job."""
    A = _app()
    body = await request.json()
    text = body.get("text", "").strip()
    sender = body.get("sender", "user")
    attachments = body.get("attachments", [])
    if not text and not attachments:
        return JSONResponse({"error": "text or attachments required"}, status_code=400)
    msg_type = body.get("type", "chat")
    msg = A.jobs.add_message(job_id, sender, text,
                           attachments=attachments, msg_type=msg_type)
    if msg is None:
        return JSONResponse({"error": "job not found"}, status_code=404)

    # Route @mentions in job messages to agents (with job_id context)
    job = A.jobs.get(job_id)
    if job:
        channel = job.get("channel", "general")
        raw_targets = A.router.get_targets(sender, text, channel)
        targets = []
        for t in raw_targets:
            if A.registry:
                targets.extend(A.registry.resolve_to_instances(t))
            else:
                targets.append(t)
        targets = list(dict.fromkeys(targets))

        import mcp_bridge
        chat_msg = f"{sender}: {text}" if text else ""
        for target in targets:
            if A.registry:
                inst = A.registry.get_instance(target)
                if inst and inst.get("state") == "pending":
                    continue
            if A.agents.is_available(target):
                await A.agents.trigger(target, message=chat_msg, channel=channel,
                                     job_id=job_id)

    return msg


@router.delete("/api/jobs/{job_id}/messages/{msg_id}")
async def delete_job_message(job_id: int, msg_id: int):
    """Soft-delete a message in a job thread."""
    A = _app()
    result = A.jobs.delete_message(job_id, msg_id)
    if result is None:
        return JSONResponse({"error": "not found"}, status_code=404)
    return {"ok": True, **result}


@router.post("/api/jobs/{job_id}/messages/{msg_index}/resolve")
async def resolve_job_message(job_id: int, msg_index: int, request: Request):
    """Resolve a suggestion message (accept/dismiss)."""
    A = _app()
    body = await request.json()
    resolution = body.get("resolution", "dismissed")
    job = A.jobs.get(job_id)
    if not job:
        return JSONResponse({"error": "not found"}, status_code=404)
    msgs = job.get("messages", [])
    if msg_index < 0 or msg_index >= len(msgs):
        return JSONResponse({"error": "invalid message index"}, status_code=400)
    msg = msgs[msg_index]
    msg["resolved"] = resolution
    A.jobs._save()

    # If accepted, trigger the suggesting agent with context
    if resolution == "accepted" and msg.get("sender"):
        agent_name = msg["sender"]
        channel = job.get("channel", "general")
        if A.agents.is_available(agent_name):
            await A.agents.trigger(agent_name,
                                 message=f"Your suggestion was accepted: {msg.get('text', '')}",
                                 channel=channel, job_id=job_id)

    return {"ok": True, "resolution": resolution}


@router.delete("/api/jobs/{job_id}")
async def delete_job(job_id: int, request: Request):
    """Delete or archive a job. ?permanent=true for real delete."""
    A = _app()
    permanent = request.query_params.get("permanent", "").lower() == "true"
    if permanent:
        result = A.jobs.delete(job_id)
    else:
        result = A.jobs.update_status(job_id, "archived")
    if result is None:
        return JSONResponse({"error": "not found"}, status_code=404)
    return result


def _scranton_team() -> dict:
    """Per-teammate display info from config.toml (Scranton).

    avatar: a file name inside static/avatars/ (e.g. "pm-bear.jpg"); anything
    with a path separator or an unknown extension is ignored.
    """
    A = _app()
    try:
        import scranton_skills
        _team_skills = scranton_skills.for_team(A.config)
    except Exception:
        _team_skills = {}
    out = {}
    avatar_dir = Path(__file__).parent / "static" / "avatars"
    for name, cfg in (A.config or {}).get("agents", {}).items():
        if not isinstance(cfg, dict):
            continue
        command = str(cfg.get("command", "") or "")
        provider = Path(command).name if command else ""
        if provider in ("agent", "cursor-agent"):
            provider = "cursor"
        elif provider == "agy":
            provider = "gemini"
        avatar = str(cfg.get("avatar", "") or "").strip()
        url = ""
        if avatar and "/" not in avatar and "\\" not in avatar and Path(avatar).suffix.lower() in A._AVATAR_EXTS:
            if (avatar_dir / avatar).is_file():
                url = f"/static/avatars/{avatar}"
        out[name] = {
            "label": str(cfg.get("label", name)),
            "role": str(cfg.get("role", "") or ""),
            "provider": provider,
            "avatar": url,
            "autostart": bool(cfg.get("autostart", True)),
            # what the @ list shows on the right: model and effort, not the handle
            "model_name": _sc_team.model_label(_sc_team.provider_of(command), str(cfg.get("model", "") or "")),
            "effort": str(cfg.get("effort", "") or ""),
            "mentions_owner": name.lower() == A._mentions_from(),
            "asks_owner": name.lower() in A._asks_direct(),
            "skills": _team_skills.get(name, []),
        }
    return out


@router.get("/api/scranton/team")
async def scranton_team():
    return JSONResponse(_scranton_team())


@router.get("/api/scranton/me/avatar")
async def scranton_me_avatar():
    A = _app()
    try:
        return JSONResponse({"data": A._ME_AVATAR.read_text("utf-8").strip()})
    except OSError:
        return JSONResponse({"data": ""})


@router.post("/api/scranton/me/avatar")
async def scranton_me_avatar_set(request: Request):
    A = _app()
    body = await request.json()
    data = str(body.get("data", "") or "").strip()
    if data and (not _re.match(r"^data:image/(jpeg|png|webp);base64,[A-Za-z0-9+/=]+$", data) or len(data) > 400_000):
        return JSONResponse({"error": "use a JPG, PNG or WebP picture"}, status_code=400)
    A._ME_AVATAR.parent.mkdir(parents=True, exist_ok=True)
    if data:
        atomic_write(A._ME_AVATAR, data, "utf-8")
    else:
        A._ME_AVATAR.unlink(missing_ok=True)
    await A.broadcast_team_changed()
    return JSONResponse({"ok": True})


@router.post("/api/scranton/avatars")
async def scranton_avatar_upload(request: Request):
    """A new teammate picture from Settings (the page crops it to a 256 px square JPEG first).
    Saved as static/avatars/upload-<handle>-<time>.jpg, which git ignores (never pushed)."""
    import base64 as _b64
    body = await request.json()
    handle = str(body.get("handle", "") or "").strip().lower()
    data = str(body.get("data", "") or "")
    m = _re.match(r"^data:image/jpeg;base64,([A-Za-z0-9+/=]+)$", data)
    if not m or len(data) > 400_000:
        return JSONResponse({"error": "use a JPG, PNG or WebP picture"}, status_code=400)
    raw = _b64.b64decode(m.group(1))
    if not raw.startswith(b"\xff\xd8\xff"):          # really a JPEG
        return JSONResponse({"error": "use a JPG, PNG or WebP picture"}, status_code=400)
    safe = _re.sub(r"[^a-z0-9-]", "", handle)[:20] or "agent"   # also for a teammate being added (no handle yet)
    fname = f"upload-{safe}-{int(_time_pr.time())}.jpg"
    (Path(__file__).parent / "static" / "avatars" / fname).write_bytes(raw)
    return JSONResponse({"ok": True, "file": fname})   # the page then sets it like any other picture


@router.post("/api/scranton/avatars/fetch")
async def scranton_avatar_fetch(request: Request):
    """A picture link pasted in Settings: fetch it here (the page can't, other sites block it),
    hand the image back as a data URL; the page crops and uploads it like a local file.
    http(s) only, images only, at most 5 MB, not this machine or the local network."""
    import base64 as _b64
    import ipaddress as _ip
    import socket as _sock
    import urllib.parse as _up
    import urllib.request as _ur
    url = str((await request.json()).get("url", "") or "").strip()
    u = _up.urlparse(url)
    if u.scheme not in ("http", "https") or not u.hostname:
        return JSONResponse({"error": "paste a link that starts with https://"}, status_code=400)
    _cgnat = _ip.ip_network("100.64.0.0/10")   # Tailscale and carrier NAT: your own devices

    def _bad_host(host):
        try:
            for info in _sock.getaddrinfo(host, None):
                a = _ip.ip_address(info[4][0].split("%")[0])
                if (a.is_private or a.is_loopback or a.is_link_local or a.is_reserved or a.is_multicast
                        or a.is_unspecified or (a.version == 4 and a in _cgnat)):
                    return "that link points to this computer or the local network"
        except Exception:
            return "couldn't find that site"
        return None

    class _NoRedirect(_ur.HTTPRedirectHandler):
        def redirect_request(self, *a, **k):
            return None   # we follow redirects ourselves, checking each new address

    opener = _ur.build_opener(_NoRedirect)

    def _get():
        cur = url
        for _ in range(4):
            cu = _up.urlparse(cur)
            if cu.scheme not in ("http", "https") or not cu.hostname:
                return None, "couldn't download that picture"
            bad = _bad_host(cu.hostname)
            if bad:
                return None, bad
            req = _ur.Request(cur, headers={"User-Agent": "Scranton (local team chat)", "Accept": "image/*"})
            try:
                r = opener.open(req, timeout=10)
            except _ur.HTTPError as e:
                if e.code in (301, 302, 303, 307, 308) and e.headers.get("Location"):
                    cur = _up.urljoin(cur, e.headers["Location"])
                    continue
                return None, "couldn't download that picture"
            except Exception:
                return None, "couldn't download that picture"
            with r:
                ctype = (r.headers.get("Content-Type") or "").split(";")[0].strip().lower()
                if ctype not in ("image/jpeg", "image/png", "image/webp", "image/gif"):
                    return None, "that link isn't a picture"
                data = r.read(5 * 1024 * 1024 + 1)
                if len(data) > 5 * 1024 * 1024:
                    return None, "that picture is bigger than 5 MB"
                return f"data:{ctype};base64," + _b64.b64encode(data).decode(), None
        return None, "that link redirects too many times"
    data, err = await asyncio.to_thread(_get)
    if err:
        return JSONResponse({"error": err}, status_code=400)
    return JSONResponse({"data": data})


@router.post("/api/scranton/avatars/generate")
async def scranton_avatar_generate(request: Request):
    """Draw a new picture in the team's style with ChatGPT (Codex, subscription). Background job."""
    b = await request.json()
    r = _sc_avgen.start(str(b.get("label", "") or "")[:40], str(b.get("role", "") or "")[:300],
                        str(b.get("handle", "") or ""), str(b.get("like", "") or ""))
    return JSONResponse(r, status_code=400 if r.get("error") else 200)


@router.get("/api/scranton/avatars/generate/{jid}")
async def scranton_avatar_generate_status(jid: str):
    return JSONResponse(_sc_avgen.status(jid))


# The name wrapper.py puts in its stop messages for each app (wrapper.py `_app_name`).
_APP_WORD = {"claude": "Claude", "codex": "ChatGPT", "cursor": "Cursor", "gemini": "Antigravity"}


def _sign_in_stopped(conns: list[dict], now: float) -> None:
    """'Connected' only means a sign-in is saved on this Mac, not that it still works (12-16: the card
    said Connected while all 15 Claude teammates had said "needs you to sign in again" since 07:04).
    When an app's teammates said so in the last 3 hours and none of them has said anything else since,
    the card says so instead."""
    A = _app()
    with A.store._lock:
        msgs = list(A.store._messages[-3000:])
    for c in conns:
        who = {str(t).lower() for t in c.get("teammates") or []}
        if not who:
            continue
        # Only this app's sign-in. 12-16 evening: review had been moved to ChatGPT on paper but its old
        # Claude session kept saying "Claude needs you to sign in" every 30 minutes, and the ChatGPT
        # card turned to "Sign-in expired" while ChatGPT was working fine.
        bad = f"{_APP_WORD.get(c.get('id'), 'the app')} needs you to sign in again"
        last_ok, last_bad = 0.0, 0.0
        for m in msgs:
            s = str(m.get("sender") or "").lower()
            if s not in who:
                continue
            ts = float(m.get("timestamp") or 0)
            if bad in str(m.get("text") or ""):
                last_bad = max(last_bad, ts)
            elif not str(m.get("text") or "").startswith(("I stopped", f"{s} is online")):
                last_ok = max(last_ok, ts)
        if last_bad > last_ok and now - last_bad < 3 * 3600:
            c["connected"] = "expired"


@router.get("/api/scranton/connections")
async def scranton_connections():
    A = _app()
    conns = await asyncio.to_thread(_sc_team.connections, A.config)
    try:
        _sign_in_stopped(conns, time.time())
    except Exception:
        pass
    return JSONResponse(conns)


@router.post("/api/scranton/connections/{provider}/login")
async def scranton_connection_login(provider: str):
    return JSONResponse(await asyncio.to_thread(_sc_team.open_login, provider))


@router.get("/api/scranton/daily")
async def scranton_daily_get():
    A = _app()
    ids = A._daily_ids(A.config)
    on = [x for x in (A.schedules.get(i) for i in ids) if x]
    return JSONResponse({"enabled": bool(on) and all(x.get("active", True) for x in on),
                         "times": [x.get("daily_at") for x in on]})


@router.post("/api/scranton/daily")
async def scranton_daily_set(request: Request):
    """Daily plan (morning) and summary (evening) from the PM: on or off."""
    A = _app()
    on = bool((await request.json()).get("enabled"))
    for i in A._daily_ids(A.config):
        A.schedules.set_fields(i, active=on)
    return JSONResponse({"ok": True, "enabled": on})


@router.get("/api/scranton/channel/{name}/about")
async def scranton_channel_about(name: str):
    """Slack-style channel details: topic, description, when it started, its files."""
    A = _app()
    name = name.strip().lower()
    if name not in A.room_settings.get("channels", []):
        return JSONResponse({"error": "no such channel"}, status_code=404)
    meta = (A.room_settings.get("channel_meta") or {}).get(name) or {}
    first = None
    files = []
    for m in A.store.get_since(-1):
        if (m.get("channel") or "general") != name:
            continue
        if first is None:
            first = m.get("timestamp")
        for a in m.get("attachments") or []:
            if isinstance(a, dict) and str(a.get("url", "")).startswith("/uploads/"):
                files.append({"name": str(a.get("name") or "file")[:200], "url": a["url"], "size": a.get("size"),
                              "by": m.get("sender"), "time": m.get("timestamp"), "msg": m.get("id")})
    return JSONResponse({"name": name, "topic": meta.get("topic", ""), "description": meta.get("description", ""),
                         "started": first, "files": files[-20:][::-1]})


@router.post("/api/scranton/channel/{name}/about")
async def scranton_channel_about_set(name: str, request: Request):
    A = _app()
    name = name.strip().lower()
    if name not in A.room_settings.get("channels", []):
        return JSONResponse({"error": "no such channel"}, status_code=404)
    try:
        body = await request.json()
    except Exception:
        body = None
    if not isinstance(body, dict):
        return JSONResponse({"error": "expected {topic, description}"}, status_code=400)
    meta = A.room_settings.setdefault("channel_meta", {}).setdefault(name, {})
    for key, limit in (("topic", 250), ("description", 1000)):
        if key in body:
            meta[key] = " ".join(str(body.get(key) or "").split())[:limit] if key == "topic" else str(body.get(key) or "").strip()[:limit]
    A._save_settings()
    return JSONResponse({"ok": True, "topic": meta.get("topic", ""), "description": meta.get("description", "")})


@router.get("/api/scranton/team-permissions")
async def scranton_team_permissions():
    A = _app()
    return JSONResponse(_sc_team.team_permissions(str((A.config or {}).get("team", {}).get("permissions", "ask"))))


@router.post("/api/scranton/team-permissions")
async def scranton_team_permissions_set(request: Request):
    try:
        body = await request.json()
        return JSONResponse(_sc_team.set_team_permissions(str((body or {}).get("permissions", ""))))
    except (ValueError, AttributeError) as e:
        return JSONResponse({"error": str(e) or "permissions is full or ask"}, status_code=400)


@router.get("/api/scranton/channel-stats")
async def scranton_channel_stats(channel: str):
    """What deleting a channel would take away: its messages, files and members (Lu, 11-10)."""
    A = _app()
    msgs = [m for m in A.store.get_since(-1) if (m.get("channel") or "general") == channel]
    files = sum(1 for m in msgs for a in (m.get("attachments") or []) if isinstance(a, dict))
    return JSONResponse({"messages": len(msgs), "files": files, "members": A._channel_members(channel),
                         "first": msgs[0].get("timestamp") if msgs else None})


@router.get("/api/scranton/inbox-feed")
async def scranton_inbox_feed(days: int = 7):
    """What Activity needs, without loading every message: from the last `days`, your own messages
    (to know what you answered) and teammates' messages that @ you, reply to you or are DMs."""
    A = _app()
    days = max(1, min(int(days), 30))
    since = _time_feed.time() - days * 86400
    owner = str(A.room_settings.get("username", "") or "").lower()
    tag = _re.compile(r"(^|[^\w])@(" + _re.escape(owner) + r"|lu)(?![\w-])", _re.I) if owner else None
    mine, out = set(), []
    for m in A.store.get_since(-1):
        if float(m.get("timestamp") or 0) < since:
            continue
        who = str(m.get("sender", "")).lower()
        text = str(m.get("text") or "")
        if who == owner:
            mine.add(m.get("id")); out.append(m)
        elif (str(m.get("channel", "")).startswith("dm-") or m.get("reply_to") in mine
              or (tag and tag.search(text)) or (who == "system" and text.startswith("Loop guard:"))):
            out.append(m)
    return JSONResponse({"messages": out[-3000:]})


@router.get("/api/scranton/older")
async def scranton_older(channel: str, before: int, limit: int = 100):
    """Messages in `channel` older than id `before` (the page only gets the last HISTORY_CAP
    per channel when it opens; scrolling up asks for the rest)."""
    A = _app()
    limit = max(1, min(int(limit), 200))
    older = [m for m in A.store.get_since(-1)
             if (m.get("channel") or "general") == channel and int(m.get("id", 0)) < int(before)]
    return JSONResponse({"messages": older[-limit:], "more": len(older) > limit})


def _handover_settings() -> dict:
    A = _app()
    h = A.room_settings.get("handover") or {}
    out = dict(A.HANDOVER_DEFAULTS)
    if isinstance(h, dict):
        out.update({k: h[k] for k in A.HANDOVER_DEFAULTS if k in h})
    return out


@router.get("/api/scranton/handover")
async def scranton_handover():
    """Fresh-session handover: on/off and when (hours in one session, or messages handled).
    Wrappers read this before each new message."""
    return JSONResponse(_handover_settings())


def _sc_decisions(channel: str, days: int = 14, limit: int = 40) -> list[dict]:
    """What Lu decided in a project: her answers to cards with options, oldest first, read straight
    from the chat so nothing has to be kept in step. One answer per card (her latest); a later
    line overrides an earlier one about the same thing.
    11-20: at 18:08 she had asked for the Team setup labels to move; the next morning "不是说文字
    不要动吗" and the project manager answered "你说得对，是我们做错了" and had it undone. Nobody
    could look up what she had last decided: it was somewhere in 600 messages."""
    A = _app()
    owner = str(A.room_settings.get("username") or "Lu").lower()
    cut = time.time() - days * 86400
    with A.store._lock:
        msgs = [m for m in A.store._messages if m.get("channel") == channel and float(m.get("timestamp") or 0) > cut]
    by_id = {m["id"]: m for m in msgs if isinstance(m.get("id"), int)}
    out: dict[int, dict] = {}
    for m in msgs:
        if str(m.get("sender") or "").lower() != owner or not isinstance(m.get("reply_to"), int):
            continue
        card = by_id.get(m["reply_to"]) or A.store.get_by_id(m["reply_to"])
        if not A._is_card(card):
            continue
        said = " ".join(_re.sub(r"(?m)^>.*$", "", str(m.get("text") or "")).split())
        said = _re.sub(r"^(?:@[\w-]+\s*)+", "", said)
        asked = " ".join(_re.sub(r"^\s*(?:@[\w-]+[\s,，、]*)+", "", str(card.get("text") or "")).split())
        if said:
            out[card["id"]] = {"at": m.get("timestamp"), "time": time.strftime("%m-%d %H:%M", time.localtime(float(m.get("timestamp") or 0))),
                               "msg": m["id"], "card": card["id"], "by": card.get("sender"), "asked": asked[:160], "decided": said[:220]}
    return sorted(out.values(), key=lambda d: float(d["at"] or 0))[-limit:]


@router.get("/api/scranton/decisions")
async def scranton_decisions(channel: str = "general", days: int = 14):
    return JSONResponse({"channel": channel, "decisions": await asyncio.to_thread(_sc_decisions, channel, max(1, min(days, 60)))})


def _sc_recap(name: str) -> str:
    """What a teammate needs at the start of a session, taken from the record, not from its own
    note. 11-19: in seven hours the visual designer and the visual checker said ten times "当前
    会话未保留上一轮执行记录"; a restored Hero went back to the wrong version and BMW reached v7.
    Rows it holds, what it handed in, what Lu told it, and what she already said is right."""
    A = _app()
    base = _re.sub(r"-\d+$", "", str(name or "").lower())
    if base not in ((A.config or {}).get("agents") or {}):
        return ""
    owner = str(A.room_settings.get("username") or "Lu")
    import mcp_bridge
    out = []
    mine = []
    board = mcp_bridge.BOARD
    if board is not None:
        with board.lock:
            mine = [(ch, dict(r)) for ch, rows in board.data.items() for r in rows
                    if _re.sub(r"-\d+$", "", str(r.get("who") or "").lower()) == base and r.get("state") in ("doing", "todo", "waiting_qa", "waiting_lu", "blocked")]
        if mine:
            out.append("Rows you hold: " + " ; ".join(
                f"#{ch} row {r.get('id')} [{r.get('state')}] {str(r.get('ask') or '')[:60]}" + (f" (note: {str(r.get('note'))[:80]})" if r.get("note") else "")
                + (f" (right when: {' / '.join(r.get('check') or [])[:160]})" if r.get("check") else "") for ch, r in mine[:8]))
    cut = time.time() - 36 * 3600
    with A.store._lock:
        recent = [m for m in A.store._messages[-4000:] if float(m.get("timestamp") or 0) > cut and m.get("type") in ("chat", "decision", None)]
    mine_ids = {m["id"] for m in recent if _re.sub(r"-\d+$", "", str(m.get("sender") or "").lower()) == base}
    handed = [m for m in recent if m["id"] in mine_ids and (m.get("attachments") or _re.search(r"OUTBOX|/pull/\d+|PR\s*#\d+", str(m.get("text") or "")))][-5:]
    if handed:
        out.append("What you handed in last (newest last; open the files named there before you say anything is missing): " + " ; ".join(
            f"#{m['id']} {m.get('time', '')[:5]} in #{m.get('channel')}: {' '.join(str(m.get('text') or '').split())[:260]}" for m in handed))
    to_me = [m for m in recent if str(m.get("sender") or "").lower() == owner.lower()
             and (_re.search(r"@" + _re.escape(base) + r"(?![\w-])", str(m.get("text") or ""), _re.I) or m.get("reply_to") in mine_ids)][-6:]
    if to_me:
        out.append(f"What {owner} told you last, in her words (newest last; these stand until she says otherwise): " + " ; ".join(
            f"#{m['id']} {m.get('time', '')[:5]} in #{m.get('channel')}: {' '.join(_re.sub(r'(?m)^>.*$', '', str(m.get('text') or '')).split())[:240]}" for m in to_me))
    said = A._sc_said()
    if said is not None:
        with said.lock:
            ok = [dict(v) for v in said.items.values() if v.get("verdict") == "ok" and v.get("done_msg")
                  and _re.sub(r"-\d+$", "", str(v.get("done_by") or "").lower()) == base and time.time() - float(v.get("judged_ts") or 0) < 7 * 86400]
        if ok:
            out.append(f"{owner} said these are right. Do not change them unless she asks: " + " ; ".join(
                f"result #{v['done_msg']} in #{v['ch']} for「{_sc_said_mod.body_of(v['text'])[:60]}」" for v in ok[-6:]))
    for ch in list(dict.fromkeys(c for c, _ in (mine if board is not None else [])))[:2]:
        d = _sc_decisions(ch, 7, 8)
        if d:
            out.append(f"{owner} decided in #{ch} (oldest first; a later line overrides an earlier one; do not undo any of these because of an "
                       f"older message): " + " ; ".join(f"{x['time']} #{x['msg']}「{x['decided'][:90]}」(asked: {x['asked'][:60]})" for x in d))
    return " || ".join(out)[:5600]


@router.get("/api/scranton/recap/{name}")
async def scranton_recap(name: str):
    return JSONResponse({"text": await asyncio.to_thread(_sc_recap, name)})


@router.post("/api/scranton/handover")
async def scranton_handover_set(request: Request):
    A = _app()
    try:
        body = await request.json()
    except Exception:
        body = None
    if not isinstance(body, dict):
        return JSONResponse({"error": "expected {enabled, hours, wakes}"}, status_code=400)
    cur = _handover_settings()
    if "enabled" in body:
        cur["enabled"] = bool(body["enabled"])
    try:
        if "hours" in body:
            cur["hours"] = max(1, min(int(body["hours"]), 48))
        if "wakes" in body:
            cur["wakes"] = max(10, min(int(body["wakes"]), 500))
        if "context_k" in body:
            cur["context_k"] = 0 if not body["context_k"] else max(30, min(int(body["context_k"]), 900))
    except (TypeError, ValueError):
        return JSONResponse({"error": "hours and wakes are numbers"}, status_code=400)
    A.room_settings["handover"] = cur
    A._save_settings()
    return JSONResponse(cur)


@router.get("/api/scranton/dm-activity")
async def scranton_dm_activity():
    """Latest message time per direct-message channel that has real messages (not join/leave
    notices), so the sidebar lists only conversations you've actually had, like Slack."""
    A = _app()
    last = {}
    for m in A.store.get_since(-1):
        ch = str(m.get("channel") or "")
        if ch.startswith("dm-") and m.get("type", "chat") == "chat" and m.get("sender") != "system":
            last[ch] = max(last.get(ch, 0), float(m.get("timestamp") or 0))
    return JSONResponse(last)
