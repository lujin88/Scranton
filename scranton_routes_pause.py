"""Pause the whole team (Lu, 12-01) and the routes around it.

Split out of app.py (12-04). The server's state lives in app and is set at startup, so it is read
from there at call time (A = app): tests that patch app.<name> still reach this code."""
from fastapi import APIRouter
from fastapi.requests import Request
from fastapi.responses import JSONResponse
from pathlib import Path
import asyncio
import json
import re as _re
import scranton_said as _sc_said_mod
import scranton_today as _sc_today_mod
import time

router = APIRouter()


def _app():
    import app
    return app


# ---- Pause the whole team (Lu, 12-01: keep what is left of the plans for her own work) ----
# One switch. While it is on nobody is woken: a wake-up for a teammate is kept in a file and handed
# over, in order, when she resumes. What a teammate is in the middle of is not cut off: that turn
# ends, and what it hands on is kept. Her own message to a teammate still goes through.
def _team_paused() -> dict | None:
    A = _app()
    p = A.room_settings.get("team_paused")
    return p if isinstance(p, dict) and p.get("since") else None


def _team_held_file() -> Path:
    A = _app()
    return Path((A.config or {}).get("server", {}).get("data_dir", "./data")) / "held-while-paused.jsonl"


def _team_pause_gate(agent_name: str, message: str, channel: str, kwargs: dict) -> bool:
    A = _app()
    if not A._team_paused():
        return False
    import mcp_bridge
    sender = message.split(":")[0].strip() if ":" in message else ""
    if sender and sender == mcp_bridge._owner_name():
        return False
    row = {"agent": agent_name, "message": message, "channel": channel, "at": time.time()}
    if isinstance(kwargs.get("prompt"), str) and kwargs["prompt"].strip():
        row["prompt"] = kwargs["prompt"]
    if kwargs.get("thread") is not None:
        row["thread"] = kwargs["thread"]
    f = A._team_held_file()
    f.parent.mkdir(parents=True, exist_ok=True)
    with open(f, "a", encoding="utf-8") as fh:
        fh.write(json.dumps(row, ensure_ascii=False) + "\n")
    return True


def _team_held_count() -> int:
    A = _app()
    try:
        return sum(1 for ln in A._team_held_file().read_text("utf-8").splitlines() if ln.strip())
    except OSError:
        return 0


async def _team_set_paused(on: bool, by: str = "") -> dict:
    """Turn the pause on or off. Off hands over what was kept, once each."""
    A = _app()
    was = A._team_paused()
    if on:
        if not was:
            A.room_settings["team_paused"] = {"since": time.time(), "by": by}
            A._save_settings()
            A.store.add("system", "The whole team is paused. Nobody starts new work until you resume; "
                                "what they are sent meanwhile is kept for them.", msg_type="system", channel="general")
        await A.broadcast_status()
        return {"paused": True, "held": A._team_held_count()}
    A.room_settings.pop("team_paused", None)
    A._save_settings()
    f, sent, seen = A._team_held_file(), 0, set()
    try:
        rows = [json.loads(ln) for ln in f.read_text("utf-8").splitlines() if ln.strip()]
    except (OSError, ValueError):
        rows = []
    try:
        f.rename(f.with_suffix(".handed"))      # before delivering: a crash must not hand them over twice
    except OSError:
        pass
    for r in rows:
        key = (r.get("agent"), r.get("channel"), r.get("message"))
        if key in seen or not r.get("agent"):
            continue
        seen.add(key)
        kw = {k: r[k] for k in ("prompt", "thread") if k in r}
        await A.agents.trigger(r["agent"], message=r.get("message") or "", channel=r.get("channel") or "general", **kw)
        sent += 1
    if was:
        A.store.add("system", f"The team is working again. {sent} message{'s' if sent != 1 else ''} kept during the pause "
                            f"{'were' if sent != 1 else 'was'} handed over." if sent else "The team is working again.",
                  msg_type="system", channel="general")
    await A.broadcast_status()
    return {"paused": False, "handed": sent}


@router.post("/api/scranton/team/pause")
async def scranton_team_pause(request: Request):
    A = _app()
    body = await request.json()
    return JSONResponse({"ok": True, **(await A._team_set_paused(bool(body.get("paused")), by="owner"))})


def _paused_channels() -> set:
    A = _app()
    return set(A.room_settings.get("paused_channels") or [])


def _sc_today():
    A = _app()
    if not A._SC_TODAY:
        data_dir = Path((A.config or {}).get("server", {}).get("data_dir", "./data"))
        A._SC_TODAY.append(_sc_today_mod.Today(data_dir / "today.json"))
    return A._SC_TODAY[0]


def _sc_said():
    A = _app()
    import mcp_bridge
    said = mcp_bridge.SAID
    if said is not None and not A._sc_said_filled:
        A._sc_said_filled.append(1)
        try:
            with A.store._lock:
                msgs = list(A.store._messages)
            said.backfill(msgs, str(A.room_settings.get("username") or "Lu"), A.store.get_by_id)
        except Exception:
            A._log_rate_limited("said backfill failed")
    return said


def _sc_said_note(msg: dict, sender: str, text: str, channel: str, msg_type: str) -> None:
    A = _app()
    said = A._sc_said()
    if said is None or msg_type != "chat" or channel == A.SC_DM:
        return
    owner = str(A.room_settings.get("username") or "").lower()
    if sender.lower() == owner:
        if A._sc_lu_today["day"] == _sc_today_mod.day_of():
            A._sc_lu_today["n"][channel] = A._sc_lu_today["n"].get(channel, 0) + 1
        A._sc_said_chat_answer(said, msg, text, channel)
        direct = A._owner_told_directly(text)
        if direct and isinstance(msg.get("id"), int) and said.add(msg, state="open"):
            said.take([msg["id"]], direct[0], 0)        # she told them herself: nobody has to pass it on
            return
        if _sc_today_mod.MENTION_RE.search(text or ""):
            return
        rid = msg.get("reply_to")
        orig = A.store.get_by_id(rid) if isinstance(rid, int) else None
        said.add(msg, context=f"{orig.get('sender')}: {orig.get('text')}" if orig else "")
    elif sender.lower() not in ("scranton", "system"):
        ids = _sc_said_mod.cited_ids(text)
        if isinstance(msg.get("reply_to"), int):
            ids.append(msg["reply_to"])
        # The project manager answering her ("@Lu …") has dealt with what she said in the ten
        # minutes before: her bursts are read together and answered once.
        if _re.sub(r"-\d+$", "", sender.lower()) == A._mentions_from() and owner and _re.search(
                r"@" + _re.escape(owner) + r"(?![\w-])", text or "", _re.I):
            # 11-18: this used to settle everything she had said in the last ten minutes, so 151
            # of 156 showed "taken" while one page was sent back four times. An answer settles
            # her questions only; a change is taken when its #number is cited where it's assigned.
            ids += [it["id"] for it in said.open_items(channel)
                    if time.time() - it["ts"] <= 600 and _sc_said_mod.is_question(it["text"])]
        if ids:
            said.take(ids, sender, msg.get("id") if isinstance(msg.get("id"), int) else 0)
            # A result she can look at (a picture, and not a question or a plan) for something she
            # said: it now waits for her verdict in Activity. Words alone ("改好了") are not a result.
            import mcp_bridge
            # Only what is handed to HER: a picture one teammate passes to another ("@visualqa 请验",
            # a QA report to the PM) is their work in progress, not hers to judge (11-19: 9 of the
            # 12 cards on her list were these).
            if (isinstance(msg.get("id"), int) and msg.get("attachments") and A._is_delivery(msg)
                    and not mcp_bridge.STILL_GOING_RE.search(text or "") and A._for_owner(text)):
                # The instructions it opens with are the ones it answers; numbers further down are
                # context. 11-20: "@Lu 找到了：你 #20282 发的…  #21436 已记下… #21433 按 A" became
                # one card with three unrelated instructions and one pair of buttons.
                _m = A._LEAD_RE.match(text or "")
                _body = (text or "")[len(_m.group(0)) if _m else 0:]
                first = _sc_said_mod.cited_ids(_re.split(r"[。\n]", _body, maxsplit=1)[0][:80])
                if not A._ACK_RE.match(_body):
                    said.mark_done([i for i in ids if i in first] or (ids if not first else []), msg["id"], sender)


def _owner_told_directly(text: str) -> list[str]:
    """Teammates other than the project manager that the owner's message @s by name."""
    A = _app()
    via = A._mentions_from()
    agents = (A.config or {}).get("agents") or {}
    names = [n.lower() for n in _re.findall(r"@([\w-]+)", _re.sub(r"(?m)^>.*$", "", text or ""))]
    return [n for n in dict.fromkeys(names) if n in agents and n != via]


def sc_retold(sender: str, text: str) -> str:
    """The project manager passing on, in its own words, something the owner told a teammate
    herself. 11-19 21:51 she wrote "@visual @pm … 重新渲染…" and "@visual 先给我出一张视觉稿";
    at 21:53 the PM sent @visual a rewritten version with limits she never set ("只改人物与背景
    交界") and "出稿 @pm，我转 Lu". Returns the reason it is refused, or ""."""
    A = _app()
    base = _re.sub(r"-\d+$", "", str(sender or "").lower())
    if not base or base != A._mentions_from():
        return ""
    owner = str(A.room_settings.get("username") or "").lower()
    to = {n.lower() for n in _re.findall(r"@([\w-]+)", text or "")}
    for mid in _sc_said_mod.cited_ids(text or ""):
        m = A.store.get_by_id(mid) or {}
        if str(m.get("sender") or "").lower() != owner or time.time() - float(m.get("timestamp") or 0) > 6 * 3600:
            continue
        told = set(A._owner_told_directly(str(m.get("text") or ""))) & to
        body = _re.sub(r"@[\w-]+|#\d+|\s+", "", text or "")
        if told and len(body) > 40:
            who = sorted(told)[0]
            return (f"Error: not sent. {m.get('sender')} told @{who} this herself in #{mid}; @{who} has her own words and answers her directly, "
                    f"in that thread. Do not retell it, add limits she did not set, or ask for the result to come through you. "
                    f"If you only need to set order or a time, send one short line (e.g. \"@{who} #{mid} 先做这个，22:40 前\").")
    return ""


def _for_owner(text: str) -> bool:
    A = _app()
    owner = str(A.room_settings.get("username") or "").lower()
    return bool(owner and _re.search(r"@" + _re.escape(owner) + r"(?![\w-])", text or "", _re.I))


def _sc_said_chat_answer(said, msg: dict, text: str, channel: str) -> list[int]:
    """Her message in the chat that answers a result waiting on her "Done, to check" list takes it
    off the list: a reply to it, a quote of it, its #number, or a message to whoever made it."""
    A = _app()
    waiting = said.waiting_results(channel)
    if not waiting:
        return []
    body = _re.sub(r"(?m)^>.*$", "", text or "").strip()      # her own words, without what she quoted
    quoted = " ".join(_re.findall(r"(?m)^>\s?(.*)$", text or ""))
    direct, loose = [], []
    for rid, by in waiting.items():
        base = _re.sub(r"-\d+$", "", by.lower())
        res = A.store.get_by_id(rid) or {}
        probe = _re.sub(r"\s+", " ", _re.sub(r"@\S+", "", str(res.get("text") or ""))).strip()[:24]
        if (msg.get("reply_to") == rid or _re.search(rf"#{rid}(?!\d)", text or "")
                or (probe and len(probe) >= 12 and probe in _re.sub(r"\s+", " ", quoted.replace("\u200b", "")))):
            direct.append(rid)
        elif base and _re.search(r"@" + _re.escape(base) + r"(?![\w-])", body, _re.I):
            loose.append(rid)
    mid = msg.get("id") if isinstance(msg.get("id"), int) else 0
    if direct:
        # She pointed at the result itself: her words are the verdict.
        kind = "no" if A._CHAT_NO_RE.search(body) else "ok" if A._CHAT_OK_RE.search(body) else "seen"
        said.answered_in_chat(direct, kind, mid, body)
    if loose:
        # She wrote to whoever made it, after it: she has seen it and is dealing with it in the
        # chat. Off her list, but not counted as right or wrong: the message may be about
        # something else.
        said.answered_in_chat(loose, "seen", mid)
    return direct + loose


def _msg_card(mid) -> dict | None:
    """A message as Activity shows it: who, the words, the pictures."""
    A = _app()
    try:
        m = A.store.get_by_id(int(mid or 0))
    except (TypeError, ValueError):
        m = None
    if not m:
        return None
    return {"id": m.get("id"), "sender": m.get("sender"), "text": str(m.get("text") or "")[:1200], "time": m.get("timestamp"),
            "files": [{"name": str(a.get("name") or "file")[:80], "url": a.get("url")} for a in (m.get("attachments") or [])
                      if isinstance(a, dict) and str(a.get("url", "")).startswith("/uploads/")][:6]}


def _sc_checks() -> list[dict]:
    """Results waiting for her verdict, one entry per result message with every instruction it answers."""
    A = _app()
    said = A._sc_said()
    if said is None:
        return []
    by_result: dict[int, dict] = {}
    for it in said.to_check():
        if it["ch"] in A._paused_channels() or it["ch"] not in A.room_settings.get("channels", []):
            continue
        g = by_result.setdefault(int(it["done_msg"]), {"channel": it["ch"], "result": A._msg_card(it["done_msg"]), "by": it.get("done_by", ""),
                                                        "at": it.get("done_ts", 0), "asks": []})
        g["asks"].append({"id": it["id"], "text": str(it.get("text") or "")[:600], "rounds": int(it.get("rounds") or 0),
                          "files": (A._msg_card(it["id"]) or {}).get("files", [])})
    import mcp_bridge
    on_board = set()
    if mcp_bridge.BOARD is not None:
        with mcp_bridge.BOARD.lock:
            on_board = {int(r.get("msg") or 0) for rows in mcp_bridge.BOARD.data.values() for r in rows if r.get("state") == "waiting_lu"}
    return sorted((g for g in by_result.values() if g["result"] and A._for_owner(g["result"].get("text") or "")
                   and int(g["result"].get("id") or 0) not in on_board),
                  key=lambda g: -float(g["at"] or 0))


@router.post("/api/scranton/said/verdict")
async def scranton_said_verdict(request: Request):
    """Right: finished. Not right: the teammate who showed it gets her words back, with what is wrong."""
    A = _app()
    said = A._sc_said()
    body = await request.json()
    ok, note = bool(body.get("ok")), str(body.get("note") or "").strip()
    ids = [int(i) for i in (body.get("ids") or []) if str(i).isdigit()]
    if said is None or not ids:
        return JSONResponse({"error": "ids needed"}, status_code=400)
    back: dict[tuple, list[dict]] = {}
    done = []
    for i in ids:
        before = said.get(i)
        it = said.verdict(i, ok, note)
        if not it:
            continue
        done.append(i)
        if not ok and before:
            back.setdefault((it["ch"], int(before.get("done_msg") or 0), str(before.get("done_by") or "")), []).append(it)
    for (ch, result_id, who), items in back.items():
        who = _re.sub(r"-\d+$", "", who.lower()) or "pm"
        quotes = "\n".join(f"· #{it['id']}「{_sc_said_mod.body_of(it['text'])[:160]}」" + (f"（第 {it['rounds'] + 1} 次）" if it.get("rounds", 0) > 1 else "") for it in items)
        A.store.add("Scranton", f"@{who} Lu 看了 #{result_id}，说不对" + (f"：{note}" if note else "。") +
                  f"\n她的原话：\n{quotes}\n" + (A._REDO_TEXT if any(int(it.get("rounds") or 0) >= 2 for it in items) else
                  "照原话改；同一个项目里同类的地方（别的页、别的同类组件）有一样的问题就一起改，并列出改了哪几处。改完再交一次，带改前｜改后的图，并写上这几个编号。"), channel=ch,
                  reply_to=result_id if A.store.get_by_id(result_id) else None)
    return JSONResponse({"ok": True, "done": done})


def _project_channels() -> list:
    A = _app()
    return [c for c in A.room_settings.get("channels", []) if c not in ("general", A.SC_DM)]


def _sc_lu_wrote(channel: str, recount: bool = False) -> int:
    """How many messages Lu has written in this channel today (day starts 05:00)."""
    A = _app()
    d = _sc_today_mod.day_of()
    if A._sc_lu_today["day"] != d or recount:
        owner = str(A.room_settings.get("username") or "Lu").lower()
        start = time.time() - 86400
        n: dict = {}
        with A.store._lock:
            for m in A.store._messages[-6000:]:
                ts = float(m.get("timestamp") or 0)
                if ts >= start and _sc_today_mod.day_of(ts) == d and str(m.get("sender", "")).lower() == owner:
                    n[m.get("channel") or "general"] = n.get(m.get("channel") or "general", 0) + 1
        A._sc_lu_today.update(day=d, n=n)
    return int(A._sc_lu_today["n"].get(channel, 0))


def _quiet_channel(ch: str) -> bool:
    """No reminders here: Lu paused the project, or didn't pick it for today (11-17).
    11-18: she didn't see the morning question, so nothing was chased all day ("很多事情一直被卡住")
    while she wrote 190 messages in one channel. Until she answers, a channel she is plainly
    working in (3+ messages today) counts as picked."""
    A = _app()
    if ch in A._paused_channels():
        return True
    t = A._sc_today()
    if t.chosen() is None:
        return A._sc_lu_wrote(ch) < A.LU_WORKING_HERE
    return not t.active(ch)


def _sc_today_recent() -> list:
    """Project channels (no DMs), the ones Lu wrote in most recently first."""
    A = _app()
    owner = str(A.room_settings.get("username") or "Lu").lower()
    chans = [c for c in A._project_channels() if not c.startswith("dm-") and c not in A._paused_channels()]
    last: dict = {}
    with A.store._lock:
        for m in A.store._messages[-4000:]:
            if str(m.get("sender", "")).lower() == owner and m.get("channel") in chans:
                last[m["channel"]] = float(m.get("timestamp") or 0)
    return sorted(chans, key=lambda c: -last.get(c, 0))


def _sc_today_ask() -> None:
    A = _app()
    owner = str(A.room_settings.get("username") or "Lu")
    text, choices = _sc_today_mod.question(owner, A._sc_today_recent())
    if A.SC_DM not in A.room_settings.get("channels", []):
        A.room_settings.setdefault("channels", ["general"]).append(A.SC_DM)
        A._save_settings()
    A.store.add("Scranton", text, msg_type="decision", channel=A.SC_DM,
              metadata={"choices": choices, "resolved": False, "today_ask": True})


def _sc_today_is_for_scranton(msg: dict) -> bool:
    """Lu's click on another Scranton card (the 98 % quota question) also posts "@Scranton A：…":
    that one is not about today's projects."""
    A = _app()
    rid = msg.get("reply_to")
    orig = A.store.get_by_id(rid) if isinstance(rid, int) else None
    if orig and orig.get("type") == "decision":
        return bool((orig.get("metadata") or {}).get("today_ask"))
    return True


def _sc_today_set(text: str, tell_pm: bool = True) -> str:
    """Apply what Lu wrote or clicked. Returns the line Scranton answers with."""
    A = _app()
    kind, chans = _sc_today_mod.parse(text, A._project_channels())
    t = A._sc_today()
    if kind == "all":
        t.choose([], all_=True)
    elif kind == "none":
        t.choose([])
    elif kind in ("set", "add"):
        chans = t.choose(chans, add=(kind == "add"))
    elif kind == "same":
        prev = t.last()
        if prev is None:
            return "还没有上次选过的项目。" + _sc_today_mod.help_text(t.chosen(), [c for c in A._project_channels() if not c.startswith("dm-")])
        kind = "all" if prev[0] else "set"
        chans = t.choose(prev[1], all_=prev[0])
    elif kind == "keep" and t.chosen() is not None:
        st = t.chosen()
        return "对，没选的项目今天不提醒、不 @ 人。" + (
            "今天：所有项目。" if st[0] else f"今天只做：{'、'.join(st[1]) or '（没有）'}。")
    else:
        return _sc_today_mod.help_text(t.chosen(), [c for c in A._project_channels() if not c.startswith("dm-")])
    out = _sc_today_mod.confirm(kind, chans)
    if tell_pm and kind != "none" and "pm" in ((A.config or {}).get("agents") or {}):
        owner = str(A.room_settings.get("username") or "Lu")
        what = "所有项目" if kind == "all" else "、".join(chans)
        ch = chans[0] if chans and not chans[0].startswith("dm-") else A._pm_channel()
        A.store.add("Scranton", f"@pm {owner} 今天只做：{what}。只给这些项目派活；其他项目今天不派活、不 @ 人，"
                              f"有要 {owner} 定的事攒着。把这些项目里要 {owner} 定的事一次列给 @{owner}（A/B 选项）。", channel=ch)
    return out


@router.post("/api/scranton/channel/pause")
async def scranton_channel_pause(request: Request):
    """Lu, 11-16: a project she put aside gets no reminders and nobody is woken for it."""
    A = _app()
    body = await request.json()
    ch = str(body.get("channel") or "")
    if not ch or ch.startswith("dm-"):
        return JSONResponse({"ok": False}, status_code=400)
    cur = A._paused_channels()
    (cur.add if body.get("paused") else cur.discard)(ch)
    A.room_settings["paused_channels"] = sorted(cur)
    A._save_settings()
    A.store.add("Scranton", ("这个项目先放一放：不再发提醒，也不为它叫醒谁。恢复时在频道概览里点 Resume。"
                           if body.get("paused") else "@pm 这个项目恢复了。看 Your asks，按现在的优先级重新排。"), channel=ch)
    return JSONResponse({"ok": True, "paused": ch in cur})


_SAID_STUCK = _re.compile(r"(卡在|blocked|没在做|没法做|做不了|等 ?Lu|等你|没有可接|没有原稿)", _re.I)


def _said_stuck(ch: str, h: str, row: dict) -> bool:
    """The teammate already said, after its last nudge, that this row is stuck and why (12-07: video
    said "卡在源文件…请记为 blocked" and got nudged again 30 minutes later). Waiting on someone else
    is the PM's to sort out, not a reason to wake it again."""
    A = _app()
    try:
        since = max(float(row.get("poked") or 0), float(row.get("due_poked") or 0))
        rid = str(row.get("id"))
        for m in reversed(A.store.get_recent(120, channel=ch)):
            if float(m.get("timestamp") or 0) <= since:
                break
            if str(m.get("sender") or "").split("-")[0] != h:
                continue
            t = str(m.get("text") or "")
            if _SAID_STUCK.search(t[:200]) and _re.search(rf"行\s?{rid}(?!\d)", t[:120]):
                return True
    except Exception:
        return False
    return False


def _sc_idle_pokes(board, now: float) -> list[tuple[str, str, int | None, str]]:
    """Lu, 11-12: a row said 在做 while the teammate sat at its prompt (it said "转入定帧任务" and its
    turn ended; nobody woke it). Running, quiet for 15+ min, with a 在做 row: poke it once per 30 min.
    Returns (channel, handle, reply_to, text)."""
    A = _app()
    import mcp_bridge
    out = []
    with board.lock:
        for ch, rows in board.data.items():
            if A._quiet_channel(ch):
                continue
            for r in rows:
                h = str(r.get("who") or "")
                if r.get("state") != "doing" or h not in (A.config or {}).get("agents", {}):
                    continue
                names = [n for n in list(mcp_bridge._presence) if n.split("-")[0] == h]
                if not names or any(mcp_bridge._activity.get(n) for n in names):
                    continue
                if not any(now - mcp_bridge._presence.get(n, 0) < 90 for n in names):
                    continue   # not running: that's for the PM, not a poke
                quiet = min((A._sc_idle_since.get(n, now) for n in names), default=now)
                if now - quiet < A.IDLE_POKE_MIN * 60 or now - float(r.get("poked") or 0) < 1800:
                    continue
                # At most twice per row until someone changes it (11-13: 40 pokes in one night, most to
                # people waiting on someone else, each one a paid wake-up).
                if float(r.get("poked") or 0) < float(r.get("at") or 0):
                    r["pokes"] = 0
                if r.get("poked") and _said_stuck(ch, h, r):
                    continue
                if int(r.get("pokes") or 0) >= 2:
                    continue
                r["poked"] = now
                r["pokes"] = int(r.get("pokes") or 0) + 1
                r["due_poked"] = now        # 12-07: the due-time poke said the same thing in the same minute
                mins = int((now - quiet) // 60)
                out.append((ch, h, r.get("msg") if isinstance(r.get("msg"), int) else None,
                            f"@{h} Your asks 上「{str(r.get('ask', ''))[:50]}」还是在做，你已经停了 {mins} 分钟。"
                            f"接着做；做不了就一句话说卡在哪。"))
        if out:
            board._save()
    return out


def _sc_due_pokes(board, now: float) -> list[tuple[str, str, int | None, str]]:
    """A row's promised time has passed and whoever holds it sits at its prompt: wake it. 11-20
    night: the developer finished one row at 03:12 and stopped; the next one, promised for 03:00,
    was not started until 07:05, when something unrelated woke it. Nothing watched a promised
    time on the board, and the notes that do go to the project manager are held from 23:00 to
    07:00. Runs at night too: a time the team gave Lu is the one thing worth a wake-up.
    At most twice per promised time, 30 minutes apart."""
    A = _app()
    import mcp_bridge, scranton_board
    out = []
    with board.lock:
        for ch, rows in board.data.items():
            if A._quiet_channel(ch):
                continue
            for r in rows:
                h = str(r.get("who") or "")
                if r.get("state") not in ("todo", "doing") or h not in (A.config or {}).get("agents", {}):
                    continue
                t = scranton_board.due_ts(r)
                if not t or not (600 <= now - t <= 8 * 3600):
                    continue
                names = [n for n in list(mcp_bridge._presence) if n.split("-")[0] == h]
                if not names or any(mcp_bridge._activity.get(n) for n in names):
                    continue
                if not any(now - mcp_bridge._presence.get(n, 0) < 90 for n in names):
                    continue
                quiet = min((A._sc_idle_since.get(n, now) for n in names), default=now)
                if now - quiet < 600 or int(r.get("due_pokes") or 0) >= 2 or now - float(r.get("due_poked") or 0) < 1800:
                    continue
                if r.get("due_poked") and _said_stuck(ch, h, r):
                    continue
                r["due_poked"] = now
                r["due_pokes"] = int(r.get("due_pokes") or 0) + 1
                r["poked"] = now            # one nudge per row per half hour, not two (#30073 + #30075)
                out.append((ch, h, r.get("msg") if isinstance(r.get("msg"), int) else None,
                            f"@{h} 行 {r.get('id')}「{str(r.get('ask', ''))[:50]}」说好交 {r.get('due')}，已经过了 {int((now - t) // 60)} 分钟，"
                            f"你现在停着。现在接着做这一行，做完照常交；做不了就一句话说卡在哪。"))
        if out:
            board._save()
    return out


def _row_checker(r: dict) -> str:
    """Who has to act on a 等 QA row. The row's owner is usually whoever built it, so read the note
    for the checker named there (待 visualqa / 等 legal); visual QA when none is named."""
    A = _app()
    who = str(r.get("who") or "").lower()
    if who in A._CHECKERS:
        return who
    text = (str(r.get("note") or "") + " " + str(r.get("ask") or "")).lower()
    named = [c for c in A._CHECKERS if _re.search(rf"(?<![a-z]){c}(?![a-z])", text)]
    return named[-1] if named else "visualqa"   # the last one named is the one still to come


def _sc_check_pokes(board, now: float) -> list[tuple[str, str, int | None, str]]:
    """Lu, 11-18: two rows sat in 等 QA for 4.8 hours past their time and nobody was told: the idle
    poke only looks at 在做, and the 4-hour note goes to the project manager (and not at night).
    A 等 QA row untouched for 30 minutes wakes its checker, at most twice per row until it changes."""
    A = _app()
    out = []
    agents = (A.config or {}).get("agents", {})
    with board.lock:
        for ch, rows in board.data.items():
            if A._quiet_channel(ch):
                continue
            for r in rows:
                if r.get("state") != "waiting_qa":
                    continue
                at = float(r.get("at") or 0)
                if now - at < A.CHECK_WAIT_MIN * 60 or now - float(r.get("poked") or 0) < 3600:
                    continue
                h = A._row_checker(r)
                if h not in agents:
                    continue
                if float(r.get("poked") or 0) < at:
                    r["pokes"] = 0
                if int(r.get("pokes") or 0) >= 2:
                    continue
                r["poked"] = now
                r["pokes"] = int(r.get("pokes") or 0) + 1
                mins = int((now - at) // 60)
                out.append((ch, h, r.get("msg") if isinstance(r.get("msg"), int) else None,
                            f"@{h} 行 {r.get('id')}「{str(r.get('ask', ''))[:50]}」等你验了 {mins} 分钟。"
                            f"现在验：过了或没过都用 chat_board 改这一行；轮不到你验就一句话说该谁。"))
        if out:
            board._save()
    return out


async def _sc_board_tick() -> None:
    """Your asks: PR merged → row live; rows untouched for 4 h and people over 5 rows → one note to the PM."""
    A = _app()
    import mcp_bridge, scranton_board
    if mcp_bridge.BOARD is None:
        return
    for ch, h, reply_to, text in (A._sc_idle_pokes(mcp_bridge.BOARD, time.time()) + A._sc_check_pokes(mcp_bridge.BOARD, time.time())
                                  + A._sc_due_pokes(mcp_bridge.BOARD, time.time())):
        A.store.add("Scranton", text, channel=ch, reply_to=reply_to)
    for ch, text in A._sc_lessons_tick():
        A.store.add("Scranton", text, channel=ch)
    for ch, text, mid in A._sc_unanswered_pokes(time.time()):
        A.store.add("Scranton", text, channel=ch, reply_to=mid)
    reps = await asyncio.to_thread(scranton_board.housekeeping, mcp_bridge.BOARD, A._pr_state, None, A._paused_channels())
    # What Lu said that nobody took for 15 minutes: one note to the PM per channel, at most every 45.
    said, via = A._sc_said(), A._mentions_from()
    if said is not None and via:
        owner = str(A.room_settings.get("username") or "Lu")
        for ch in {it["ch"] for it in said.open_items()}:
            if A._quiet_channel(ch) and not ch.startswith("dm-"):
                continue
            items = said.due_note(ch)
            if items:
                A.store.add("Scranton", _sc_said_mod.note_text(owner, items, via), channel=ch)
    night = time.localtime().tm_hour >= 23 or time.localtime().tm_hour < 7
    for ch, rep in reps.items():
        if A._quiet_channel(ch):
            continue   # merged PRs above still turn rows live; only the note to the PM is held
        # Night: no "update the board" notes. They wake the project manager, who runs on Claude
        # (11-12 night: 15 of them; Claude went 87 % → 98 % in a day). The rows stay marked stale.
        if night:
            continue
        if rep["stale"] or rep.get("overloaded"):
            text = scranton_board.nudge_text(rep, A._label_of)
            if text:
                A.store.add("Scranton", text, channel=ch)


async def _sc_due_loop():
    """Once a minute: anyone past their '交 HH:MM' with nothing delivered → tell the PM once.
    Every 10 minutes: tidy the asks board (merged PRs, stale rows)."""
    A = _app()
    await asyncio.sleep(30)
    tick = 0
    while True:
        tick += 1
        if A._team_paused():          # no nudges, no overdue notes, no merge-card reminders while paused
            await asyncio.sleep(60)
            continue
        if tick % 10 == 1:
            try:
                await A._sc_board_tick()
            except Exception:
                A._log_rate_limited("board tick failed")
            try:
                await A._sc_monthly_post_tick()
            except Exception:
                A._log_rate_limited("monthly post failed")
            try:
                await A._sc_merge_card_tick()
            except Exception:
                A._log_rate_limited("merge card tick failed")
        try:
            for h, it in A._sc_due_book().overdue():
                if A._quiet_channel(it.get("channel") or ""):
                    continue
                A.store.add("Scranton", A._sc_due_text(h, it), channel=it.get("channel") or "general",
                          reply_to=it.get("id") if isinstance(it.get("id"), int) else None)
                await A._broadcast_json({"type": "scranton_due", "items": A._sc_due_book().public()})
        except Exception:
            A._log_rate_limited("due check failed")
        await asyncio.sleep(60)


@router.get("/api/scranton/board")
async def scranton_board_get(channel: str = "general"):
    A = _app()
    import mcp_bridge, scranton_board
    if mcp_bridge.BOARD is None:
        return JSONResponse({"rows": [], "summary": ""})
    rows = mcp_bridge.board_view(channel)
    moved = A._row_moved(channel)
    rows = [dict(r, moved=max(float(r.get("at") or 0), moved.get(int(r.get("id") or 0), 0.0))) for r in rows]
    return JSONResponse({"rows": rows, "summary": scranton_board.summary(rows) if rows else "",
                         "states": scranton_board.STATE_ZH, "paused": channel in A._paused_channels(),
                         # minutes each teammate has been quiet, so "idle" is said only when it is true
                         "quiet": {_re.sub(r"-\d+$", "", n.lower()): int((time.time() - t) // 60) for n, t in A._sc_idle_since.items()}})
