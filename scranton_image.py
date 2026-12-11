"""Pictures with Google's Nano Banana 3 (Lu, 12-10: 「做图的话用 AI Studio … 也不用叫实习生了，
当成是正常使用就行」).

A teammate calls `make_image` (MCP tool) with what to draw, optionally pictures to start from; the
picture comes back as a PNG on this Mac, ready for chat_send(image_path=...).

- Lu's own key, saved in Settings → Connections (data/keys/google-image, 0600). It is read here, in
  Scranton's process, and sent only to Google in a header: never on a command line, never in a reply.
- Pay per picture, so every call is written to data/image-spend.jsonl with what it cost, and a call
  that would go over the day's limit (Lu sets it; $2 to start) is refused before anything is sent.
- Prices are per picture at each size (Gemini API, 12-2026, felloai.com/nano-banana-3, to be checked
  against Google's own price page). Nothing here reads Google's bill: the ledger is Scranton's own count.
"""
from __future__ import annotations

import base64
import json
import mimetypes
import os
import re
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).parent
KEY_FILE = ROOT / "data" / "keys" / "google-image"
SETTINGS_FILE = ROOT / "data" / "image-gen.json"
LEDGER = ROOT / "data" / "image-spend.jsonl"
OUT_DIR = ROOT / "data" / "images"

MODEL = "gemini-nano-banana-3"
API = "https://generativelanguage.googleapis.com/v1/models/{model}:generateContent"
PRICE = {"1K": 0.0336, "2K": 0.0504, "4K": 0.113, "8K": 0.3402}
SIZES = tuple(PRICE)
ASPECTS = ("1:1", "1:4", "1:8", "2:3", "3:2", "3:4", "4:1", "4:3", "4:5", "5:4", "8:1", "9:16", "16:9", "21:9")
BACKGROUNDS = ("auto", "opaque", "transparent")
MAX_INPUTS = 14
MAX_INPUT_MB = 20
DEFAULT_DAILY_USD = 2.0
DEFAULT_WHO = ("visual", "visual2", "visintern", "motion", "motionintern", "video")
TIMEOUT = 300        # 4K with layers can take minutes
_KEY_RX = re.compile(r"^[A-Za-z0-9_\-.]{30,200}$")
_lock = threading.Lock()   # one spend check + record at a time, so two calls can't both squeeze under the limit


# ---------------------------------------------------------------- key
def get_key() -> str:
    try:
        return KEY_FILE.read_text("utf-8").strip()
    except OSError:
        return ""


def set_key(key: str) -> str:
    """Save (or, empty, remove) Lu's Google key. Returns an error or ""."""
    key = (key or "").strip()
    if not key:
        try:
            KEY_FILE.unlink()
        except FileNotFoundError:
            pass
        return ""
    if not _KEY_RX.match(key):
        return "That doesn't look like a Google API key (copy it from AI Studio → Get API key; it usually starts with AIza)."
    KEY_FILE.parent.mkdir(parents=True, exist_ok=True)
    os.chmod(KEY_FILE.parent, 0o700)
    tmp = KEY_FILE.with_suffix(".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        f.write(key + "\n")
    os.replace(tmp, KEY_FILE)
    os.chmod(KEY_FILE, 0o600)
    return ""


# ---------------------------------------------------------------- settings
def settings() -> dict:
    try:
        d = json.loads(SETTINGS_FILE.read_text("utf-8"))
        d = d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        d = {}
    try:
        cap = float(d.get("daily_usd", DEFAULT_DAILY_USD))
    except (TypeError, ValueError):
        cap = DEFAULT_DAILY_USD
    who = d.get("who")
    who = [str(w).lower() for w in who] if isinstance(who, list) else list(DEFAULT_WHO)
    return {"daily_usd": max(0.0, cap), "who": who}


def save_settings(daily_usd=None, who=None) -> dict:
    cur = settings()
    if daily_usd is not None:
        try:
            cur["daily_usd"] = max(0.0, min(100.0, round(float(daily_usd), 2)))
        except (TypeError, ValueError):
            pass
    if isinstance(who, list):
        cur["who"] = [str(w).lower() for w in who if str(w).strip()]
    SETTINGS_FILE.parent.mkdir(parents=True, exist_ok=True)
    tmp = SETTINGS_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(cur, indent=2), "utf-8")
    os.replace(tmp, SETTINGS_FILE)
    return cur


# ---------------------------------------------------------------- spend
def _day(ts: float) -> str:
    return time.strftime("%Y-%m-%d", time.localtime(ts))


def _rows():
    try:
        with LEDGER.open("r", encoding="utf-8") as f:
            for line in f:
                try:
                    yield json.loads(line)
                except ValueError:
                    continue
    except OSError:
        return


def spent(day: str | None = None) -> float:
    day = day or _day(time.time())
    return round(sum(float(r.get("usd") or 0) for r in _rows() if r.get("day") == day), 4)


def _record(row: dict) -> None:
    LEDGER.parent.mkdir(parents=True, exist_ok=True)
    with LEDGER.open("a", encoding="utf-8") as f:
        f.write(json.dumps(row, ensure_ascii=False) + "\n")


def summary() -> dict:
    k = get_key()
    s = settings()
    today = _day(time.time())
    rows = [r for r in _rows() if r.get("day") == today]
    return {"set": bool(k), "last4": k[-4:] if k else "", "daily_usd": s["daily_usd"], "who": s["who"],
            "today_usd": round(sum(float(r.get("usd") or 0) for r in rows), 4),
            "today_images": sum(1 for r in rows if r.get("ok")), "model": MODEL}


# ---------------------------------------------------------------- the call
def _image_part(path: str) -> tuple[dict | None, str]:
    p = Path(os.path.expanduser(path.strip()))
    if not p.is_file():
        return None, f"Picture not found: {path}"
    if p.stat().st_size > MAX_INPUT_MB * 1024 * 1024:
        return None, f"{p.name} is over {MAX_INPUT_MB} MB: make it smaller first."
    mime = mimetypes.guess_type(p.name)[0] or ""
    if mime not in ("image/png", "image/jpeg", "image/webp", "image/heic", "image/heif"):
        return None, f"{p.name}: only PNG, JPEG, WebP or HEIC pictures can be sent."
    return {"inline_data": {"mime_type": mime, "data": base64.b64encode(p.read_bytes()).decode("ascii")}}, ""


def _post(url: str, key: str, body: dict) -> tuple[int, dict, str]:
    req = urllib.request.Request(url, data=json.dumps(body).encode("utf-8"), method="POST",
                                 headers={"x-goog-api-key": key, "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT) as r:
            raw = r.read()
            try:
                return r.status, json.loads(raw.decode("utf-8") or "{}"), ""
            except (UnicodeDecodeError, ValueError) as e:
                # A dropped 4K/8K body is truncated JSON. Do not raise: make() has already
                # reserved today's spend and would otherwise keep the charge with no picture.
                return 0, {}, f"Google's reply was not JSON ({e})"
    except urllib.error.HTTPError as e:
        raw = e.read().decode("utf-8", "replace")
        try:
            msg = json.loads(raw).get("error", {}).get("message", "") or raw
        except ValueError:
            msg = raw
        return e.code, {}, msg[:400]
    except (urllib.error.URLError, TimeoutError, OSError) as e:
        return 0, {}, f"could not reach Google: {e}"


def _safe_name(s: str) -> str:
    return re.sub(r"[^A-Za-z0-9_-]+", "-", s or "").strip("-")[:40] or "image"


def _refund(day: str, who: str, size: str, cost: float, error: str) -> None:
    with _lock:
        _record({"ts": time.time(), "day": day, "who": who, "size": size, "usd": -cost, "ok": False,
                 "error": (error or "no picture")[:200]})


def _picture_from(data: dict) -> tuple[bytes | None, str, list[str]]:
    """Last non-thought image in the first candidate. Thought sketches come first when present;
    taking the first inlineData would save the sketch and throw away the finished picture."""
    png, mime, said = None, "image/png", []
    for cand in (data.get("candidates") or [])[:1]:
        if not isinstance(cand, dict):
            continue
        for part in ((cand.get("content") or {}).get("parts") or []):
            if not isinstance(part, dict) or part.get("thought") is True:
                continue
            inl = part.get("inlineData") or part.get("inline_data")
            if isinstance(inl, dict) and inl.get("data"):
                try:
                    png = base64.b64decode(inl["data"], validate=True)
                except (ValueError, TypeError):
                    continue
                mime = str(inl.get("mimeType") or inl.get("mime_type") or "image/png")
            elif part.get("text"):
                said.append(str(part["text"]).strip())
    return png, mime, said


def _ext(mime: str) -> str:
    m = (mime or "").lower()
    if m in ("image/jpeg", "image/jpg"):
        return ".jpg"
    if m == "image/webp":
        return ".webp"
    return ".png"


def make(who: str, prompt: str, inputs: list[str] | None = None, size: str = "1K", aspect: str = "",
         background: str = "auto", name: str = "") -> dict:
    """Make or edit one picture. Returns {"ok": True, "path", "usd", "today_usd", "left_usd", "note"}
    or {"ok": False, "error"}."""
    who = (who or "").lower()
    s = settings()
    if re.sub(r"-\d+$", "", who) not in s["who"]:   # a second copy of a teammate is "visual-2"
        return {"ok": False, "error": f"make_image is for the picture makers ({', '.join(s['who'])}). Ask one of them."}
    prompt = (prompt or "").strip()
    if not prompt:
        return {"ok": False, "error": "Say what to draw or what to change in `prompt`."}
    size = (size or "1K").strip().upper()
    if size not in PRICE:
        return {"ok": False, "error": f"size must be one of {', '.join(SIZES)} (1K is the default; pick by how big it is shown)."}
    aspect = (aspect or "").strip()
    if aspect and aspect not in ASPECTS:
        return {"ok": False, "error": f"aspect must be one of {', '.join(ASPECTS)}."}
    background = (background or "auto").strip().lower()
    if background not in BACKGROUNDS:
        return {"ok": False, "error": "background must be auto, opaque or transparent."}
    paths = [p for p in (inputs or []) if str(p).strip()]
    if len(paths) > MAX_INPUTS:
        return {"ok": False, "error": f"At most {MAX_INPUTS} pictures to start from."}
    key = get_key()
    if not key:
        return {"ok": False, "error": "No Google key yet: Lu adds it in Settings → Connections → Pictures. "
                                      "Tell @pm once; don't fall back to another tool or a script."}
    parts: list[dict] = [{"text": prompt}]
    for p in paths:
        part, err = _image_part(str(p))
        if err:
            return {"ok": False, "error": err}
        parts.append(part)
    cost = PRICE[size]
    # One calendar day for reserve, refund, and the success row. Calling _day() again after
    # a slow Google reply that crossed midnight would refund tomorrow and leave today charged.
    day = _day(time.time())
    with _lock:
        today = spent(day)
        if today + cost > s["daily_usd"] + 1e-9:
            return {"ok": False, "error": f"Today's picture limit is ${s['daily_usd']:.2f} and ${today:.2f} is used: "
                                          "this one would go over. Stop making pictures today and tell @pm in one line; "
                                          "Lu can raise the limit in Settings → Connections."}
        # counted before the call, so a second teammate can't start one that only fits if this one fails
        _record({"ts": time.time(), "day": day, "who": who, "size": size, "usd": cost, "ok": None})
    img_cfg = {"imageSize": size}
    if aspect:
        img_cfg["aspectRatio"] = aspect
    if background != "auto":
        img_cfg["background"] = background
    body = {"contents": [{"role": "user", "parts": parts}],
            "generationConfig": {"responseModalities": ["TEXT", "IMAGE"], "imageConfig": img_cfg}}
    url = API.format(model=MODEL)
    settled = False
    try:
        code, data, err = _post(url, key, body)
        if code == 400 and "imageConfig" in err:
            # Google's newer docs write the same settings as responseFormat.image
            body["generationConfig"].pop("imageConfig", None)
            body["generationConfig"]["responseFormat"] = {"image": img_cfg}
            code, data, err = _post(url, key, body)
        png, mime, said = _picture_from(data)
        if code != 200 or png is None:
            _refund(day, who, size, cost, err or "no picture")
            settled = True
            if code in (401, 403):
                return {"ok": False, "error": f"Google refused the key ({code}). Tell @pm once: Lu checks the key in AI Studio. Don't retry."}
            if code == 429:
                return {"ok": False, "error": "Google says too many pictures right now (429). Stop and tell @pm once; don't retry in a loop."}
            if code == 0:
                return {"ok": False, "error": err}
            why = err or ("Google sent no picture back" + (f": {' '.join(said)[:300]}" if said else ""))
            return {"ok": False, "error": f"No picture ({code}): {why}"}
        out_dir = OUT_DIR / day
        out_dir.mkdir(parents=True, exist_ok=True)
        stamp = time.strftime("%H%M%S")
        out = out_dir / f"{_safe_name(name)}-{who}-{stamp}{_ext(mime)}"
        i = 1
        while out.exists():
            out = out_dir / f"{_safe_name(name)}-{who}-{stamp}-{i}{_ext(mime)}"
            i += 1
        out.write_bytes(png)
        with _lock:
            _record({"ts": time.time(), "day": day, "who": who, "size": size, "usd": 0, "ok": True,
                     "path": str(out), "inputs": len(paths)})
            today = spent(day)
        settled = True
        return {"ok": True, "path": str(out), "usd": cost, "today_usd": today,
                "left_usd": round(max(0.0, s["daily_usd"] - today), 4), "note": " ".join(said)[:300]}
    except Exception as e:
        if not settled:
            _refund(day, who, size, cost, str(e))
        return {"ok": False, "error": f"No picture: {e}"}
