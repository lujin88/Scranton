"""Merges that wait for Lu (11-28/29).

Two things went wrong in two days:
- Row 94, PR #250: it changed `.github/workflows/`, which only Lu may merge, on GitHub. The card
  offered 「A：合」; she chose it; the script refused; the row left her list and came back, for two
  days, each time she wrote anything about it.
- Row 98, PR #257: first review, QA and visual QA had all passed at 22:38. Nobody sent her the
  merge card for a day; when she asked, one teammate said "nothing for you to do" and five minutes
  later another said "it only needs your 合".
"""
from __future__ import annotations

import re
import subprocess
import time

PR_RE = re.compile(r"https://github\.com/([\w.-]+)/([\w.-]+)/pull/(\d+)")
LU_ONLY_PATH = re.compile(r"^\.github/workflows/|^\.claude/|(?:^|/)AGENTS\.md$|(?:^|/)CLAUDE\.md$|^\.design-paths$")
WAIT_HOURS = 2.0
HOLD_HOURS = 12.0     # the project manager saying when the card will go holds the nudge this long
LOOK_BACK_DAYS = 3
_files: dict[str, tuple[float, list[str]]] = {}


def pr_url(text: str) -> str:
    m = PR_RE.search(str(text or ""))
    return m.group(0) if m else ""


def pr_files(url: str) -> list[str] | None:
    """File names a PR touches, read-only from GitHub, kept 15 minutes. None when it can't be read."""
    import os
    import scranton_report
    m = PR_RE.search(url or "")
    if not m or os.environ.get("PYTEST_CURRENT_TEST"):
        return None
    hit = _files.get(m.group(0))
    if hit and time.time() - hit[0] < 900:
        return hit[1]
    if time.time() - scranton_report._gh_blocked[0] < 3600:
        return None
    try:
        out = subprocess.run(["gh", "api", f"repos/{m.group(1)}/{m.group(2)}/pulls/{m.group(3)}/files",
                              "--paginate", "--jq", ".[].filename"], capture_output=True, text=True, timeout=12)
    except (OSError, subprocess.TimeoutExpired):
        return None
    if out.returncode != 0:
        if re.search(r"403|429|rate limit|suspended", out.stderr or "", re.I):
            scranton_report._gh_blocked[0] = time.time()
        return None
    files = [l.strip() for l in (out.stdout or "").splitlines() if l.strip()]
    _files[m.group(0)] = (time.time(), files)
    return files


_behind: dict[str, tuple[float, tuple[int, list[str]] | None]] = {}


def main_moved_since(url: str) -> tuple[int, list[str]] | None:
    """How many commits the PR's base branch has that the PR doesn't, and the files they changed.
    Read-only from GitHub, kept 10 minutes. None when it can't be read."""
    import os
    import scranton_report
    m = PR_RE.search(url or "")
    if not m or os.environ.get("PYTEST_CURRENT_TEST"):
        return None
    hit = _behind.get(m.group(0))
    if hit and time.time() - hit[0] < 600:
        return hit[1]
    if time.time() - scranton_report._gh_blocked[0] < 3600:
        return None
    repo = f"repos/{m.group(1)}/{m.group(2)}"
    try:
        pr = subprocess.run(["gh", "api", f"{repo}/pulls/{m.group(3)}", "--jq", ".head.sha + \" \" + .base.ref + \" \" + .state"],
                            capture_output=True, text=True, timeout=12)
        if pr.returncode != 0:
            raise OSError(pr.stderr)
        head, base, state = (pr.stdout.split() + ["", "", ""])[:3]
        if state != "open":
            res = (0, [])
        else:
            cmp = subprocess.run(["gh", "api", f"{repo}/compare/{head}...{base}", "--jq", "[.ahead_by] + [.files[].filename] | .[]"],
                                 capture_output=True, text=True, timeout=12)
            if cmp.returncode != 0:
                raise OSError(cmp.stderr)
            lines = [l.strip() for l in cmp.stdout.splitlines() if l.strip()]
            res = (int(lines[0]) if lines else 0, lines[1:])
    except (OSError, subprocess.TimeoutExpired, ValueError) as e:
        if re.search(r"403|429|rate limit|suspended", str(e), re.I):
            scranton_report._gh_blocked[0] = time.time()
        return None
    _behind[m.group(0)] = (time.time(), res)
    return res


def _area(path: str) -> str:
    """The page a file belongs to: app/lab/party-planner/x.tsx → app/lab/party-planner."""
    parts = path.split("/")
    return "/".join(parts[:3]) if parts[0] == "app" and len(parts) > 3 else "/".join(parts[:2])


def stale_pictures(url: str, files=None, moved=None) -> str:
    """12-14: the card for PR #280 showed the Gratula page as it was on 12-11; main had changed that
    page 28 commits later, so Lu saw an old design and asked "最新稿呢？". A PR whose pages changed on
    main after it branched must be brought up to date and re-shot before it goes to her."""
    files = pr_files(url) if files is None else files
    moved = main_moved_since(url) if moved is None else moved
    if not files or not moved or not moved[0]:
        return ""
    mine = {_area(f) for f in files if f.startswith(("app/", "public/", "components/", "content/"))}
    both = sorted({_area(f) for f in moved[1]} & mine)
    if not both:
        return ""
    return (f"behind main by {moved[0]} commits, and main changed {', '.join(both[:4])}"
            + (f" (+{len(both) - 4} more)" if len(both) > 4 else ""))


def lu_only(url: str, files=None, title=None) -> str:
    """Why this PR can only be finished by Lu on GitHub, or "". `files` / `title` may be given
    (tests); otherwise they are read from GitHub."""
    if not PR_RE.search(url or ""):
        return ""
    if title is None:
        import scranton_report
        info = scranton_report.pr_info(url)
        title = (info or {}).get("title") or ""
    if str(title).lstrip().startswith("执行："):
        return "it is an 「执行：」 PR: Lu must Approve it on GitHub"
    if files is None:
        files = pr_files(url)
    hit = [f for f in (files or []) if LU_ONLY_PATH.search(f)]
    return f"it changes {hit[0]}, which only Lu may merge, on GitHub" if hit else ""


_VERDICT = re.compile(r"(QA 通过|QA 要改|视觉通过|视觉要改|法务通过|法务要改|初审通过|初审要改)")
_HELD = re.compile(r"hold|先不合|暂不|等 ?Lu|明早|08:00")


def unsent_cards(msgs: list[dict], now: float, owner: str = "Lu", lead: str = "pm",
                 reviewers=("qa", "visualqa", "legal", "review"), final: str = "qa") -> list[dict]:
    """PRs whose reviews all passed more than WAIT_HOURS ago with no card to Lu since.
    `msgs`: chat messages of one channel. Returns [{url, number, at, msg, hours}]."""
    prs: dict[str, dict] = {}
    for m in sorted(msgs, key=lambda m: float(m.get("timestamp") or 0)):
        ts = float(m.get("timestamp") or 0)
        if now - ts > LOOK_BACK_DAYS * 86400:
            continue
        text, who = str(m.get("text") or ""), str(m.get("sender") or "").lower()
        who = re.sub(r"-\d+$", "", who)
        url = pr_url(text)
        if not url:
            continue
        p = prs.setdefault(url, {"last": {}, "at": 0.0, "msg": None, "card": 0.0, "held": 0.0})
        v = _VERDICT.search(text[:220]) if who in reviewers else None
        if v:
            kind, ok = v.group(1)[:2], v.group(1).endswith("通过")
            p["last"][kind] = ok
            p["at"], p["msg"] = ts, m.get("id")
        elif who != owner.lower() and re.search(r"@" + re.escape(owner) + r"(?![\w-])", text, re.I):
            p["card"] = ts
        elif who == lead and _HELD.search(text):
            p["held"] = ts
    out = []
    for url, p in prs.items():
        last = p["last"]
        if not last.get("QA") or not all(last.values()):
            continue                                   # QA has not passed, or something is still 要改
        if p["card"] >= p["at"]:
            continue
        if p["held"] >= p["at"] and now - p["held"] < HOLD_HOURS * 3600:
            continue                                   # "明早 08:00 发" buys half a day, not for ever
        hours = (now - p["at"]) / 3600
        if hours >= WAIT_HOURS:
            out.append({"url": url, "number": PR_RE.search(url).group(3), "at": p["at"], "msg": p["msg"], "hours": hours})
    return out


def nudge_text(lead: str, item: dict, github_only: str) -> str:
    when = time.strftime("%m-%d %H:%M", time.localtime(item["at"]))
    how = ("这个 PR 只能她本人在 GitHub 上点，卡里不给「合」的选项，写清打开哪个链接、点哪个按钮。" if github_only
           else "卡里只放这一个 PR，带前后图、撤回、没验。")
    return (f"@{lead} PR #{item['number']} 的审查在 {when} 都过了，已经 {item['hours']:.0f} 小时，还没给 Lu 发合并卡｜{item['url']}\n"
            f"现在发。{how}夜里不想打扰她，就在这里回一句排进几点的清单。")
