"""Every frame on the table, and a pass tied to the exact file (Lu, 12-16).

Row 9 of agent-monitor passed visual QA twice while frames 85–89 were two drawings laid half
transparent over each other (「这个小浣熊是幽灵吗？」) and frame 98→99 swapped the whole raccoon for a
bigger drawing. QA had checked the frames it was pointed at, not all of them. What found the
faults was a numbered sheet of every frame, so this makes those sheets.

Two ideas taken from "prove the code works" checking:
- A pass is tied to the file's sha256. Re-export the video and the old pass no longer applies, so
  an older or unchecked file can't reach Lu under someone's 「通过」.
- A pass needs evidence that exists outside the message: the sheets for that exact file.

An automatic dissolve detector was tried first and dropped: it passed that raccoon clip (the camera
pans, so a ghost frame is not a simple mix of its neighbours). A check that passes a known-bad clip
gives false confidence; the sheets don't pretend.

Needs ffmpeg and Pillow. CLI: python3 scranton_motioncheck.py <video>
"""
from __future__ import annotations

import hashlib
import json
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

from PIL import Image, ImageDraw

ROOT = Path(__file__).parent / "data" / "motion-checks"
VIDEO_EXT = (".mp4", ".mov", ".webm", ".gif", ".m4v")
THUMB_W = 360
COLS, ROWS = 4, 4                         # 16 frames a sheet
MAX_FRAMES = 1200                         # 60 s at 20 fps; longer is not a hand-over clip
SHA_RX = re.compile(r"(?<![0-9a-f])([0-9a-f]{12,64})(?![0-9a-f])")
PASS_RX = re.compile(r"视觉通过")
FAIL_RX = re.compile(r"视觉要改|不通过|没过")


def is_video(path: str) -> bool:
    return str(path or "").strip().lower().endswith(VIDEO_EXT)


def sha256(path: str | Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def ffmpeg() -> str:
    # launchd's PATH often lacks Homebrew
    for p in (shutil.which("ffmpeg"), "/opt/homebrew/bin/ffmpeg", "/usr/local/bin/ffmpeg", "/usr/bin/ffmpeg"):
        if p and Path(p).exists():
            return p
    return ""


def decode(path: str | Path) -> tuple[list[Image.Image], float]:
    """Every frame as stored (none merged or dropped), THUMB_W wide. Returns (frames, fps)."""
    exe = ffmpeg()
    if not exe:
        raise RuntimeError("ffmpeg not found (brew install ffmpeg)")
    probe = subprocess.run([exe, "-hide_banner", "-i", str(path)], capture_output=True, text=True, timeout=30).stderr
    m = re.search(r"Video:.*?(\d{2,5})x(\d{2,5})", probe)
    fps_m = re.search(r"([\d.]+) fps", probe)
    if not m:
        raise RuntimeError(f"not a video ffmpeg can read: {Path(path).name}")
    w0, h0 = int(m.group(1)), int(m.group(2))
    w = min(THUMB_W, w0) // 2 * 2
    h = max(2, round(h0 * w / w0) // 2 * 2)
    out = subprocess.run([exe, "-v", "error", "-i", str(path), "-fps_mode", "passthrough", "-frames:v", str(MAX_FRAMES),
                          "-vf", f"scale={w}:{h},format=rgb24", "-f", "rawvideo", "-"],
                         capture_output=True, timeout=180)
    if out.returncode:
        raise RuntimeError(out.stderr.decode("utf-8", "replace")[-300:])
    size = w * h * 3
    frames = [Image.frombytes("RGB", (w, h), out.stdout[i:i + size]) for i in range(0, len(out.stdout) - size + 1, size)]
    return frames, float(fps_m.group(1)) if fps_m else 0.0


def sheets(frames: list[Image.Image], fps: float) -> list[Image.Image]:
    """Frames in order, COLS×ROWS a sheet, each labelled with its number (from 0) and time."""
    if not frames:
        return []
    w, h = frames[0].size
    bar, gap, per = 16, 4, COLS * ROWS
    out = []
    for s in range(0, len(frames), per):
        chunk = frames[s:s + per]
        rows = (len(chunk) + COLS - 1) // COLS
        sheet = Image.new("RGB", (COLS * w + (COLS - 1) * gap, rows * (h + bar) + (rows - 1) * gap), (24, 24, 24))
        d = ImageDraw.Draw(sheet)
        for i, f in enumerate(chunk):
            x, y = (i % COLS) * (w + gap), (i // COLS) * (h + bar + gap)
            sheet.paste(f, (x, y + bar))
            n = s + i
            d.text((x + 3, y + 2), f"{n}" + (f"  {n / fps:.2f}s" if fps else ""), fill=(255, 230, 120))
        out.append(sheet)
    return out


def _dir(sha: str) -> Path:
    return ROOT / sha


def make(path: str | Path) -> dict:
    """Sheets for one file, stored under its sha256. Same bytes → same record, made once."""
    p = Path(path).expanduser()
    sha = sha256(p)
    rec_path = _dir(sha) / "record.json"
    if rec_path.exists():
        try:
            rec = json.loads(rec_path.read_text("utf-8"))
            if all(Path(s).exists() for s in rec.get("sheets", [])):
                return rec
        except ValueError:
            pass
    frames, fps = decode(p)
    if not frames:
        raise RuntimeError(f"no frames in {p.name}")
    _dir(sha).mkdir(parents=True, exist_ok=True)
    paths = []
    for i, sh in enumerate(sheets(frames, fps), 1):
        out = _dir(sha) / f"sheet-{i:02d}.png"
        sh.save(out)
        paths.append(str(out.resolve()))
    rec = {"file": p.name, "source": str(p), "sha256": sha, "frames": len(frames), "fps": fps,
           "sheets": paths, "made_at": int(time.time())}
    rec_path.write_text(json.dumps(rec, ensure_ascii=False, indent=1), "utf-8")
    return rec


def record(sha_prefix: str) -> dict | None:
    """The sheets record for a file, by its sha256 or a prefix of 12+ hex characters."""
    sha = str(sha_prefix or "").lower()
    if not re.fullmatch(r"[0-9a-f]{12,64}", sha) or not ROOT.exists():
        return None
    for d in sorted(ROOT.glob(f"{sha}*")):
        try:
            return json.loads((d / "record.json").read_text("utf-8"))
        except (OSError, ValueError):
            continue
    return None


def passed_shas(messages: list[dict], channel: str, qa_names=("visualqa",)) -> set[str]:
    """12-character sha prefixes visual QA currently passes in this channel.

    「视觉通过 <sha>」 sets a pass; a later 「视觉要改」/「不通过」/「没过」 on that sha takes it
    back. Last visual-QA verdict wins, so they can look again without a re-export.
    Quoted lines (leading >) are not their word."""
    verdict: dict[str, bool] = {}
    for m in messages:
        if m.get("channel") != channel:
            continue
        base = re.sub(r"-\d+$", "", str(m.get("sender") or "").lower())
        if base not in qa_names:
            continue
        said = re.sub(r"(?m)^>.*$", "", str(m.get("text") or ""))
        msg_shas = [s[:12] for s in SHA_RX.findall(said.lower())]
        for line in said.splitlines():
            line_shas = [s[:12] for s in SHA_RX.findall(line.lower())]
            if FAIL_RX.search(line):
                for s in line_shas or msg_shas:
                    verdict[s] = False
            elif PASS_RX.search(line):
                for s in line_shas:
                    verdict[s] = True
    return {s for s, ok in verdict.items() if ok}


def text(rec: dict) -> str:
    return (f"{rec['file']} sha {rec['sha256'][:12]}：{rec['frames']} 帧"
            + (f"，{rec['fps']:g} fps" if rec.get("fps") else "") + f"，{len(rec['sheets'])} 张帧表，帧号从 0 起")


if __name__ == "__main__":
    if len(sys.argv) != 2:
        print(__doc__)
        sys.exit(2)
    r = make(sys.argv[1])
    print(text(r))
    print("\n".join(r["sheets"]))
