"""参考卡: references first, then make (Lu, 12-15).

"我们很多设计都没有选好竞品或者参考 reference，就直接做了……不做调研直接做，一般都做得很差。
核心就是先做 research，说出来哪些好、我们可以学哪里，然后再动手做。" For motion, Duolingo is the
default place to start.

One card per board row: 1–3 references (a link or a file) and 3–6 points we take from them, each
one checkable. Anyone can write it (the UX researcher, the maker, the PM). A maker can't hand in a
first picture or video for a row without one. Visual QA compares the work against it.
"""
from __future__ import annotations

import re
import time
from pathlib import Path

ROOT = Path(__file__).parent / "data" / "refs"
MAKERS = ("visual", "visual2", "visintern", "motion", "motionintern", "video")
MAX_REFS, MIN_LEARN, MAX_LEARN, MAX_LINE = 3, 3, 6, 200
# taste words say nothing anyone can check (same spirit as checks.md for bar.md)
TASTE_RX = re.compile(r"高级|干净|有层次|大气|简洁感|质感|premium|clean|elegant|modern", re.I)
WHERE_RX = re.compile(r"https?://\S+|(?:~|/Users|/uploads|uploads/|data/)\S+\.(?:png|jpe?g|gif|webp|mp4|mov|webm)|Mobbin|Refero|Duolingo|#\d{3,}", re.I)


def _slug(s: str) -> str:
    return re.sub(r"[^\w-]+", "-", str(s or "")).strip("-")[:60] or "x"


def _row_key(row: str | int) -> str:
    """行 12, #12 and 12 are the same card; the send gate looks up digits from the message."""
    s = str(row or "").strip().lstrip("#")
    m = re.search(r"(\d{1,4})", s)
    return m.group(1) if m else _slug(s)


def path(channel: str, row: str | int) -> Path:
    return ROOT / _slug(channel) / f"{_row_key(row)}.md"


def read(channel: str, row: str | int) -> str:
    try:
        return path(channel, row).read_text("utf-8").strip()
    except OSError:
        return ""


def has(channel: str, row: str | int) -> bool:
    return bool(read(channel, row))


def _items(text: str) -> list[str]:
    out = [re.sub(r"^\s*(?:[-*•·]|\d+[.、)）])\s*", "", ln).strip() for ln in str(text or "").splitlines()]
    return [i[:MAX_LINE] for i in out if i]


def write(channel: str, row: str | int, by: str, refs: str, learn: str, now: float | None = None) -> tuple[str, str]:
    """Save the row's card. Returns (saved text, error)."""
    r, l_ = _items(refs), _items(learn)
    if not r or len(r) > MAX_REFS:
        return "", (f"refs: 1–{MAX_REFS} references, one per line, each with where it is (link, file path, "
                    "Mobbin/Refero screen, Duolingo screen, or a chat #id) and one line on what it does well.")
    bad = [x for x in r if not WHERE_RX.search(x)]
    if bad:
        return "", f"Say where each reference is (link, file, Mobbin/Refero/Duolingo screen or #id): 「{bad[0][:60]}」"
    if not (MIN_LEARN <= len(l_) <= MAX_LEARN):
        return "", (f"learn: {MIN_LEARN}–{MAX_LEARN} lines, each one thing we take and how to check it "
                    "(e.g. 文字先缩到 80% 再弹到 100%，约 0.3 秒，参考 1).")
    taste = [x for x in l_ if TASTE_RX.search(x)]
    if taste:
        return "", f"No taste words: write what someone can check by looking. 「{taste[0][:60]}」"
    now = time.time() if now is None else now
    text = (f"# 参考卡 #{channel} 行 {row}\n\n{time.strftime('%Y-%m-%d %H:%M', time.localtime(now))} · {by}\n\n"
            "## 参考\n" + "\n".join(f"{i}. {x}" for i, x in enumerate(r, 1))
            + "\n\n## 学什么\n" + "\n".join(f"- {x}" for x in l_) + "\n")
    p = path(channel, row)
    p.parent.mkdir(parents=True, exist_ok=True)
    from safe_io import atomic_write
    atomic_write(p, text)
    return text, ""
