"""PR state for Activity: which PRs are open, merged or waiting, read from GitHub.

Split out of app.py (12-04). The server's state lives in app and is set at startup, so it is read
from there at call time (A = app): tests that patch app.<name> still reach this code."""
from fastapi import APIRouter
from fastapi.requests import Request
from fastapi.responses import JSONResponse
import asyncio
import scranton_quota as _sc_quota
import scranton_report as _sc_report
import scranton_tokens as _sc_tokens
import shutil as _shutil_pr
import subprocess as _sp_pr
import time as _time_pr

router = APIRouter()


def _app():
    import app
    return app


def _pr_state(url: str):
    A = _app()
    now = _time_pr.time()
    hit = A._pr_cache.get(url)
    if hit and now - hit[1] < (A._PR_TTL.get(hit[0], 180) if hit[0] else 600):
        return hit[0]
    if now < A._pr_backoff_until[0] or not _shutil_pr.which("gh"):
        return hit[0] if hit else None
    try:
        r = _sp_pr.run(["gh", "pr", "view", url, "--json", "state", "-q", ".state"],
                       capture_output=True, text=True, timeout=15)
    except Exception:
        return hit[0] if hit else None
    out = (r.stdout or "").strip().upper()
    if r.returncode != 0 or out not in ("OPEN", "MERGED", "CLOSED"):
        err = (r.stderr or "").lower()
        if any(k in err for k in ("rate limit", "403", "429", "suspended", "abuse")):
            A._pr_backoff_until[0] = now + 1800   # harness rule: GitHub said stop, so stop for a while
            A.log.warning("PR state: GitHub refused (%s); not asking again for 30 min", err.strip()[:120])
        elif not hit:
            A._pr_cache[url] = (None, now)   # no access / no such PR: don't ask GitHub again for 10 min
        return hit[0] if hit else None
    A._pr_cache[url] = (out, now)
    return out


@router.get("/api/scranton/pr-state")
async def scranton_pr_state(request: Request):
    A = _app()
    urls = [u for u in request.query_params.getlist("u") if A._PR_URL.match(u)][:20]
    sem = asyncio.Semaphore(4)   # a few at a time: one bot account for every agent (harness rule)

    async def one(u):
        async with sem:
            return await asyncio.to_thread(_pr_state, u)
    try:
        got = await asyncio.wait_for(asyncio.gather(*(one(u) for u in urls)), 25)
    except asyncio.TimeoutError:
        got = [(A._pr_cache.get(u) or (None,))[0] for u in urls]
    return JSONResponse(dict(zip(urls, got)))


# ---------------------------------------------------------------- PRs waiting to be merged (Lu, 12-12)
# 「每次都散落在一块，又不给我链接，我就搞不太清楚」: one list in Activity, each PR a link.
_merge_cache = {"at": 0.0, "items": []}
_LU_MERGES_RX = None


def _to_merge_now() -> list:
    import json as _json
    import re as _re2
    A = _app()
    owner = str((A.config.get("team") or {}).get("github_owner") or "lujin88")
    if _time_pr.time() < A._pr_backoff_until[0] or not _shutil_pr.which("gh"):
        return _merge_cache["items"]
    try:
        r = _sp_pr.run(["gh", "search", "prs", "--owner", owner, "--state", "open", "--limit", "40",
                        "--json", "url,title,repository,updatedAt,createdAt,labels,body,number,isDraft"],
                       capture_output=True, text=True, timeout=20)
    except Exception:
        return _merge_cache["items"]
    if r.returncode != 0:
        err = (r.stderr or "").lower()
        if any(k in err for k in ("rate limit", "403", "429", "suspended", "abuse")):
            A._pr_backoff_until[0] = _time_pr.time() + 1800
        return _merge_cache["items"]
    try:
        rows = _json.loads(r.stdout or "[]")
    except ValueError:
        return _merge_cache["items"]
    lu_rx = _re2.compile(r"由\s*Lu\s*合|Lu\s*合|只由\s*Lu|Lu merges|等你合|要你来合")
    out = []
    for p in rows:
        if p.get("isDraft"):
            continue
        labels = [str((l or {}).get("name") or "") for l in (p.get("labels") or [])]
        title = str(p.get("title") or "")
        body = str(p.get("body") or "")
        yours = bool(lu_rx.search(body) or title.startswith("执行：") or "design" in labels)
        if "hold" in labels:
            continue
        first = next((l.strip() for l in body.splitlines() if l.strip() and not l.startswith(("#", "🤖", "http"))), "")
        out.append({"url": p.get("url"), "title": title[:120], "repo": str((p.get("repository") or {}).get("name") or ""),
                    "number": p.get("number"), "updated": p.get("updatedAt"), "created": p.get("createdAt"),
                    "yours": yours, "what": first[:160]})
    out.sort(key=lambda x: (not x["yours"], str(x.get("created") or "")))
    return out


@router.get("/api/scranton/to-merge")
async def scranton_to_merge():
    now = _time_pr.time()
    if now - _merge_cache["at"] > 600:          # one search every 10 minutes: one bot account for everyone
        _merge_cache["items"] = await asyncio.to_thread(_to_merge_now)
        _merge_cache["at"] = now
    return JSONResponse({"items": _merge_cache["items"]})


@router.get("/api/scranton/report")
async def scranton_report(days: int = 7):
    A = _app()
    days = max(1, min(int(days), 31))
    owner = str(A.room_settings.get("username") or A.config.get("team", {}).get("owner", "Lu"))
    team = {n: a for n, a in A.config.get("agents", {}).items()}
    msgs = A.store.get_since(-1)
    # Same answer for a minute unless a message or the estimate changed: the page re-asks often.
    _s = A._sc_said()
    key = (days, owner, len(msgs), msgs[-1]["id"] if msgs else -1, _sc_report.settings().get("minutes_per_pr"),
           _s.first_time(days)["judged"] if _s is not None else 0)
    hit = A._report_cache.get("v")
    import time as _t
    if hit and hit[0] == key and _t.time() - hit[1] < 60:
        return JSONResponse(hit[2])
    data = await asyncio.to_thread(_sc_report.build, msgs, team, owner, days)
    said = A._sc_said()
    data["checked"] = said.first_time(days) if said is not None else {"judged": 0, "first": 0, "by": []}
    A._report_cache["v"] = (key, _t.time(), data)
    return JSONResponse(data)


def _report_changes() -> list:
    A = _app()
    cur = [c for c in A.room_settings.get("report_changes", []) if isinstance(c, dict)]
    seeded = set(A.room_settings.get("report_changes_seeded", []))
    new = [c for c in A._SEEDED_CHANGES if c["id"] not in seeded]
    if new:
        have = {c.get("id") for c in cur}
        cur += [dict(c) for c in new if c["id"] not in have]
        A.room_settings["report_changes"] = sorted(cur, key=lambda c: c.get("at", 0))[-40:]
        A.room_settings["report_changes_seeded"] = sorted(seeded | {c["id"] for c in new})
        A._save_settings()
    return A.room_settings.get("report_changes", [])


@router.get("/api/scranton/report/changes")
async def scranton_report_changes_get():
    return JSONResponse({"changes": _report_changes()})


@router.get("/api/scranton/report/trend")
async def scranton_report_trend(days: int = 14):
    A = _app()
    days = max(3, min(int(days), 31))
    team = {n: a for n, a in A.config.get("agents", {}).items()}
    series = await asyncio.to_thread(_sc_tokens.daily, A.store.get_since(-1), team, days)
    return JSONResponse({"days": series, "changes": _report_changes()})


@router.post("/api/scranton/report/changes")
async def scranton_report_changes(request: Request):
    """Record a change Lu picked: {id, title, key, at (ms)}. Same id again replaces it."""
    A = _app()
    try:
        body = await request.json()
    except Exception:
        body = None
    items = body.get("items") if isinstance(body, dict) else None
    if not isinstance(items, list):
        return JSONResponse({"error": "expected {items: [...]}"}, status_code=400)
    cur = {c.get("id"): c for c in _report_changes() if isinstance(c, dict)}
    for it in items[:20]:
        if not isinstance(it, dict) or not str(it.get("id") or "").strip():
            continue
        try:
            at = int(it.get("at") or 0)
        except (TypeError, ValueError):
            continue
        cid = str(it["id"])[:60]
        if cid in cur and it.get("merge_only"):
            continue   # a browser's old local pick doesn't overwrite what the server has
        cur[cid] = {"id": cid, "title": str(it.get("title") or cid)[:120], "key": str(it.get("key") or "")[:2],
                    "at": at, "by": str(it.get("by") or "Lu")[:20]}
    A.room_settings["report_changes"] = sorted(cur.values(), key=lambda c: c["at"])[-40:]
    A._save_settings()
    return JSONResponse({"changes": A.room_settings["report_changes"]})


def _visual_brief_to(channel: str) -> str:
    """The designer a visual brief written in this channel goes to (Lu, 12-02: "我是@项目经理还是…")."""
    A = _app()
    team = (A.config or {}).get("team", {})
    vb = team.get("visual_brief") or {}
    agents_cfg = (A.config or {}).get("agents", {})
    pick = (vb.get("channels") or {}).get(channel)
    if not pick and channel in ((team.get("low_priority") or {}).get("channels") or []):
        pick = vb.get("low_priority")
    pick = pick or vb.get("default") or "visual"
    return pick if pick in agents_cfg else ("visual" if "visual" in agents_cfg else "pm")


def _motion_brief_to(channel: str) -> str:
    """The motion designer for this channel: the intern on low-priority projects (Lu, 11-26), else motion."""
    A = _app()
    team = (A.config or {}).get("team", {})
    agents_cfg = (A.config or {}).get("agents", {})
    low = channel in ((team.get("low_priority") or {}).get("channels") or [])
    for pick in (["motionintern"] if low else []) + ["motion", "visual", "pm"]:
        if pick in agents_cfg:
            return pick
    return "pm"


@router.get("/api/scranton/visual-brief")
async def scranton_visual_brief(channel: str = "general", kind: str = ""):
    return JSONResponse({"to": _motion_brief_to(channel) if kind == "motion" else _visual_brief_to(channel)})


@router.get("/api/scranton/usage/plans")
async def scranton_usage_plans():
    """Plan windows (how full, when they reset) as Agent Monitor last read them."""
    A = _app()
    usage_file = _sc_quota.settings(A.config).get("usage_file") or _sc_quota.DEFAULTS["usage_file"]
    return JSONResponse({"plans": await asyncio.to_thread(_sc_quota.plan_windows, usage_file)})


@router.get("/api/scranton/report/tokens")
async def scranton_report_tokens(days: int = 7, shape: int = 0):
    """Tokens from Claude Code / Codex session logs on this Mac, per teammate and per task."""
    A = _app()
    if shape:   # diagnostics: kinds of Codex log lines that carry a sender (no content)
        return JSONResponse(await asyncio.to_thread(_sc_tokens.codex_shape))
    days = max(1, min(int(days), 31))
    last = A._tok_last.get(days)
    if last and _time_pr.time() - last[0] < 120:
        return JSONResponse(last[1])
    task = A._tok_jobs.get(days)
    if task is None or task.done():
        owner = str(A.room_settings.get("username") or A.config.get("team", {}).get("owner", "Lu"))
        team = {n: a for n, a in A.config.get("agents", {}).items()}

        async def run():
            t0 = _time_pr.time()
            data = await asyncio.to_thread(_sc_tokens.build, A.store.get_since(-1), team, owner, days)
            data = {**data, "took_s": round(_time_pr.time() - t0, 1)}
            A._tok_last[days] = (_time_pr.time(), data)
            return data
        task = A._tok_jobs[days] = asyncio.create_task(run())
    try:
        # first read of big logs can take a while: don't hold the request (or the page) on it
        return JSONResponse(await asyncio.wait_for(asyncio.shield(task), 6))
    except asyncio.TimeoutError:
        if last:
            return JSONResponse({**last[1], "stale": True})
        return JSONResponse({"pending": True})
    except Exception as e:  # noqa: BLE001
        A.log.warning("token report failed: %s", e)
        return JSONResponse({"available": False, "error": str(e)[:200]})
