"""Scranton: which projects Lu works on today.

Lu, 11-17: reminders went to five projects on a day she only worked on slides ("很多项目今天我根本
没有做，他反复去 tag 别人，那不是浪费我流量吗？… @ 之前先要问我一下"). So Scranton asks once a
day, and only the channels she names get reminders (stale rows, idle pokes, overdue work, the
catch-up). No answer yet means no reminders anywhere. She changes it with "@Scranton 今天做 …".
The day turns over at 05:00, so work she queued for the night keeps its reminders.
"""

from __future__ import annotations

import json
import re
from difflib import SequenceMatcher
import threading
import time
from pathlib import Path

from safe_io import atomic_write

DAY_STARTS = 5          # 05:00 local
ALL = "全部项目"
NONE = "今天不做项目"
_ALL_RE = re.compile(r"全部|所有|都做|\ball\b", re.I)
_NONE_RE = re.compile(r"不做|都不|休息|安静|别提醒|不要提醒|停|\bnone\b", re.I)
_ADD_RE = re.compile(r"加上|再加|也做|还做|\badd\b", re.I)
# 12-16: "和昨天一样" / "和昨天一样呀，我不懂为什么总是问这个问题" got the help text twice
_SAME_RE = re.compile(r"(?:和|跟|同)(?:昨天|上次|之前)一样|照旧|沿用|还是(?:那几个|那些|一样)|^\s*一样\s*[呀啊吧。！!]*\s*$|same as (?:yesterday|before)", re.I)
MENTION_RE = re.compile(r"@scranton(?![\w-])", re.I)
_QUESTION_RE = re.compile(r"[?？]|怎么|为什么|吗\s*$|呢\s*$")


def day_of(now: float | None = None) -> str:
    return time.strftime("%Y-%m-%d", time.localtime((time.time() if now is None else now) - DAY_STARTS * 3600))


class Today:
    def __init__(self, path):
        self.path = Path(path)
        self.lock = threading.Lock()
        self.s = {"day": "", "channels": [], "all": False, "asked": ""}
        try:
            self.s.update(json.loads(self.path.read_text("utf-8")))
        except (OSError, ValueError):
            pass

    def _save(self):
        try:
            atomic_write(self.path, json.dumps(self.s, ensure_ascii=False))
        except OSError:
            pass

    def answered(self, now: float | None = None) -> bool:
        return self.s.get("day") == day_of(now)

    def need_ask(self, now: float | None = None) -> bool:
        """True once per day, until asked. Marks it asked."""
        with self.lock:
            d = day_of(now)
            # where: 11-17 the first question went to #general and Lu never saw it; ask again in the DM.
            if (self.s.get("asked") == d and self.s.get("where") == "dm") or self.s.get("day") == d:
                return False
            self.s["asked"] = d
            self.s["where"] = "dm"
            self._save()
            return True

    def choose(self, channels, all_: bool = False, add: bool = False, now: float | None = None) -> list[str]:
        with self.lock:
            d = day_of(now)
            cur = list(self.s.get("channels") or []) if (add and self.s.get("day") == d) else []
            for c in channels:
                if c not in cur:
                    cur.append(c)
            self.s.update({"day": d, "asked": d, "channels": cur,
                           "all": bool(all_) or (add and self.s.get("day") == d and bool(self.s.get("all")))})
            self._save()
            return cur

    def last(self) -> tuple[bool, list[str]] | None:
        """The last projects she picked, any day (None if she never picked or last said none)."""
        if self.s.get("all") or self.s.get("channels"):
            return bool(self.s.get("all")), list(self.s.get("channels") or [])
        return None

    def carry_over(self, now: float | None = None) -> tuple[bool, list[str]] | None:
        """A new day: keep her last pick instead of asking again (12-16: "和昨天一样呀，我不懂为什么总是问这个
        问题"). Returns what was kept, or None when there is nothing to keep (then ask)."""
        with self.lock:
            d = day_of(now)
            if self.s.get("day") == d:
                return None
            prev = self.last()
            if prev is None:
                return None
            self.s.update({"day": d, "asked": d})
            self._save()
            return prev

    def active(self, channel: str, now: float | None = None) -> bool:
        if not self.answered(now):
            return False
        return bool(self.s.get("all")) or channel in (self.s.get("channels") or [])

    def quiet(self, channels, now: float | None = None) -> set:
        return {c for c in channels if not self.active(c, now)}

    def chosen(self, now: float | None = None):
        """None = not answered today; else (all?, [channels])."""
        if not self.answered(now):
            return None
        return bool(self.s.get("all")), list(self.s.get("channels") or [])


def _norm(x: str) -> str:
    return re.sub(r"[^a-z0-9]+", "", str(x or "").lower())


def parse(text: str, channels) -> tuple[str, list[str]]:
    """What Lu meant: ("all" | "none" | "set" | "add" | "keep" | "", [channels]).
    She writes project names the way she says them, not the channel id (11-17: "今天主要就做 client
    advisory slides，然后来得及的话做 MAN screen" matched nothing). So compare without spaces and
    hyphens, then by the first words of the name when only one channel starts that way."""
    raw = MENTION_RE.sub(" ", str(text or "")).lower()
    if _SAME_RE.search(re.sub(r"^\s*[a-f][：:.]\s*", "", raw.strip())):
        return "same", []
    if _QUESTION_RE.search(raw):       # 11-20 "lu's portfolio 怎么没有呢…第三位的吗？" is a question, not a new list
        return "", []
    raw = re.sub(r"['’]s\b", "", raw)  # "lu's portfolio" is lu-portfolio
    t = _norm(raw)
    words = set(re.findall(r"[a-z0-9]+", raw))
    found = []
    for c in sorted(channels, key=lambda c: -len(_norm(c))):       # longest first
        n = _norm(c)
        if n and n in t:
            found.append(c)
            t = t.replace(n, " ")
    for c in channels:
        if c in found:
            continue
        toks = [x for x in re.split(r"[^a-z0-9]+", c.lower()) if x]
        if not toks:
            continue
        two = "".join(toks[:2])
        same_two = [o for o in channels if "".join(re.split(r"[^a-z0-9]+", o.lower())[:2]) == two]
        same_one = [o for o in channels if re.split(r"[^a-z0-9]+", o.lower())[0] == toks[0]]
        if (len(toks) >= 2 and len(two) >= 6 and two in t and len(same_two) == 1) \
                or (len(toks[0]) >= 3 and toks[0] in words and len(same_one) == 1):
            found.append(c)
    if True:                           # also after exact hits: last resort: she says "lumi storytelling", the channel is lumin-sotry-telling
        for c in channels:
            n = _norm(c)
            if c in found or len(n) < 12:
                continue
            for w in range(len(n) - 2, len(n) + 3):
                if any(SequenceMatcher(None, n, t[i:i + w]).ratio() >= 0.88 for i in range(max(0, len(t) - w + 1))):
                    found.append(c)
                    break
    if found:
        return ("add" if _ADD_RE.search(raw) else "set"), [c for c in channels if c in found]
    if re.search(r"别的|其他|其它|剩下", raw):
        return "keep", []          # "别的今天先不要做": that's already how it works; never wipes the choice
    if _ALL_RE.search(raw):
        return "all", []
    if _NONE_RE.search(raw):
        return "none", []
    return "", []


def question(owner: str, recent: list[str]) -> tuple[str, list[str]]:
    opts = recent[:4] + [ALL, NONE]
    return (f"@{owner} 今天做哪几个项目？点一个；要选多个，就在最后一行打字，例如「{'、'.join(recent[:2]) or '项目名'}」。"
            f"没选的项目今天不发提醒，也不为它 @ 任何人。之后想改，直接在这里写「今天做 …」「加上 …」。", opts)


def confirm(kind: str, chans: list[str]) -> str:
    tail = "要改就在和 Scranton 的私信里写「今天做 …」或「加上 …」。"
    if kind == "all":
        return "好，今天所有项目都照常提醒。" + tail
    if kind == "none" or not chans:
        return "好，今天不发任何项目提醒，也不为项目 @ 人。" + tail
    return f"好，今天只做：{'、'.join(chans)}。其他项目不提醒、不 @ 人。" + tail


def kept_text(prev: tuple[bool, list[str]]) -> str:
    what = "所有项目" if prev[0] else "、".join(prev[1])
    return f"今天沿用上次的项目：{what}。不用回；要改就在这里写「今天做 …」「加上 …」或「全部」。"


def help_text(state, channels) -> str:
    if state is None:
        cur = "今天还没选项目，所以现在不发任何提醒。"
    elif state[0]:
        cur = "今天：所有项目都提醒。"
    else:
        cur = f"今天只做：{'、'.join(state[1])}。" if state[1] else "今天不发项目提醒。"
    return (cur + " 在这里可以这样写：「今天做 项目名、项目名」｜「加上 项目名」｜「全部」｜「今天不做」。"
            "项目名：" + "、".join(channels))
