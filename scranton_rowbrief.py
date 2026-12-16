"""What Lu has said about one row, gathered for whoever works on it (Lu, 12-12: 「最近我感觉我 iterate
很多」).

Ten days of #linkedin-post / #lu-portfolio: rows went to v14–v15, and 37 of 82 rows that had pictures
got them from two or more makers (行 116: video 19, motion 5, visual 2, visintern 1). Each new maker
started from what it could find, and Lu wrote 「这不是给了你很多遍 instruction 吗？你搜索一下呀」「最新版本在
哪里？」「我不是让你直接用即梦渲染吗？」. Her instructions were in the chat, spread over days and threads.

row_brief(channel, row) lists her own words on that row (quoted lines left out), oldest first, and the
makers who posted pictures for it, newest last. A maker handing over pictures for a row is shown the
latest of her words in the tool result, so the next version answers all of them, not only the last.
"""
from __future__ import annotations

import re
import time

ROW_RX = re.compile(r"行\s*(\d{1,4})")
MAKERS = ("visual", "visual2", "visintern", "motion", "motionintern", "video")
LOOKBACK = 21 * 86400


def _own(text: str) -> str:
    return "\n".join(l for l in str(text or "").splitlines() if not l.lstrip().startswith(">")).strip()


APPROVED_RX = re.compile(r"可以|就这样|定稿|就这版|没问题|^\s*@?\w*\s*A[：:]")
MENTION_RX = re.compile(r"@([\w-]+)")


def gather(messages: list[dict], channel: str, row: str, owner: str, now: float | None = None,
           holds: dict | None = None) -> dict:
    """holds: maker → the rows it holds in this channel. A message of hers that names no row, isn't
    in a thread, and @s one maker who holds only this row is about this row too (12-16: 49 of her
    176 messages in #linkedin-post that week named no row, so they never reached the row's list)."""
    now = time.time() if now is None else now
    row = str(row).strip()
    owner = owner.lower()
    said, makers, versions = [], [], []
    roots: set = set()
    holds = {k.lower(): {str(x) for x in v} for k, v in (holds or {}).items()}
    # A reply carries the row of what it answers, all the way up its thread (12-16: 51 of her 125
    # messages in project channels that week were replies with no 行 in them; the replying UI
    # picks the person for her but not the row).
    row_of: dict = {}
    for m in messages:
        if m.get("channel") != channel or now - float(m.get("timestamp") or 0) > LOOKBACK:
            continue
        text = _own(m.get("text"))
        sender = str(m.get("sender") or "").lower()
        if sender == "scranton" and str(((m.get("metadata") or {}).get("mirror_by")) or "").lower() == owner:
            sender = owner                         # her answer in #dm-pm, mirrored here (#47)
        own_rows = set(ROW_RX.findall(text))
        if not own_rows and m.get("reply_to") is not None:
            own_rows = set(row_of.get(m.get("reply_to"), set()))
        row_of[m.get("id")] = own_rows
        names_row = own_rows == {row} or row in ROW_RX.findall(text)
        if names_row:
            roots.add(m.get("id"))                 # a reply to this message is about the row
            if m.get("reply_to") is not None:
                roots.add(m.get("reply_to"))       # and so is the rest of its thread
        in_thread = m.get("reply_to") is not None and m.get("reply_to") in roots
        aimed = False
        if sender == owner and text and not ROW_RX.search(text) and m.get("reply_to") is None:
            to = {t.lower() for t in MENTION_RX.findall(text)} - {"pm", owner}
            aimed = len(to) == 1 and holds.get(next(iter(to)), set()) == {row}
        if sender == owner and text and (names_row or aimed or (in_thread and not ROW_RX.search(text))):
            said.append({"id": m.get("id"), "at": float(m.get("timestamp") or 0), "text": text[:300]})
        if names_row and m.get("attachments") and re.sub(r"-\d+$", "", sender) in MAKERS:
            if not makers or makers[-1] != sender:
                makers.append(sender)
        if (names_row or in_thread) and m.get("attachments") and sender != owner and sender != "scranton":
            files = [str(a.get("url") or a.get("name") or "") for a in m.get("attachments") or [] if isinstance(a, dict)]
            versions.append({"id": m.get("id"), "at": float(m.get("timestamp") or 0), "by": sender, "files": [f for f in files if f]})
    return {"said": said, "makers": makers, "versions": versions}


def brief_text(channel: str, row: str, g: dict, limit: int = 12) -> str:
    said = g.get("said") or []
    if not said and not g.get("versions") and not g.get("approved"):
        return f"Lu hasn't said anything about 行 {row} in #{channel} in the last 3 weeks."
    lines = [f"Lu on 行 {row} (#{channel}), oldest first — the next version answers every one of these:"]
    for s in said[-limit:]:
        lines.append(f"- #{s['id']} {time.strftime('%m-%d %H:%M', time.localtime(s['at']))}: {s['text'].replace(chr(10), ' ')}")
    if len(said) > limit:
        lines.insert(1, f"(and {len(said) - limit} earlier; ask row_brief again with all=true to see them)")
    if g.get("makers"):
        lines.append("Pictures for this row came from: " + " → ".join(g["makers"]))
    # 12-16: "新的那一版在哪儿？" and nobody could find the version she had seen. These are the files.
    if g.get("approved"):
        lines.append("Versions Lu approved (newest first; the files are kept in data/approved):")
        for a in g["approved"][:4]:
            lines.append(f"- #{a.get('target')} by {a.get('by')}, Lu #{a.get('approval')}「{str(a.get('said') or '')[:60]}」: "
                         + ", ".join(a.get("files") or []))
    if g.get("versions"):
        lines.append("Versions shown on this row, newest first (Lu has seen these):")
        for v in list(reversed(g["versions"]))[:6]:
            lines.append(f"- #{v['id']} {time.strftime('%m-%d %H:%M', time.localtime(v['at']))} {v['by']}: " + ", ".join(v["files"][:4]))
    return "\n".join(lines)


def delivery_hint(sender: str, channel: str, message: str, has_pictures: bool, messages: list[dict], owner: str) -> str:
    base = re.sub(r"-\d+$", "", str(sender or "").lower())
    if base not in MAKERS or not has_pictures:
        return ""
    rows = sorted(set(ROW_RX.findall(_own(message))))
    if len(rows) != 1:
        return ""
    g = gather(messages, channel, rows[0], owner)
    if not g["said"]:
        return ""
    others = [m for m in g["makers"] if re.sub(r"-\d+$", "", m) != base]
    head = f"\nBefore Lu sees this: check it against everything she said on 行 {rows[0]}"
    if others:
        head += f" (this row was also made by {', '.join(dict.fromkeys(others))}: start from their last version, not your own older one)"
    tail = "\n".join(f"- #{s['id']}: {s['text'].replace(chr(10), ' ')[:140]}" for s in g["said"][-5:])
    more = f"\n({len(g['said']) - 5} earlier: row_brief(channel, row))" if len(g["said"]) > 5 else ""
    return head + ":\n" + tail + more


def open_points(g: dict) -> list[dict]:
    """Her words on the row since she last approved a version on it (newest approval resets)."""
    out = []
    for s in g.get("said") or []:
        if APPROVED_RX.search(s["text"]) and len(s["text"]) < 40:
            out = []                               # "可以，就这样" / "A：…" — a fresh start
        else:
            out.append(s)
    return out[-8:]


def checklist_missing(message: str, points: list[dict]) -> list[dict]:
    """Points the hand-over doesn't answer: each needs its #id in the message (with ✓ or ✗ why)."""
    text = str(message or "")
    return [p for p in points if not re.search(rf"#{p['id']}(?!\d)", text)]
