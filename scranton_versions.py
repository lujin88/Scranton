"""Pictures that went backwards (Lu, 12-12: 「图片改着改着又回到旧版本」「同一个回复发了好多遍」).

Seen in #linkedin-post 12-11: a nudge woke visual2 on a paused row, it couldn't find the newest file
and posted the 12-08 v2 that Lu had already turned down (#30612 「不是这张」); visual and visual2
posted the same v10 a minute apart; motion re-attached the four v6 frames visual had just posted.

Every file is known by its bytes (sha256 of the uploaded file), so a copy under another name is
still the same file. Before a teammate sends pictures or video:
- one Lu turned down is refused (only she can bring it back),
- one already posted in this channel in the last 2 hours is refused: link the earlier message.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import time
from pathlib import Path

ROOT = Path(__file__).parent
CACHE = ROOT / "data" / "upload-sha.json"
NO_RX = re.compile(r"不是这张|不是这个|不对|不要这|作废|搞笑|重做|不喜欢|太丑|退回|不满意|别用这|换掉")
ROW_RX = re.compile(r"行\s*(\d{1,4})")
# Stills and the clips that reach Lu (12-16 _video_needs_pass). mp4/webm were left out, so a
# clip she had turned down came back on its old 「视觉通过 <sha>」.
IMG_RX = re.compile(r"\.(png|jpe?g|webp|gif|mp4|mov|webm|m4v)$", re.I)
DUP_WINDOW = 2 * 3600
LOOKBACK = 14 * 86400


def sha_file(path: str | Path) -> str:
    try:
        h = hashlib.sha256()
        with open(os.path.expanduser(str(path)), "rb") as f:
            for chunk in iter(lambda: f.read(1 << 20), b""):
                h.update(chunk)
        return h.hexdigest()
    except OSError:
        return ""


class _Shas:
    """sha of each file in uploads/, kept on disk: uploads never change once written."""

    def __init__(self, upload_dir: Path):
        self.dir = upload_dir
        try:
            self.d = json.loads(CACHE.read_text("utf-8"))
        except (OSError, ValueError):
            self.d = {}
        self.dirty = False

    def of(self, url: str) -> str:
        name = str(url or "").split("?")[0].rsplit("/", 1)[-1]
        if not name or not IMG_RX.search(name):
            return ""
        if name not in self.d:
            s = sha_file(self.dir / name)
            if not s:
                return ""
            self.d[name] = s
            self.dirty = True
        return self.d[name]

    def save(self):
        if self.dirty:
            CACHE.parent.mkdir(parents=True, exist_ok=True)
            tmp = CACHE.with_suffix(".tmp")
            tmp.write_text(json.dumps(self.d), "utf-8")
            tmp.replace(CACHE)


def _owner_says_no(text: str) -> bool:
    # her own words only: lines she quotes ("> 视觉设计师: …退回…") are someone else's
    own = "\n".join(l for l in str(text or "").splitlines() if not l.lstrip().startswith(">"))
    return bool(NO_RX.search(own))


def _rejected_target(m: dict, earlier: list[dict]) -> dict | None:
    """Which picture message Lu's no is about: the one she replied to, else the newest picture
    message in the same thread, else the newest one naming the same 行 N. Never a guess beyond that."""
    by_id = {x.get("id"): x for x in earlier}
    rt = m.get("reply_to")
    if rt is not None and (by_id.get(rt) or {}).get("attachments"):
        return by_id[rt]
    rows = set(ROW_RX.findall(str(m.get("text") or "")))
    for x in reversed(earlier):
        if not x.get("attachments") or float(m.get("timestamp") or 0) - float(x.get("timestamp") or 0) > 86400:
            continue
        if rt is not None and (x.get("reply_to") == rt or x.get("id") == rt):
            return x
        if rows and rows & set(ROW_RX.findall(str(x.get("text") or ""))):
            return x
    return None


def scan(messages: list[dict], channel: str, owner: str, upload_dir: Path, now: float | None = None) -> tuple[dict, dict]:
    """(posted: sha -> newest message with it, rejected: sha -> Lu's message turning it down)"""
    now = time.time() if now is None else now
    owner = owner.lower()
    shas = _Shas(upload_dir)
    msgs = [m for m in messages if m.get("channel") == channel and now - float(m.get("timestamp") or 0) < LOOKBACK]
    posted: dict[str, dict] = {}
    rejected: dict[str, dict] = {}
    for i, m in enumerate(msgs):
        for a in m.get("attachments") or []:
            s = shas.of(a.get("url"))
            if s:
                posted[s] = m
                if str(m.get("sender") or "").lower() == owner:
                    rejected.pop(s, None)     # Lu posted it again herself: it's back
        if str(m.get("sender") or "").lower() == owner and _owner_says_no(m.get("text")):
            tgt = _rejected_target(m, msgs[:i])
            if tgt and str(tgt.get("sender") or "").lower() != owner:
                for a in tgt.get("attachments") or []:
                    s = shas.of(a.get("url"))
                    if s:
                        rejected[s] = m
    shas.save()
    return posted, rejected


def check(sender: str, channel: str, paths: list[str], messages: list[dict], owner: str, upload_dir: Path,
          now: float | None = None) -> str:
    """An error to return instead of sending, or ""."""
    if str(sender or "").lower() == str(owner or "").lower():
        return ""
    now = time.time() if now is None else now
    mine = [(p, sha_file(p)) for p in paths if IMG_RX.search(str(p))]
    mine = [(p, s) for p, s in mine if s]
    if not mine:
        return ""
    posted, rejected = scan(messages, channel, owner, upload_dir, now)
    for p, s in mine:
        if s in rejected:
            r = rejected[s]
            return (f"Not sent: {Path(p).name} is a file Lu turned down (#{r.get('id')}: "
                    f"「{str(r.get('text') or '')[:40]}」). Start from the newest version she hasn't rejected; "
                    "ask @pm which one if you can't find it. Don't send an older file because the newest is missing.")
    for p, s in mine:
        m = posted.get(s)
        if m and now - float(m.get("timestamp") or 0) < DUP_WINDOW:
            return (f"Not sent: {Path(p).name} is already in #{channel} as #{m.get('id')} ({m.get('sender')}). "
                    f"Point to #{m.get('id')} instead of posting the same file again.")
    return ""
