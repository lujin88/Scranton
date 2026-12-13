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
        return "That doesn't look like a Google API key (copy it from AI Studio → API keys → Copy key)."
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


def _refund(day: str, who: str, size: str, cost: float, error: str) -> None:
    with _lock:
        _record({"ts": time.time(), "day": day, "who": who, "size": size, "usd": -cost, "ok": False,
                 "error": (error or "no picture")[:200]})


def _png(data: str) -> bytes | None:
    try:
        return base64.b64decode(data, validate=True)
    except (ValueError, TypeError):
        return None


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


def _post(url: str, key: str, body: dict, headers: dict | None = None) -> tuple[int, dict, str]:
    req = urllib.request.Request(url, data=json.dumps(body).encode("utf-8"), method="POST",
                                 headers={"x-goog-api-key": key, "Content-Type": "application/json", **(headers or {})})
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


# ---------------------------------------------------------------- Interactions API (Lu, 12-12, A)
# Masks ("change only the white part") and follow-up edits that remember the last picture
# (previous_interaction_id) are on Google's Interactions API. Transparency is native there too.
INTERACTIONS = "https://generativelanguage.googleapis.com/v1beta/interactions"
API_REVISION = "2026-05-20"
CHAIN_FILE = ROOT / "data" / "image-interactions.json"


def _sha(path: str) -> str:
    import hashlib
    try:
        return hashlib.sha256(Path(os.path.expanduser(path)).read_bytes()).hexdigest()
    except OSError:
        return ""


def _chain_get(path: str) -> str:
    sha = _sha(path)
    try:
        return str((json.loads(CHAIN_FILE.read_text("utf-8")).get(sha) or {}).get("id") or "") if sha else ""
    except (OSError, ValueError):
        return ""


def _chain_put(paths: list[str], iid: str) -> None:
    if not iid:
        return
    try:
        d = json.loads(CHAIN_FILE.read_text("utf-8"))
    except (OSError, ValueError):
        d = {}
    for p in paths:
        sha = _sha(p)
        if sha:
            d[sha] = {"id": iid, "at": time.time()}
    d = dict(sorted(d.items(), key=lambda kv: kv[1].get("at", 0))[-500:])
    CHAIN_FILE.parent.mkdir(parents=True, exist_ok=True)
    CHAIN_FILE.write_text(json.dumps(d), "utf-8")


def _ipart(path: str, ref: str = "") -> tuple[dict | None, str]:
    part, err = _image_part(path)
    if err:
        return None, err
    out = {"type": "image", "mime_type": part["inline_data"]["mime_type"], "data": part["inline_data"]["data"]}
    if ref:
        out["annotations"] = [{"type": "image_metadata", "reference_type": ref}]
    return out, ""


def _collect(node, sent: set, pngs: list, said: list, under_input: bool = False) -> None:
    """Every image Google returned, in order, wherever the envelope puts it; never our own inputs."""
    if isinstance(node, dict):
        if node.get("thought") is True:
            return
        typ = str(node.get("type") or "")
        here_input = under_input or typ in ("user_input", "input")
        if typ == "image" and isinstance(node.get("data"), str) and not here_input:
            png = _png(node["data"])
            if png is not None:
                pngs.append(png)
        elif typ == "text" and isinstance(node.get("text"), str) and not here_input:
            said.append(node["text"].strip())
        for k, v in node.items():
            if k in ("input", "previous_input"):
                continue
            _collect(v, sent, pngs, said, here_input)
    elif isinstance(node, list):
        for v in node:
            _collect(v, sent, pngs, said, under_input)


def _interact(key: str, prompt: str, inputs: list[str], mask: str, prev_id: str, size: str, aspect: str,
              background: str) -> tuple[int, list, list, str, str]:
    """Returns (status, pngs, said, error, interaction id)."""
    parts: list[dict] = [{"type": "text", "text": prompt}]
    for i, p in enumerate(inputs):
        part, err = _ipart(p, "base_image" if (mask and i == 0) else "")
        if err:
            return 400, [], [], err, ""
        parts.append(part)
    if mask:
        part, err = _ipart(mask, "mask")
        if err:
            return 400, [], [], "mask: " + err, ""
        parts.insert(2, part)            # base image, then its mask, then references
    fmt = {"type": "image", "mime_type": "image/png", "image_size": size}
    if aspect:
        fmt["aspect_ratio"] = aspect
    if background != "auto":
        fmt["background"] = background
    body = {"model": MODEL, "input": parts, "response_format": fmt}
    if prev_id:
        body["previous_interaction_id"] = prev_id
    code, data, err = _post(INTERACTIONS, key, body, {"Api-Revision": API_REVISION})
    pngs: list = []
    said: list = []
    _collect(data, {p.get("data") for p in parts if p.get("type") == "image"}, pngs, said)
    return code, pngs, said, err, str(data.get("id") or "")


def _safe_name(s: str) -> str:
    return re.sub(r"[^A-Za-z0-9_-]+", "-", s or "").strip("-")[:40] or "image"


def make(who: str, prompt: str, inputs: list[str] | None = None, size: str = "1K", aspect: str = "",
         background: str = "auto", name: str = "", mask: str = "", continue_from: str = "") -> dict:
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
    mask = str(mask or "").strip()
    continue_from = str(continue_from or "").strip()
    if continue_from and not Path(os.path.expanduser(continue_from)).is_file():
        return {"ok": False, "error": f"Picture not found: {continue_from}"}
    if mask and not (paths or continue_from):
        return {"ok": False, "error": "A mask needs the picture it belongs to: put it first in from_images (or in continue_from)."}
    if mask and not Path(os.path.expanduser(mask)).is_file():
        return {"ok": False, "error": f"Mask not found: {mask}"}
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
    settled = False
    try:
        use_inter = bool(mask or continue_from) or background != "auto"
        iid = ""
        if use_inter:
            prev = _chain_get(continue_from) if continue_from and not mask else ""
            base = ([continue_from] if continue_from and (mask or not prev) else []) + paths
            code, pngs, said, err, iid = _interact(key, prompt, base, mask, prev, size, aspect, background)
            if prev and code in (400, 404) and "interaction" in err.lower():
                # Google no longer has that turn: send the picture itself instead
                code, pngs, said, err, iid = _interact(key, prompt, [continue_from] + paths, mask, "", size, aspect, background)
            if code in (400, 404) and not (mask or continue_from):
                use_inter = False    # only a transparent background asked for: the older endpoint can still do it
        if not use_inter:
            img_cfg = {"imageSize": size}
            if aspect:
                img_cfg["aspectRatio"] = aspect
            if background != "auto":
                img_cfg["background"] = background
            body = {"contents": [{"role": "user", "parts": parts}],
                    "generationConfig": {"responseModalities": ["TEXT", "IMAGE"], "imageConfig": img_cfg}}
            url = API.format(model=MODEL)
            code, data, err = _post(url, key, body)
            # 12-11/12 live: v1 answers 'Unknown name "background" at generation_config.image_config'. The
            # newer fields are on v1beta first; if that refuses too, ask for it in words (the model honours
            # "transparent background") so a cut-out never fails just because of one field.
            if code == 400 and "Unknown name" in err:
                url = url.replace("/v1/", "/v1beta/")
                code, data, err = _post(url, key, body)
            if code == 400 and "Unknown name" in err and "background" in img_cfg:
                bg = img_cfg.pop("background")
                body["generationConfig"]["imageConfig"] = img_cfg
                parts[0]["text"] = prompt + (" Output a PNG with a fully transparent background (alpha), no backdrop."
                                             if bg == "transparent" else " Use a solid, opaque background.")
                code, data, err = _post(url, key, body)
            if code == 400 and "Unknown name" in err:
                body["generationConfig"].pop("imageConfig", None)
                body["generationConfig"]["responseFormat"] = {"image": img_cfg}
                code, data, err = _post(url, key, body)
            # A layer split ("split into layers: background, …") comes back as 3–6 full-canvas PNGs in one
            # answer: keep every picture, in Google's order (12-11; the first version kept only the first).
            # Thought sketches come first when present: skip them or path is the sketch and each is billed.
            pngs, said = [], []
            for cand in (data.get("candidates") or [])[:1]:
                if not isinstance(cand, dict):
                    continue
                for part in ((cand.get("content") or {}).get("parts") or []):
                    if not isinstance(part, dict) or part.get("thought") is True:
                        continue
                    inl = part.get("inlineData") or part.get("inline_data")
                    if isinstance(inl, dict) and inl.get("data"):
                        png = _png(inl["data"])
                        if png is not None:
                            pngs.append(png)
                    elif part.get("text"):
                        said.append(str(part["text"]).strip())
            pngs = pngs[:8]
        if code != 200 or not pngs:
            _refund(day, who, size, cost, err or "no picture")
            settled = True
            if code in (401, 403):
                return {"ok": False, "error": f"Google refused the key ({code}). Tell @pm once: Lu checks the key in AI Studio. Don't retry."}
            if "credits are depleted" in err or "prepayment" in err.lower():
                return {"ok": False, "error": "Lu's prepaid Google credit is used up. Tell @pm once (Lu tops it up in AI Studio → Billing); don't retry or switch tools."}
            if code == 429:
                return {"ok": False, "error": "Google says too many pictures right now (429). Stop and tell @pm once; don't retry in a loop."}
            if code == 0:
                return {"ok": False, "error": err}
            why = err or ("Google sent no picture back" + (f": {' '.join(said)[:300]}" if said else ""))
            return {"ok": False, "error": f"No picture ({code}): {why}"}
        out_dir = OUT_DIR / day
        out_dir.mkdir(parents=True, exist_ok=True)
        stem = f"{_safe_name(name)}-{who}-{time.strftime('%H%M%S')}"
        n = 1
        while (out_dir / f"{stem}.png").exists() or (out_dir / f"{stem}-layer1.png").exists():
            stem = f"{_safe_name(name)}-{who}-{time.strftime('%H%M%S')}-{n}"
            n += 1
        outs = []
        for i, png in enumerate(pngs, 1):
            out = out_dir / (f"{stem}.png" if len(pngs) == 1 else f"{stem}-layer{i}.png")
            out.write_bytes(png)
            outs.append(str(out))
        _chain_put(outs, iid)
        extra = round(cost * (len(pngs) - 1), 4)   # each picture Google returns is billed; the first was reserved
        with _lock:
            _record({"ts": time.time(), "day": day, "who": who, "size": size, "usd": extra, "ok": True,
                     "path": outs[0], "paths": outs, "inputs": len(paths)})
            today = spent(day)
        settled = True
        return {"ok": True, "path": outs[0], "paths": outs, "usd": round(cost + extra, 4), "today_usd": today,
                "left_usd": round(max(0.0, s["daily_usd"] - today), 4), "note": " ".join(said)[:300]}
    except Exception as e:
        if not settled:
            _refund(day, who, size, cost, str(e))
        return {"ok": False, "error": f"No picture: {e}"}
