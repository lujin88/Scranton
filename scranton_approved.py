"""The approved shelf: everything Lu said yes to, kept in one place with its files.

Lu, 12-07: "我之前在 LinkedIn 上面一样的配置明明已经做完了，怎么做着做着又不见了，又要重新做？有好几次本来很多都
定稿了，然后又要重新做". The E.ON LinkedIn animation she approved on 12-01 ("可以，就这样", v7) was still in
the video teammate's own OUTBOX folder; on 12-07 the PM searched other places, found nothing and had it
redone. Finished work lived only in each teammate's folder and in a chat message days back.

Now, when Lu approves a teammate's message, the files it carries (attachments, OUTBOX paths it names)
are copied to data/approved/<date>-<row or message>/ and listed in data/approved/INDEX.md, newest first.
Teammates look there before saying something is lost.

Two yeses at once (Lu tapping through a backlog, or the startup backfill overlapping a live yes) used to
interleave writes to index.json: last writer won, or the file was torn and the next boot treated the
shelf as empty. The lock and atomic_write are why the list stays complete.
"""
import json
import re
import shutil
import threading
import time
from pathlib import Path

from safe_io import atomic_write, quarantine

# "可以，就这样" "就用这个" "定稿" "好，就这版" "A：可以" — a yes, not "可以吗" / "还不行" / "可以，但…"
_YES = re.compile(r"(可以|就这样|就这个|用这个|就用|定稿|这版好|这个好|没问题|通过|满意|ok\b|OK\b|好的?[，,。!！ ]|^好$|保留这版)")
_NO = re.compile(r"(不行|还不|不对|不是|不要|不满|不喜欢|不够|没有|没做|别|重做|再改|改一下|但是|但[，,]|不过|问题|吗[？?]?$|？|\?|为什么|太|有点)")
_ROW = re.compile(r"行\s?(\d{1,4})")
_PATH = re.compile(r"((?:~|/Users/[^/\s]+)?[\w.@+-]*/?(?:[\w.@+-]+/)*OUTBOX/[^\s｜|，,；;）)\]]+?\.(?:mp4|webm|mov|gif|png|jpe?g|webp|svg|pdf|zip|html|riv|lottie|json))",
                   re.I)
MAX_BYTES = 300 * 1024 * 1024
# Same names chat_send refuses: a symlink in OUTBOX, or OUTBOX/../../../.ssh/…, must not land on the shelf.
_SECRET = re.compile(
    r"^\.env(\..*)?$|^(auth|token|tokens|secret|secrets|credentials?|passwords?|id_rsa|id_ed25519|"
    r"api[-_]?keys?)(\.[a-z0-9]+)?$|[-_](token|secret|api[-_]?key|password)(\.[a-z0-9]+)?$|"
    r"\.(pem|key|p12|pfx|keychain)$", re.I)


def own_words(text: str) -> str:
    """Her words without the quoted message she replied with ("> 项目经理: …")."""
    return "\n".join(l for l in str(text or "").splitlines() if not l.lstrip().startswith(">")).strip()


# A plain yes. "可以" alone is too loose ("可以快一点", "可以去掉"), so it only counts as the whole answer
# or on a picked option ("A. 可以，往下走（推荐）").
_STRONG = re.compile(r"(就这样|定稿|就用这|用这版|就这版|保留这版|这版可以|这版好|没问题|满意|通过)")
_PLAIN = re.compile(r"^(可以|好|好的|行|OK|ok|可以的|挺好|很好)[。！!～~]*$")
_OPTION = re.compile(r"^\d?[A-Ca-c][：:.]\s*[A-Ca-c]?\.?\s*(可以|就用|用这|保留|就这样|按这|这个幅度可以|合)")


def is_approval(text: str) -> bool:
    body = re.sub(r"^(@\S+\s*)+", "", own_words(text)).strip()
    body = re.sub(r"^行\s?\d{1,4}\s*[：:，,]?\s*", "", body)    # "@video 行 90：可以，就这样"
    first = body[:40]
    if _NO.search(first):
        return False
    if re.match(r"^\d?[Dd][：:]", first):                   # D = her own words: only a strong yes counts
        return bool(_STRONG.search(first))
    return bool(_STRONG.search(first) or _PLAIN.match(first) or _OPTION.match(first))


def paths_in(text: str) -> list[str]:
    seen, out = set(), []
    for m in _PATH.finditer(str(text or "")):
        p = m.group(1).rstrip("。.")
        if p not in seen:
            seen.add(p)
            out.append(p)
    return out


def _keepable(src: Path, home: Path, uploads: Path) -> Path | None:
    """The file to copy: a regular file inside uploads, ~/.scranton, or a *-worktrees folder.
    Symlinks, .., keys and anything outside those folders stay where they are."""
    try:
        if src.is_symlink() or not src.is_file() or ".." in src.parts:
            return None
        real = src.resolve()
        if _SECRET.search(real.name) or any(part in (".ssh", ".gnupg", ".aws") for part in real.parts):
            return None
        allowed = [uploads.resolve(), (home / ".scranton").resolve()]
        allowed += [p.resolve() for p in home.glob("*-worktrees")]
        if not any(real == a or a in real.parents for a in allowed):
            return None
        return real
    except OSError:
        return None


def resolve(p: str, sender: str, home: Path, uploads: Path) -> Path | None:
    """A path as a teammate wrote it ("video/OUTBOX/x.mp4", "OUTBOX/x.mp4", "~/…", "/Users/lu/…")."""
    if ".." in Path(p).parts:
        return None
    cands = []
    if p.startswith("/Users/"):
        cands.append(home / Path(*Path(p).parts[3:]))        # /Users/<name>/… on this Mac is ~/…
        cands.append(Path(p))
    elif p.startswith("~"):
        cands.append(home / p[2:])
    else:
        base = sender.split("-")[0]
        for wt in sorted(home.glob("*-worktrees")):
            cands += [wt / p, wt / base / p]
        cands += [home / ".scranton" / p, home / p]
    if p.startswith("/uploads/"):
        cands.insert(0, uploads / p.split("/uploads/", 1)[1])
    for c in cands:
        got = _keepable(c, home, uploads)
        if got:
            return got
    return None


def _slug(s: str) -> str:
    return re.sub(r"[^\w-]+", "-", s).strip("-")[:40] or "item"


class Shelf:
    def __init__(self, root: Path, home: Path, uploads: Path):
        self.root, self.home, self.uploads = Path(root), Path(home), Path(uploads)
        self.root.mkdir(parents=True, exist_ok=True)
        self.idx = self.root / "index.json"
        self._lock = threading.Lock()
        self.items = []
        if self.idx.exists():
            try:
                got = json.loads(self.idx.read_text("utf-8"))
                if not isinstance(got, list):
                    raise ValueError("index.json is not a list")
                self.items = got
            except (OSError, ValueError):
                quarantine(self.idx)
                self.items = []

    def has(self, approval_id: int) -> bool:
        return any(i.get("approval") == approval_id for i in self.items)

    def add(self, approval: dict, target: dict) -> dict | None:
        """Lu's yes (approval) to a teammate's message (target). Keeps the files the target carries."""
        with self._lock:
            return self._add(approval, target)

    def _add(self, approval: dict, target: dict) -> dict | None:
        if self.has(approval["id"]):
            return None
        sender = str(target.get("sender") or "")
        files = []
        for a in target.get("attachments") or []:
            url = str(a.get("url") or "")
            if url.startswith("/uploads/"):
                rel = url.split("/uploads/", 1)[1]
                src = _keepable(self.uploads / rel, self.home, self.uploads)
                if src:
                    files.append((src, a.get("name") or src.name))
        for p in paths_in(target.get("text")):
            src = resolve(p, sender, self.home, self.uploads)
            if src:
                files.append((src, src.name))
        if not files:
            return None
        row = (_ROW.search(str(target.get("text") or "")) or _ROW.search(str(approval.get("text") or "")))
        day = time.strftime("%Y-%m-%d", time.localtime(approval.get("timestamp") or time.time()))
        name = f"{day}-{_slug(target.get('channel') or 'general')}-" + (f"row{row.group(1)}" if row else f"msg{target['id']}")
        dest = self.root / name
        n = 2
        while dest.exists():
            dest, n = self.root / f"{name}-{n}", n + 1
        dest.mkdir(parents=True)
        kept, total = [], 0
        for src, label in files:
            size = src.stat().st_size
            if total + size > MAX_BYTES:
                continue
            out = dest / re.sub(r"[^\w.\- ]+", "_", str(label))
            if out.exists():
                out = dest / f"{out.stem}-{len(kept)}{out.suffix}"
            shutil.copy2(src, out)
            kept.append(str(out))
            total += size
        if not kept:
            dest.rmdir()
            return None
        item = {
            "approval": approval["id"], "target": target["id"], "channel": target.get("channel") or "general",
            "row": int(row.group(1)) if row else None, "by": sender, "at": approval.get("timestamp"),
            "said": str(approval.get("text") or "")[:80], "what": re.sub(r"\s+", " ", str(target.get("text") or ""))[:160],
            "files": kept, "from": [str(s) for s, _ in files],
        }
        self.items.append(item)
        self._save()
        return item

    def _save(self):
        atomic_write(self.idx, json.dumps(self.items, ensure_ascii=False, indent=1), "utf-8")
        lines = ["# Lu 认可过的成品（新的在上）", "",
                 "Lu 说「可以」「就这样」「定稿」的东西，文件都复制在这里。说找不到、要重做之前，先在这页搜行号或关键词。", ""]
        for i in sorted(self.items, key=lambda x: x.get("at") or 0, reverse=True):
            when = time.strftime("%m-%d %H:%M", time.localtime(i.get("at") or 0))
            row = f"行 {i['row']} · " if i.get("row") else ""
            lines.append(f"- **{when}** #{i['channel']} · {row}{i['by']} · Lu：「{i['said']}」（#{i['approval']} 回 #{i['target']}）")
            lines.append(f"  - {i['what']}")
            lines += [f"  - `{f}`" for f in i["files"]]
        atomic_write(self.root / "INDEX.md", "\n".join(lines) + "\n", "utf-8")

    def search(self, q: str = "", limit: int = 30) -> list[dict]:
        q = str(q or "").strip().lower()
        hits = [i for i in self.items if not q or q in json.dumps(i, ensure_ascii=False).lower()
                or (q.isdigit() and i.get("row") == int(q))]
        return sorted(hits, key=lambda x: x.get("at") or 0, reverse=True)[:limit]


def consider(shelf: Shelf, msg: dict, get_by_id, owner: str, team: set, recent=None) -> dict | None:
    """Lu's message: if it says yes to a teammate's message, keep that message's files.
    Which message: the one she replied to (or the one that answers), else, for "@video 行 90：可以", the
    newest earlier message in the channel from that teammate about that row that carries files."""
    if str(msg.get("sender") or "").lower() != owner.lower() or not is_approval(msg.get("text")):
        return None
    if not isinstance(msg.get("reply_to"), int):
        words = own_words(msg.get("text"))
        row = _ROW.search(words[:30])
        who = {h.lower() for h in re.findall(r"@([\w-]+)", words[:40])} & team
        if not (row and who and recent):
            return None
        msgs = list(recent(msg.get("channel")))
        # the teammate often posts the final file right after her yes, naming her message ("Lu #28297")
        for m in sorted(msgs, key=lambda x: int(x.get("id") or 0)):
            if int(m.get("id") or 0) > int(msg["id"]) and str(m.get("sender") or "").split("-")[0].lower() in who \
                    and f"#{msg['id']}" in str(m.get("text") or "") and (m.get("attachments") or paths_in(m.get("text"))):
                return shelf.add(msg, m)
        for m in sorted(msgs, key=lambda x: -int(x.get("id") or 0)):
            if int(m.get("id") or 0) >= int(msg["id"]) or str(m.get("sender") or "").split("-")[0].lower() not in who:
                continue
            if _ROW.search(str(m.get("text") or "")) and _ROW.search(str(m.get("text") or "")).group(1) == row.group(1) \
                    and (m.get("attachments") or paths_in(m.get("text"))):
                return shelf.add(msg, m)
        return None
    target = get_by_id(msg["reply_to"])
    hops = 0
    while target and hops < 2:          # the message she answered, or the one it answers (a PM's card about it)
        who = str(target.get("sender") or "").split("-")[0].lower()
        if who in team and (target.get("attachments") or paths_in(target.get("text"))):
            return shelf.add(msg, target)
        target = get_by_id(target["reply_to"]) if isinstance(target.get("reply_to"), int) else None
        hops += 1
    return None
