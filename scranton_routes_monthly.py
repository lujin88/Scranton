"""Monthly review routes (Lu, 12-03): sent-back rate, her corrections and nudges per teammate and model.

Split out of app.py (12-04). The server's state (config, store, room settings) lives in app and is set at
startup, so it is read from there at call time: tests that patch app.store still reach these functions."""
import asyncio
import json
import logging
import re
import time
from pathlib import Path

from safe_io import atomic_write

from fastapi import APIRouter
from fastapi.responses import JSONResponse

import scranton_monthly as mo
import scranton_tokens

log = logging.getLogger(__name__)
router = APIRouter()
_monthly_jobs: dict = {}


def _app():
    import app
    return app



def _monthly_dir() -> Path:
    A = _app()
    return Path((A.config or {}).get("server", {}).get("data_dir", "./data")) / "monthly"


def _monthly_team() -> dict:
    A = _app()
    return {n: a for n, a in (A.config or {}).get("agents", {}).items()}


def _monthly_compute(month: str) -> dict:
    """The review for one month. A month that is over is written to data/monthly/ and read from there."""
    A = _app()
    f = _monthly_dir() / f"{month}.json"
    start, end = mo.month_bounds(month)
    if f.exists():
        try:
            out = json.loads(f.read_text("utf-8"))
            # the numbers are kept; the lines follow today's rules
            out["lines"] = mo.summary_lines(out, out.get("prev"))
            return out
        except (OSError, ValueError, KeyError, TypeError):
            pass
    owner = str(A.room_settings.get("username") or A.config.get("team", {}).get("owner", "Lu"))
    msgs = A.store.get_since(-1)
    days = max(1, min(62, int((time.time() - start) // 86400) + 1))
    try:
        tok = scranton_tokens.build(msgs, _monthly_team(), owner, days)
        agent_days = tok.get("agent_days") or {}
    except Exception as e:  # noqa: BLE001
        log.warning("monthly: token logs unreadable: %s", e)
        agent_days = {}
    cur = mo.build(msgs, _monthly_team(), owner, start, end, agent_days)
    pm = mo.previous_month(month)
    pf = _monthly_dir() / f"{pm}.json"
    try:
        prev = json.loads(pf.read_text("utf-8")) if pf.exists() else \
            mo.build(msgs, _monthly_team(), owner, *mo.month_bounds(pm), agent_days)
    except (OSError, ValueError):
        prev = None
    out = {"month": month, **cur, "lines": mo.summary_lines(cur, prev),
           "prev": {"month": pm, "teammates": [{k: r.get(k) for k in ("name", "return_pct", "reviewed", "models")}
                                               for r in (prev or {}).get("teammates") or []]},
           "made_at": time.time(), "final": time.time() >= end}
    if out["final"]:
        try:
            _monthly_dir().mkdir(parents=True, exist_ok=True)
            from safe_io import atomic_write
            atomic_write(f, json.dumps(out, ensure_ascii=False))
        except Exception as e:  # noqa: BLE001
            log.warning("monthly: could not keep %s: %s", month, e)
    return out


@router.get("/api/scranton/monthly")
async def scranton_monthly(month: str = ""):
    if not re.fullmatch(r"\d{4}-\d{2}", month or ""):
        month = time.strftime("%Y-%m")
    task = _monthly_jobs.get(month)

    def stale(t) -> bool:
        if t is None:
            return True
        if not t.done():
            return False
        if t.cancelled() or t.exception() is not None:
            return True
        r = t.result()
        return not r.get("final") and time.time() - r.get("made_at", 0) > 300   # this month: redo after 5 min
    if stale(task):
        task = _monthly_jobs[month] = asyncio.create_task(asyncio.to_thread(_monthly_compute, month))
    try:
        return JSONResponse(await asyncio.wait_for(asyncio.shield(task), 6))
    except asyncio.TimeoutError:
        return JSONResponse({"pending": True})
    except Exception as e:  # noqa: BLE001
        log.warning("monthly review failed: %s", e)
        return JSONResponse({"error": str(e)[:200]})


async def _sc_monthly_post_tick():
    """On the 1st from 09:00, post last month's review once in #general (no teammate is woken)."""
    A = _app()
    now = time.localtime()
    if now.tm_mday != 1 or now.tm_hour < 9:
        return
    month = mo.previous_month(time.strftime("%Y-%m"))
    marker = _monthly_dir() / "posted.json"
    try:
        posted = json.loads(marker.read_text("utf-8")) if marker.exists() else []
    except (OSError, ValueError):
        posted = []
    if month in posted:
        return
    data = await asyncio.to_thread(_monthly_compute, month)
    lines = data.get("lines") or []
    d = (data.get("you") or {}).get("decisions") or {}
    head = f"{month} 月度回顾（按队友、按模型）："
    body = "\n".join(f"{i}. {ln}" for i, ln in enumerate(lines, 1)) if lines else "没有需要改的：没有哪个队友打回率或纠正明显偏高。"
    tail = (f"\n你这个月：选了 {d.get('choice', 0)} 次方案、回了 {d.get('merge', 0)} 次「合」、"
            f"提了 {d.get('feedback', 0)} 次修改意见、催了 {d.get('nudge', 0)} 次。完整表：Report → Monthly。")
    A.store.add("Scranton", head + "\n" + body + tail, msg_type="system", channel="general")
    _monthly_dir().mkdir(parents=True, exist_ok=True)
    atomic_write(marker, json.dumps(posted + [month]))


