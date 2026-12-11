"""定稿卡: what Lu's approved version of a project looks like, written back after every yes
(Lu, 12-11, A; from Claire Vo's "write every fix back into the skill").

Pictures and motion kept going back and forth: each new version re-guessed colours, framing and the
character's face, because the team only kept "don't do X" lessons and the files, not what the approved
version *is*. One card per channel, 3–8 short lines (colours, type, framing, character, size).
The project manager writes it right after Lu approves; makers read it before a new version and say
which lines they kept. The card is replaced as a whole; earlier cards stay in a history file.
"""
from __future__ import annotations

import re
import time
from pathlib import Path

ROOT = Path(__file__).parent / "data" / "specs"
MAX_LINES = 8
MAX_LINE = 160
MAKERS = ("visual", "visual2", "visintern", "motion", "motionintern", "video")
_SAID_RX = re.compile(r"定稿卡|卡上|卡里|spec[ _]?card", re.I)
_MEDIA_RX = re.compile(r"\.(png|jpe?g|webp|gif|svg|mp4|mov|webm|lottie|json)\s*$", re.I)


def _slug(channel: str) -> str:
    return re.sub(r"[^\w-]+", "-", str(channel or "general")).strip("-")[:60] or "general"


def path(channel: str) -> Path:
    return ROOT / f"{_slug(channel)}.md"


def read(channel: str) -> str:
    try:
        return path(channel).read_text("utf-8").strip()
    except OSError:
        return ""


def lines(channel: str) -> list[str]:
    return [ln[2:].strip() for ln in read(channel).splitlines() if ln.startswith("- ")]


def write(channel: str, by: str, card: str, row: str = "", now: float | None = None) -> tuple[str, str]:
    """Replace the channel's card. Returns (saved text, error)."""
    items = [re.sub(r"^\s*(?:[-*•·]|\d+[.、)）])\s*", "", ln).strip() for ln in str(card or "").splitlines()]
    items = [i[:MAX_LINE] for i in items if i]
    if not items:
        return "", "Write the card as 3–8 short lines: what the approved version is (colours, type, framing, character, size)."
    if len(items) > MAX_LINES:
        return "", f"At most {MAX_LINES} lines: keep what someone would get wrong next time."
    now = time.time() if now is None else now
    row = str(row or "").strip()
    head = f"# 定稿卡 #{channel}\n\n更新于 {time.strftime('%Y-%m-%d %H:%M', time.localtime(now))}" \
           + (f" · 行 {row}" if row else "") + f" · {by}\n"
    text = head + "\n" + "\n".join(f"- {i}" for i in items) + "\n"
    ROOT.mkdir(parents=True, exist_ok=True)
    old = read(channel)
    if old:
        hist = ROOT / f"{_slug(channel)}.history.md"
        with hist.open("a", encoding="utf-8") as f:
            f.write(old + "\n\n---\n\n")
    tmp = path(channel).with_suffix(".tmp")
    tmp.write_text(text, "utf-8")
    tmp.replace(path(channel))
    return text, ""


def delivery_hint(sender: str, channel: str, message: str, image_path: str = "", file_path: str = "") -> str:
    """A maker hands over pictures or motion in a channel that has a card, without saying how the
    new version stands against it."""
    base = re.sub(r"-\d+$", "", str(sender or "").lower())
    if base not in MAKERS:
        return ""
    media = [p for p in (str(image_path or "") + "\n" + str(file_path or "")).splitlines() if p.strip()]
    if not str(image_path or "").strip() and not any(_MEDIA_RX.search(p) for p in media):
        return ""
    card = lines(channel)
    if not card or _SAID_RX.search(str(message or "")):
        return ""
    return (f"\nThis channel has a 定稿卡 ({len(card)} lines: what Lu approved). Next time you hand over a version, "
            "say in one line which card lines it keeps and what it changes; if it changes a card line, ask Lu first. "
            "Read it with spec_card(channel).")
