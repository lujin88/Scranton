"""Plan watch routes: is a subscription really out, handover and fallback (Lu, 11-11).

Split out of app.py (12-04). The server's state lives in app and is set at startup, so it is read
from there at call time (A = app): tests that patch app.<name> still reach this code."""
from fastapi import APIRouter
from fastapi.requests import Request
from fastapi.responses import JSONResponse
from pathlib import Path
from safe_io import atomic_write
import asyncio
import json
import re as _re
import scranton_apikeys as _sc_keys
import scranton_due as _sc_due_mod
import scranton_quota as _sc_quota
import scranton_quota_ask as _sc_qask
import scranton_team as _sc_team
import time

router = APIRouter()


def _app():
    import app
    return app


def _limit_holds(base: str) -> bool:
    """[team.model_limit] hold: teammates whose work goes into a PR do not carry on with a weaker
    model when theirs is out (Lu, 11-26: a returned PR costs more reviewer quota than it saves).
    They wait for the reset; the project manager is told once and may hand the row to someone else."""
    A = _app()
    cfg = (((A.config or {}).get("team") or {}).get("model_limit") or {})
    return base in [str(x).lower() for x in (cfg.get("hold") or [])]


def _held_row(base: str) -> str:
    A = _app()
    try:
        got = A._sc_resume_text(base)
    except Exception:
        got = None
    if not got:
        return ""
    m = _re.search(r"行 (\d+)「([^」]*)」", got[1])
    return f"手上是行 {m.group(1)}「{m.group(2)}」。" if m else ""


def _model_fb_load() -> dict:
    A = _app()
    try:
        d = json.loads(A._MODEL_FB.read_text("utf-8"))
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def _model_fb_save(d: dict) -> None:
    A = _app()
    A._MODEL_FB.parent.mkdir(parents=True, exist_ok=True)
    atomic_write(A._MODEL_FB, json.dumps(d, indent=1))


def _current_model(base: str) -> tuple[str, str]:
    A = _app()
    cfg = (A.config or {}).get("agents", {}).get(base, {})
    provider = _sc_team.provider_of(cfg.get("command", ""))
    ov = _sc_team.load_overrides()
    model = (ov.get(base, {}) or {}).get("model") or ((ov.get("_added", {}) or {}).get(base, {}) or {}).get("model") \
        or cfg.get("model") or ((ov.get("_defaults") or {}).get(provider) or "")
    return provider, str(model or "")


def _backup_model(base: str, model: str) -> str | None:
    """The backup model saved for this teammate, unless it is the one that just ran out or the
    teammate is already on a stand-in model (then the chain is used up)."""
    A = _app()
    cfg = (A.config or {}).get("agents", {}).get(base) or {}
    pick = str(cfg.get("backup_model") or "").strip()
    if not pick or pick == model:
        return None
    moved = A._model_fb_load().get(base) or {}
    if moved.get("to") == model and not moved.get("held"):
        return None
    return pick


def _model_label(m: str) -> str:
    return (m or "the default model").replace("-", " ").title().replace("Gpt", "GPT")


def _limit_verdict(base: str, problem: str, usage: dict | None, now: float | None = None) -> str:
    """'ignore' or 'go on' (to model fallback / report). Lu, 11-11: "reach limit 不是不能走，要用到
    100% 才可以" — words on a screen are not a stop. With numbers: under 99% is room, keep working.
    Without numbers: not on the first sighting; only if it's still there on the check 10+ minutes later."""
    A = _app()
    now = time.time() if now is None else now
    if problem != "limit":
        return "go on"
    if usage:
        A._LIMIT_UNKNOWN.pop(base, None)
        return "ignore" if usage["pct"] < 99 else "go on"
    first = A._LIMIT_UNKNOWN.get(base)
    if not first or now - first > 3600:
        A._LIMIT_UNKNOWN[base] = now
        return "ignore"
    return "go on" if now - first >= 480 else "ignore"


def _limit_log(base: str, problem: str, usage: dict | None, verdict: str, screen: str) -> None:
    """One line per check, with the screen lines that set it off, so a wrong stop can be traced."""
    A = _app()
    try:
        tail = [l.strip() for l in screen.splitlines() if l.strip()][-8:]
        line = json.dumps({"at": time.strftime("%m-%d %H:%M:%S"), "who": base, "problem": problem,
                           "pct": (usage or {}).get("pct"), "verdict": verdict, "screen": tail}, ensure_ascii=False)
        log = Path((A.config or {}).get("server", {}).get("data_dir", "./data")) / "logs" / "limit-check.log"
        log.parent.mkdir(parents=True, exist_ok=True)
        with open(log, "a", encoding="utf-8") as f:
            f.write(line + "\n")
    except Exception:
        pass


# ---------------------------------------------------------------- the whole Google account is out (Lu, 12-10, A)
# "Individual quota reached … Resets in 167h" is the Google account's quota, shared by every Gemini
# teammate: moving to another Gemini model doesn't help (12-10: motionintern went Argon → Carbon and
# stopped again; 25 such stops since 11-11). Their rows go to a Claude/ChatGPT stand-in until it resets.
_ACCOUNT_OUT_RX = _re.compile(r"Individual quota reached", _re.I)


def _stand_in(base: str) -> str:
    A = _app()
    cfg = (((A.config or {}).get("team") or {}).get("model_limit") or {})
    si = str((cfg.get("stand_in") or {}).get(base) or "").lower()
    return si if si and si != base and si in (A.config or {}).get("agents", {}) else ""


def _account_out(name: str, now: float | None = None) -> dict | None:
    """The record while `name` waits for its account to reset (with its stand-in), else None."""
    now = time.time() if now is None else now
    r = (_model_fb_load().get(name) or {})
    return r if r.get("account") and now < float(r.get("until") or 0) else None


async def _sc_account_handover(provider: str, until: float, channel: str) -> list[tuple[str, str]]:
    """Every teammate on this provider waits for the reset; its open rows move to its stand-in.
    Says it once: to each stand-in where the rows are, and one line to the project manager."""
    A = _app()
    import mcp_bridge
    now = time.time()
    d = _model_fb_load()
    moved: list[tuple[str, str]] = []
    for name in list((A.config or {}).get("agents", {})):
        if _current_model(name)[0] != provider or _account_out(name, now):
            continue
        si = _stand_in(name)
        d[name] = {"from": (d.get(name) or {}).get("from") or _current_model(name)[1], "to": _current_model(name)[1],
                   "held": True, "account": True, "stand_in": si, "since": now, "until": float(until)}
        if (d.get(name) or {}).get("from") and d[name]["from"] != d[name]["to"]:
            _sc_team.set_override(name, "model", d[name]["from"], A.config)   # back to its own model for the reset
        moved.append((name, si))
    if not moved:
        return []
    _model_fb_save(d)
    when = time.strftime("%m-%d %H:%M", time.localtime(float(until)))
    board = mcp_bridge.BOARD
    per_channel: dict[str, list[str]] = {}
    if board is not None:
        with board.lock:
            for ch, rows in board.data.items():
                for r in rows:
                    for name, si in moved:
                        if si and str(r.get("who") or "").lower() == name and r.get("state") not in ("live",):
                            r["who"] = si
                            r["note"] = (f"{name} 的 Google 额度用完（约 {when} 恢复），{si} 接手。" + str(r.get("note") or ""))[:200]
                            r["at"] = now
                            per_channel.setdefault(ch, []).append(
                                f"@{si} 行 {r.get('id')}「{str(r.get('ask') or '')[:40]}」原来是 {name} 的")
            board._save()
    for ch, lines in per_channel.items():
        A.store.add("Scranton", f"Gemini 账号的额度用完了，约 {when} 恢复，这之前下面的行交给你们接着做。先看原来那位已经做的"
                                f"（分支、PR、帖子），在上面继续，不从头做：\n" + "\n".join(lines), channel=ch)
    lead = str(((A.config or {}).get("team") or {}).get("lead") or "pm")
    pairs = "，".join(f"{n} → {s}" if s else f"{n}（没有替补）" for n, s in moved)
    A.store.add("Scranton", f"@{lead} Lu 的 Google 账号 Gemini 额度用完了，约 {when} 恢复（换 Gemini 别的模型也没用，是整个账号的额度）。"
                            f"这之前新活改派：{pairs}。手上的行已经转过去了。恢复后 Scranton 会让他们回来，转出去的行不用转回。"
                            f"Lu 要的：每日总结里只提一次这句「Gemini 额度 {when} 恢复」，不用每次催。",
                channel=f"dm-{lead}" if f"dm-{lead}" in A.room_settings.get("channels", []) else channel)
    await A.broadcast_team_changed()
    return moved


@router.post("/api/scranton/limit-check")
async def scranton_limit_check(request: Request):
    A = _app()
    auth = request.headers.get("authorization", "")
    inst = A.registry.resolve_token(auth[7:].strip()) if auth.lower().startswith("bearer ") else None
    if not inst:
        return JSONResponse({"action": "report"}, status_code=403)
    base = inst.get("base") or inst["name"]
    body = await request.json()
    problem = str(body.get("problem") or "")
    screen = str(body.get("text") or "")[-3000:]
    place = {"channel": str(body.get("channel") or "general"),
             "reply_to": body.get("thread") if isinstance(body.get("thread"), int) else None}
    provider, model = A._current_model(base)
    # The backup key has no money: go back to the plan (it has room, or we'd not be here twice).
    if problem == "api_credit":
        if _sc_keys.on_api(base) and await A._sc_qa_move_if_planned(base, _sc_keys.on_api(base).get("provider") or provider,
                                                                  place["channel"], after_api=True):
            _sc_keys.end_api(base)
            return JSONResponse({"action": "switched"})
        if _sc_keys.on_api(base):
            _sc_keys.end_api(base)
            A.store.add(inst["name"], "The backup API key has no credit left, so I'm going back to the plan. "
                                    "Add funds with the provider, or remove the key in Settings → Connections.",
                      channel=place["channel"], reply_to=place["reply_to"], metadata=A._AUTO_NOTE)
            asyncio.create_task(A._sc_restart_quiet(base))
            return JSONResponse({"action": "switched"})
        return JSONResponse({"action": "report"})
    usage = _sc_quota.provider_usage(provider, model)
    # The backup model Lu picked for this teammate (Lu, 11-30) comes before everything else: it is
    # one model on the same app, so nothing moves to another app (11-29: an app move stranded four
    # Gemini teammates for about 20 hours). Used once: a teammate already on its backup has none.
    picked = A._backup_model(base, model)
    fb = picked or _sc_quota.model_fallback(provider, model)
    if problem == "model_limit" and not (fb and fb != model):
        problem = "limit"   # no other model to move to (Claude): same rule as the plan
    verdict = A._limit_verdict(base, problem, usage)
    A._limit_log(base, problem, usage, verdict, screen)
    if verdict == "ignore":
        return JSONResponse({"action": "ignore", "pct": (usage or {}).get("pct")})
    # 1b. Lu picked "move to another app" at 98%: do it now that it's really out.
    if not picked and problem == "limit" and usage and usage["pct"] >= 99 and \
            (A._sc_qa().approved.get(provider) or {}).get("mode") == "move":
        if await A._sc_qa_move_if_planned(base, provider, place["channel"]):
            return JSONResponse({"action": "switched"})
    # 1c. The Google account itself is out: every Gemini teammate waits, its rows go to a stand-in.
    if problem in ("model_limit", "limit") and _ACCOUNT_OUT_RX.search(screen) and not _sc_keys.on_api(base):
        until = _sc_quota.reset_from_text(screen) or (time.time() + 7 * 86400)
        if not _account_out(base):
            await A._sc_account_handover(provider, float(until), place["channel"])
        return JSONResponse({"action": "switched", "held": True})
    # 2. Only this model is out: same plan, another model.
    if fb and fb != model and base in (A.config or {}).get("agents", {}):
        until = _sc_quota.reset_from_text(screen) or (usage or {}).get("resets") or (time.time() + 5 * 3600)
        d = A._model_fb_load()
        if A._limit_holds(base) and not picked:   # her own pick for this teammate beats the general hold
            if not (d.get(base) or {}).get("held"):
                d[base] = {"from": model, "to": model, "held": True, "since": time.time(), "until": float(until)}
                A._model_fb_save(d)
                when = time.strftime("%H:%M", time.localtime(float(until)))
                A.store.add("Scranton", f"@pm {base} 的 {A._model_label(model)} 额度用完了，约 {when} 恢复。它的代码要进 PR，"
                                      f"所以不换到低一档的模型，先停着。{A._held_row(base)}急就把这行转给别的开发；"
                                      f"不急不用管，恢复后 Scranton 会让它接着做。",
                          channel=place["channel"], reply_to=place["reply_to"])
            return JSONResponse({"action": "switched", "held": True})
        # Moved once already and now moving again: going back means the model it started on.
        was = d.get(base) or {}
        first = was.get("from") if was.get("to") == model and not was.get("held") else model
        d[base] = {"from": first or model, "to": fb, "since": time.time(), "until": float(until)}
        A._model_fb_save(d)
        _sc_team.set_override(base, "model", fb, A.config)
        when = time.strftime("%m-%d %H:%M", time.localtime(float(until)))
        A.store.add(inst["name"], f"{A._model_label(model)} has used up its quota, but the plan still has room on other models: "
                                f"I'm carrying on with {A._model_label(fb)} and will switch back after it resets ({when}).",
                  channel=place["channel"], reply_to=place["reply_to"], metadata=A._AUTO_NOTE)
        await A.broadcast_team_changed()
        asyncio.create_task(A._sc_restart_quiet(base))
        return JSONResponse({"action": "switched", "model": fb})
    # The backup key (money) only when the numbers say the plan is really out. A screen saying
    # "limit" without numbers behind it has been wrong too often (11-10, 11-11) to spend money on.
    parts = [A._model_label(model)] if model else []
    if usage:
        parts.append(f"{usage['label'] or 'quota'} {usage['pct']:.0f}% used")
        if usage.get("resets"):
            parts.append("resets " + time.strftime("%m-%d %H:%M", time.localtime(float(usage["resets"]))))
    else:
        parts.append("no usage numbers, going by the screen")
    return JSONResponse({"action": "report", "pct": (usage or {}).get("pct"), "detail": ", ".join(parts),
                         "api_ok": bool(A._api_allowed(provider) and usage and usage["pct"] >= 99)})


async def _sc_model_back_once(now: float | None = None) -> list[str]:
    """Teammates moved to another model go back once that quota has reset (unless Lu changed it since)."""
    A = _app()
    now = time.time() if now is None else now
    d, back = A._model_fb_load(), []
    # A wait of days is the account's weekly quota, not one model's (set before 12-10, or its
    # teammate reported once and won't again): hand over the same way.
    for name, r in list(d.items()):
        if not r.get("account") and float(r.get("until") or 0) - float(r.get("since") or now) > 3 * 86400 \
                and now < float(r.get("until") or 0) and name in (A.config or {}).get("agents", {}):
            await A._sc_account_handover(A._current_model(name)[0], float(r["until"]), "general")
            d = A._model_fb_load()
    for name, r in list(d.items()):
        if now < float(r.get("until") or 0):
            continue
        d.pop(name, None)
        if r.get("held"):          # it waited instead of moving: same model, just start it again
            if name in (A.config or {}).get("agents", {}):
                back.append(name)
            continue
        if name in (A.config or {}).get("agents", {}) and A._current_model(name)[1] == r.get("to"):
            _sc_team.set_override(name, "model", r.get("from") or "", A.config)
            back.append(name)
    A._model_fb_save(d)
    for name in back:
        await A._sc_restart_quiet(name)
    return back


async def _sc_api_heal() -> list[str]:
    """Anyone on a backup key goes back to the plan when the switch is off or the plan has room
    again (11-11: pm sat on a key with no money for 1.5 hours; nothing brought it back)."""
    A = _app()
    back = []
    for name, rec in list(_sc_keys.all_on_api().items()):
        provider = (rec or {}).get("provider") or ""
        usage = _sc_quota.provider_usage(provider, A._current_model(name)[1])
        if not A._api_allowed(provider) or (usage and usage["pct"] < 99):
            _sc_keys.end_api(name)
            back.append(name)
    for name in back:
        await A._sc_restart_quiet(name)
    return back


async def _sc_api_back_loop():
    """Every 10 minutes: teammates that have been on the API for 5 hours go back to their plan.
    If the plan is still out, they hit the limit again and come straight back to the key."""
    A = _app()
    await asyncio.sleep(20)
    try:
        await A._sc_api_heal()   # on start too: a teammate left on a key by an older version comes back
    except Exception:
        A._log_rate_limited("api heal failed")
    while True:
        await asyncio.sleep(300)
        try:
            await A._sc_api_heal()
            for name in _sc_keys.due_back():
                _sc_keys.end_api(name)
                await A._sc_restart_quiet(name)
            await A._sc_model_back_once()
            await A._sc_qa_tick()
        except Exception:
            A._log_rate_limited("api fallback check failed")


def _sc_qa():
    A = _app()
    if not A._SC_QA:
        data_dir = Path((A.config or {}).get("server", {}).get("data_dir", "./data"))
        A._SC_QA.append(_sc_qask.State(data_dir / "quota_ask.json"))
    return A._SC_QA[0]


async def _sc_qa_move_if_planned(base: str, provider: str, channel: str, after_api: bool = False) -> bool:
    """Lu's pick for this plan says: carry on on another app until the reset. True if moved."""
    A = _app()
    st = A._sc_qa()
    plan = st.approved.get(provider) or {}
    to = plan.get("then")
    if not to or time.time() >= float(plan.get("until") or 0) or base in st.moved:
        return False
    why = "备用 API key 用不了" if after_api else f"{_sc_qask.APP_NAMES.get(provider, provider)} 额度用完了"
    return await A._sc_qa_move(base, to, float(plan["until"]), channel, why + "，按 Lu 的选择")


async def _sc_qa_move(base: str, to: str, until: float, channel: str, why: str) -> bool:
    """Run a teammate on another app until `until`, then _sc_qa_tick puts it back as it was."""
    A = _app()
    st = A._sc_qa()
    if base in st.moved or base not in (A.config or {}).get("agents", {}):
        return False
    provider = A._current_model(base)[0]
    ov = (_sc_team.load_overrides().get(base) or {})
    cfg = (A.config or {}).get("agents", {}).get(base, {})
    st.moved[base] = {"provider": _sc_team.provider_of(cfg.get("command", "")) or provider,
                      "model": ov.get("model") or cfg.get("model") or "",
                      "effort": ov.get("effort") or cfg.get("effort") or "",
                      "until": float(until)}
    st.save()
    try:
        _sc_team.set_override(base, "provider", to, A.config)
        if _sc_qask.STANDIN_MODEL.get(to):
            _sc_team.set_override(base, "model", _sc_qask.STANDIN_MODEL[to], A.config)
    except ValueError:
        st.moved.pop(base, None); st.save()
        return False
    when = time.strftime("%m-%d %H:%M", time.localtime(float(until)))
    A.store.add(base, f"{why}，换到 {_sc_qask.APP_NAMES.get(to, to)} 接着干，{when} 换回来。", channel=channel, metadata=A._AUTO_NOTE)
    await A.broadcast_team_changed()
    asyncio.create_task(A._sc_restart_quiet(base))
    return True


def sc_lead_move(sender: str, who: str, app_key: str, said_id: int) -> str:
    """The project manager carries out the owner's "run webdev on Claude" (11-19: she said it to the
    PM at 13:05; the PM had no way to do it, asked harness, then told her to do it herself in
    Settings; 20 minutes and four messages later nothing had changed). Allowed only as her
    instruction: `said_id` must be her own message from the last 24 hours that names the app."""
    A = _app()
    base = _re.sub(r"-\d+$", "", str(sender or "").lower())
    lead = A._mentions_from() or "pm"
    owner = str(A.room_settings.get("username") or "").lower()
    who = str(who or "").strip().lstrip("@").lower()
    app_key = {"chatgpt": "codex", "gpt": "codex"}.get(str(app_key or "").strip().lower(), str(app_key or "").strip().lower())
    if base != lead:
        return f"Error: only {lead} can do this, and only on the owner's say-so."
    if who not in (A.config or {}).get("agents", {}) or app_key not in A._APP_WORDS:
        return "Error: who must be a teammate's handle, app one of claude, chatgpt, cursor, gemini."
    m = A.store.get_by_id(int(said_id or 0)) if said_id else None
    if (not m or str(m.get("sender") or "").lower() != owner or time.time() - float(m.get("timestamp") or 0) > 86400
            or not _re.search(A._APP_WORDS[app_key], str(m.get("text") or ""), _re.I)):
        return ("Error: said must be the id of the owner's own message from the last 24 hours that names this app "
                "(e.g. \"用 Claude 做\"). Without it, ask her with a card; she can also change it in Settings → Agents.")
    if A._current_model(who)[0] == app_key:
        return f"{who} already runs on {_sc_qask.APP_NAMES.get(app_key, app_key)}."
    frm = A._current_model(who)[0]
    u = _sc_quota.provider_usage(frm, A._current_model(who)[1])
    until = float((u or {}).get("resets") or 0)
    if until <= time.time():
        until = time.time() + 7 * 86400
    st = A._sc_qa()
    if not A._event_loop:
        return "Error: not ready, try again in a moment."
    prev = st.moved.get(who)
    if prev and (prev.get("provider") or "") == app_key:
        # Back to where it came from is "put it back", not a second move. 11-28 00:16: the PM undid
        # a move this way; the second move recorded Claude as the teammate's own app, and at the
        # "reset" 26 hours later four Gemini teammates were "restored" to Claude and stopped working.
        st.moved.pop(who, None); st.save()
        fut = asyncio.run_coroutine_threadsafe(
            A._sc_qa_put_back(who, prev, str(m.get("channel") or "general"), f"Lu #{m['id']} 说的，换回原来的应用。"), A._event_loop)
        try:
            fut.result(timeout=20)
        except Exception:
            return "Error: could not switch it back; say so in the channel and ask the owner to pick the app in Settings → Agents."
        return (f"Done: {who} is back on {_sc_qask.APP_NAMES.get(app_key, app_key)}, with the model it had before, "
                f"and is restarting. Give it its task again.")
    st.moved.pop(who, None)
    fut = asyncio.run_coroutine_threadsafe(
        A._sc_qa_move(who, app_key, until, str(m.get("channel") or "general"), f"Lu #{m['id']} 说的"), A._event_loop)
    try:
        ok = fut.result(timeout=20)
    except Exception:
        ok = False
    if ok and prev and who in st.moved:
        # moved on to a third app: "home" stays what it was before the first move
        st.moved[who].update({k: prev.get(k) or "" for k in ("provider", "model", "effort")})
        st.save()
    return (f"Done: {who} now runs on {_sc_qask.APP_NAMES.get(app_key, app_key)} and is restarting; it goes back on "
            f"{time.strftime('%m-%d %H:%M', time.localtime(until))} unless she changes it. Give it its task again.") if ok else \
        "Error: could not switch. Tell the owner; she can change it in Settings → Agents."


async def _sc_qa_put_back(base: str, rec: dict, channel: str, text: str) -> None:
    """Run a moved teammate on the app, model and thinking level it had before the move."""
    A = _app()
    try:
        _sc_team.set_override(base, "provider", rec.get("provider") or "claude", A.config)
        if rec.get("model"):
            _sc_team.set_override(base, "model", rec["model"], A.config)
        if rec.get("effort"):
            _sc_team.set_override(base, "effort", rec["effort"], A.config)
    except ValueError:
        pass
    A.store.add(base, text, channel=channel, metadata=A._AUTO_NOTE)
    await A.broadcast_team_changed()
    asyncio.create_task(A._sc_restart_quiet(base))


async def _sc_qa_tick(now: float | None = None) -> None:
    """Every 5 min: ask Lu once per plan window at 98%; put moved teammates back after the reset."""
    A = _app()
    now = time.time() if now is None else now
    st = A._sc_qa()
    changed = False
    # put back
    for base, rec in list(st.moved.items()):
        if now < float(rec.get("until") or 0):
            continue
        st.moved.pop(base, None); changed = True
        if base not in (A.config or {}).get("agents", {}):
            continue
        await A._sc_qa_put_back(base, rec, A._pm_channel(), "额度重置了，换回原来的应用。")
    for p, a in list(st.approved.items()):
        if now >= float(a.get("until") or 0):
            st.approved.pop(p, None); changed = True
    # ask
    groups: dict[str, dict] = {}
    for h, cfg in ((A.config or {}).get("agents", {}) or {}).items():
        prov, model = A._current_model(h)
        u = _sc_quota.provider_usage(prov, model)
        if not u:
            continue
        # one question per plan window; without a reset time, one per day
        # One question per plan window. Agent Monitor's label flips language ("每周" / "Weekly") and its
        # reset time moves by an hour, so key on the provider (+ Cursor's pool) and compare resets loosely
        # (11-13: the same question went out 4 times in one night).
        pool = u["label"] if prov == "cursor" else ""
        key = f"{prov}:{pool}" + ("" if u.get("resets") else time.strftime(":%Y-%m-%d", time.localtime(now)))
        g = groups.setdefault(key, {"provider": prov, "pct": u["pct"], "resets": u.get("resets"), "who": []})
        g["who"].append(A._label_of(h))
    for key, g in groups.items():
        prev = st.asked.get(key)
        same = (prev is not None and g["resets"] is not None and abs(float(prev) - float(g["resets"])) < 6 * 3600) \
            or (prev is not None and g["resets"] is None)
        if g["pct"] < _sc_qask.ASK_AT or same:
            continue
        other = _sc_qask.standin(g["provider"], _sc_quota.provider_usage)
        has_key = bool(_sc_keys.get_key(g["provider"])) if g["provider"] in ("claude", "codex") else False
        q = _sc_qask.question(g["provider"], g["pct"], g["resets"], g["who"], has_key, other,
                              owner=str(A.room_settings.get("username") or "Lu"), now=now)
        st.asked[key] = g["resets"]; changed = True
        if not q:
            continue
        text, choices = q
        A.store.add("Scranton", text, msg_type="decision", channel=A._pm_channel(),
                  metadata={"choices": choices, "resolved": False,
                            "quota_ask": {"provider": g["provider"], "until": g["resets"] or (now + 5 * 3600),
                                          "then": other[0] if other else None}})
    if changed:
        st.save()


@router.post("/api/scranton/quota/move")
async def scranton_quota_move(request: Request):
    """Lu, 11-11 (A): move teammates off a plan that's running low until that plan resets.
    {"names": [...], "to": "codex", "from": "claude"}. They come back on their own at the reset."""
    A = _app()
    body = await request.json()
    to, frm = str(body.get("to") or ""), str(body.get("from") or "claude")
    u = _sc_quota.provider_usage(frm, "")
    until = float((u or {}).get("resets") or 0)
    if to not in _sc_qask.APP_NAMES or not until:
        return JSONResponse({"ok": False, "error": "need a known app and a reset time for the plan"}, status_code=400)
    done = []
    for n in body.get("names") or []:
        if A._current_model(str(n))[0] == frm and await A._sc_qa_move(str(n), to, until, A._pm_channel(),
                                                                  f"为了把 {_sc_qask.APP_NAMES.get(frm, frm)} 额度留给项目经理和 QA（Lu 定）"):
            done.append(n)
    return JSONResponse({"ok": True, "moved": done, "until": until})


@router.post("/api/scranton/quota/approve")
async def scranton_quota_approve(request: Request):
    """Lu, 11-13: "ChatGPT 还有 500 块 API". Allow the backup key for ONE app until its plan resets,
    without turning the global switch on (the Claude key has no credit). {"provider": "codex"}."""
    A = _app()
    body = await request.json()
    prov = str(body.get("provider") or "")
    u = _sc_quota.provider_usage(prov, "")
    until = float((u or {}).get("resets") or 0)
    if prov not in ("claude", "codex") or not until or not _sc_keys.get_key(prov):
        return JSONResponse({"ok": False, "error": "need claude or codex, a saved key and a reset time"}, status_code=400)
    st = A._sc_qa()
    st.approved[prov] = {"mode": "api", "until": until, "then": None}
    st.save()
    return JSONResponse({"ok": True, "until": until})


def _sc_qa_apply(meta: dict, chosen: str) -> None:
    """Lu answered the 98% question: remember it for when the plan really runs out."""
    A = _app()
    qa = (meta or {}).get("quota_ask") or {}
    p = qa.get("provider")
    if not p:
        return
    mode = _sc_qask.classify(chosen)
    st = A._sc_qa()
    if mode in ("api", "move"):
        st.approved[p] = {"mode": mode, "until": float(qa.get("until") or 0), "then": qa.get("then")}
    else:
        st.approved.pop(p, None)
    st.save()


def _sc_due_book():
    A = _app()
    if not A._SC_DUE:
        data_dir = Path((A.config or {}).get("server", {}).get("data_dir", "./data"))
        A._SC_DUE.append(_sc_due_mod.DueBook(data_dir / "due.json"))
    return A._SC_DUE[0]


def _sc_due_text(handle: str, it: dict) -> str:
    A = _app()
    when = time.strftime("%H:%M", time.localtime(float(it["due"])))
    ref = f" (#{it['id']})" if it.get("id") else ""
    return (f"@pm {A._label_of(handle)} 的活{ref}说 {when} 交，现在过了还没交。"
            f"看一下它卡在哪，重新定时间或者换人；不用告诉 Lu，除非要她定。")


