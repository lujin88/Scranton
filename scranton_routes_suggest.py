"""POST /api/scranton/suggest: what Lu would most likely send next (scranton_suggest.py)."""
from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

import scranton_suggest

router = APIRouter()


def _app():
    import app
    return app


@router.post("/api/scranton/suggest")
async def scranton_suggest_next(request: Request):
    A = _app()
    try:
        body = await request.json()
    except ValueError:
        body = {}
    channel = str(body.get("channel") or "general")
    rt = body.get("reply_to")
    reply_to = int(rt) if isinstance(rt, (int, str)) and str(rt).isdigit() else None
    owner = str(A.room_settings.get("username") or (A.config or {}).get("team", {}).get("owner", "Lu"))
    labels = {k: str(v.get("label") or k) for k, v in ((A.config or {}).get("agents") or {}).items()}
    out = await scranton_suggest.suggest(A.store, A.config or {}, channel, reply_to, owner, labels)
    return JSONResponse(out)


@router.get("/api/scranton/approved")
async def scranton_approved(q: str = "", limit: int = 30):
    """What Lu approved, newest first, with the kept files (scranton_approved.py)."""
    A = _app()
    return JSONResponse({"items": A._sc_shelf().search(q, limit=max(1, min(int(limit), 200)))})
