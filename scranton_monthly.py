"""Monthly review (Lu, 12-03: "统计退回、不满、继续的比例，按模型和按 Bot 分开看…每月跑一次").

Counts what is written down in Scranton, not guessed from agent transcripts:
  - review verdicts (QA / 视觉 / 初审 / 法务 通过|要改 <sha>) on each maker's work, so a return rate;
  - what Lu said about each teammate's work, how much of it was a correction, how much a nudge;
  - the decisions she was pulled in for (Lauren Tan: which steps still wait on a person).

Corrections are found by words ("不对", "重做"…) and are a hint, not a verdict: she often asks
"为什么" without being unhappy. The return rate is the number to act on.
"""
from __future__ import annotations

import re
import time
from collections import Counter, defaultdict

VERDICT_BY = {"QA": "qa", "视觉": "visualqa", "初审": "review", "法务": "legal"}
REVIEWERS = set(VERDICT_BY.values())
NOT_MAKERS = REVIEWERS | {"pm", "harness", "ops", "help"}
SYSTEM = {"Scranton", "system", "scranton"}

PR = re.compile(r"https://github\.com/[\w.-]+/[\w.-]+/pull/\d+")
VERDICT = re.compile(r"(QA|视觉|初审|法务) ?(通过|要改) ?([0-9a-f]{7,40})")
MENTION = re.compile(r"@([\w-]+)")
ROW = re.compile(r"行\s*(\d+)")
# A decision: she picks an option or says yes. Not feedback on the work.
PICK = re.compile(r"^\s*(?:@[\w-]+\s*)*(?:\d?[A-Da-d][：:.、]|合\b|合吧|好\b|可以|对\b|行\b|ok\b|装\b)", re.I)
MERGE = re.compile(r"^\s*(?:@[\w-]+\s*)*(?:[A-Da-d][：:.、]\s*)?(?:可以)?合(?:吧|并)?\s*(?:[（(].*)?$")
CORRECTION = re.compile(r"不对|不行|不好|错了|重做|重新做|太.{0,6}了|奇怪|难看|丑|乱|还是不|怎么又|又是|不是我要|"
                        r"不要这样|没对齐|不清楚|看不懂|有问题|矬|糊|歪|卡顿|不顺")
NUDGE = re.compile(r"催一下|还没|怎么样了|进度|在吗|什么时候|多久|好了吗|做完了吗|卡住|停了|没在做")
NEEDS_CHANGES = re.compile(r"^\s*还不行[:：]")


def _base(name: str) -> str:
    return re.sub(r"-\d+$", "", str(name or ""))


def _own_text(text: str) -> str:
    """Her words without the quoted message she replied to."""
    return "\n".join(ln for ln in str(text or "").splitlines() if not ln.startswith(">"))


def month_bounds(month: str) -> tuple[float, float]:
    y, m = (int(x) for x in month.split("-"))
    start = time.mktime((y, m, 1, 0, 0, 0, 0, 0, -1))
    ny, nm = (y + 1, 1) if m == 12 else (y, m + 1)
    return start, time.mktime((ny, nm, 1, 0, 0, 0, 0, 0, -1))


def previous_month(month: str) -> str:
    y, m = (int(x) for x in month.split("-"))
    return f"{y - 1}-12" if m == 1 else f"{y}-{m - 1:02d}"


def build(messages: list[dict], team: dict, owner: str, start: float, end: float,
          agent_days: dict | None = None) -> dict:
    """team: config agents {name: {label, command, model…}}. agent_days, from the token report:
    {agent: {"YYYY-MM-DD": {model: [tokens, usd]}}} for the models and dollars, when known."""
    names = {_base(n) for n in team}
    makers = names - NOT_MAKERS
    by_id = {m["id"]: m for m in messages}
    ordered = sorted(messages, key=lambda m: m["id"])
    in_range = [m for m in ordered if start <= float(m.get("timestamp") or 0) < end]

    # Who opened each PR: the first maker to post its link.
    author: dict[str, str] = {}
    for m in ordered:
        s = _base(m.get("sender"))
        if s in makers:
            for u in PR.findall(m.get("text") or ""):
                author.setdefault(u, s)

    def pr_of(m, depth=0):
        found = PR.findall(m.get("text") or "")
        if found:
            return found[0]
        r = by_id.get(m.get("reply_to"))
        return pr_of(r, depth + 1) if r and depth < 3 else None

    # ---- review verdicts on each maker's work
    verdicts: dict[str, Counter] = defaultdict(Counter)
    seen, unattributed = set(), 0
    for m in in_range:
        s = _base(m.get("sender"))
        if s not in REVIEWERS:
            continue
        for kind, verdict, sha in VERDICT.findall(m.get("text") or ""):
            if VERDICT_BY[kind] != s or (s, sha[:7]) in seen:
                continue        # only the reviewer's own verdict, once per commit
            seen.add((s, sha[:7]))
            u = pr_of(m)
            who = author.get(u) if u else None
            if not who:
                hs = [_base(h) for h in MENTION.findall(m.get("text") or "") if _base(h) in makers]
                who = hs[0] if hs else None
            if not who:
                unattributed += 1
                continue
            verdicts[who][f"{kind}{verdict}"] += 1

    # Pictures and pages without a commit (OUTBOX images, a Vercel preview): visual QA and QA write
    # 「通过」/「要改」/「不通过」 near the start, addressed to the maker. Counted once per message.
    loose_fail = re.compile(r"不通过|要改|退回|没过|不过(?!滤)|对照不通")
    loose_pass = re.compile(r"(?<![不限写报])通过|过了")
    # "收到…不写视觉通过", "不能据此报整页通过": talk about a verdict, not one
    not_verdict = re.compile(r"收到|已读|已记|不写|不能|不会|冒充|等\s*\S{0,12}交|待改")
    for m in in_range:
        s = _base(m.get("sender"))
        text = m.get("text") or ""
        if s not in ("visualqa", "qa") or VERDICT.search(text):
            continue
        head = _own_text(text)[:120]
        kind = "fail" if loose_fail.search(head) else \
            "pass" if loose_pass.search(head[:80]) and not not_verdict.search(head) else None
        if not kind:
            continue
        u = pr_of(m)
        who = author.get(u) if u else None
        if not who:
            hs = [_base(h) for h in MENTION.findall(head) if _base(h) in makers]
            who = hs[0] if hs else None
        if who:
            verdicts[who][("视觉" if s == "visualqa" else "QA") + ("看图要改" if kind == "fail" else "看图通过")] += 1

    # ---- what she said about whose work
    row_owner: dict = {}
    bare = re.compile(r"(?<![\w/-])(" + "|".join(sorted(map(re.escape, makers), key=len, reverse=True)) + r")(?![\w-])") \
        if makers else None

    def owner_of(m) -> str:
        own = _own_text(m.get("text"))
        hs = [_base(h) for h in MENTION.findall(own) if _base(h) in names and _base(h) != "pm"]
        if hs:
            return hs[0]
        r = by_id.get(m.get("reply_to"))
        for _ in range(3):
            if not r:
                break
            s = _base(r.get("sender"))
            if s in makers:
                return s
            hs = [_base(h) for h in MENTION.findall(_own_text(r.get("text"))) if _base(h) in makers]
            if hs:
                return hs[0]
            r = by_id.get(r.get("reply_to"))
        ch = m.get("channel") or "general"
        r = by_id.get(m.get("reply_to"))
        rows = [int(x) for x in ROW.findall(own)] or [int(x) for x in ROW.findall((r or {}).get("text") or "")]
        for n in rows:
            if (ch, n) in row_owner:
                return row_owner[(ch, n)]
        if r and bare:
            found = bare.findall(_own_text(r.get("text")))
            if found:
                return Counter(found).most_common(1)[0][0]
        return "pm"

    about, corrections, nudges, changes = Counter(), Counter(), Counter(), Counter()
    decisions = Counter()
    asked_by = Counter()
    for m in ordered:
        s = _base(m.get("sender"))
        text = _own_text(m.get("text"))
        if s != owner:
            if s not in SYSTEM:
                mk = s if s in makers else next((_base(h) for h in MENTION.findall(text) if _base(h) in makers), None)
                if mk:
                    for n in ROW.findall(text)[:3]:
                        row_owner[(m.get("channel") or "general", int(n))] = mk
                if start <= float(m.get("timestamp") or 0) < end and re.search(rf"@{re.escape(owner)}\b", text):
                    asked_by[s] += 1
            continue
        if not (start <= float(m.get("timestamp") or 0) < end):
            continue
        if MERGE.match(text):
            decisions["merge"] += 1
            continue
        if PICK.match(text):
            decisions["choice"] += 1
            continue
        who = owner_of(m)
        about[who] += 1
        if NEEDS_CHANGES.match(text):
            changes[who] += 1
            decisions["feedback"] += 1
        elif CORRECTION.search(text):
            corrections[who] += 1
            decisions["feedback"] += 1
        elif NUDGE.search(text):
            nudges[who] += 1
            decisions["nudge"] += 1
        else:
            decisions["other"] += 1

    sent = Counter(_base(m.get("sender")) for m in in_range)

    # ---- models and dollars from the token report
    def models_of(name: str):
        days = (agent_days or {}).get(name) or {}
        lo, hi = time.strftime("%Y-%m-%d", time.localtime(start)), time.strftime("%Y-%m-%d", time.localtime(end - 1))
        tok, usd, priced = Counter(), 0.0, False
        for day, per in days.items():
            if lo <= day <= hi:
                for model, (t, u) in per.items():
                    tok[model or "?"] += t
                    if u is not None:
                        usd += u
                        priced = True
        total = sum(tok.values())
        if total:
            return [{"model": k, "share": round(100 * v / total)} for k, v in tok.most_common(3)], \
                (round(usd, 2) if priced else None), "log"
        cfg = team.get(name) or {}
        model = str(cfg.get("model") or "")
        return ([{"model": model, "share": 100}] if model else []), None, "setting"

    rows = []
    for name in sorted(names):
        v = verdicts.get(name, Counter())
        reviewed = sum(v.values())
        returned = sum(n for k, n in v.items() if k.endswith("要改"))   # incl. 看图要改
        if not (reviewed or about.get(name) or sent.get(name)):
            continue
        models, usd, source = models_of(name)
        cfg = team.get(name) or {}
        lu = about.get(name, 0)
        rows.append({
            "name": name, "label": str(cfg.get("label") or name), "app": str(cfg.get("command") or ""),
            "models": models, "model_from": source, "usd": usd, "messages": sent.get(name, 0),
            "reviewed": reviewed, "returned": returned,
            "return_pct": round(100 * returned / reviewed) if reviewed else None,
            "verdicts": dict(v),
            "lu_about": lu, "corrections": corrections.get(name, 0) + changes.get(name, 0),
            "correction_pct": round(100 * (corrections.get(name, 0) + changes.get(name, 0)) / lu) if lu else None,
            "nudges": nudges.get(name, 0),
        })
    rows.sort(key=lambda r: (-(r["reviewed"] + r["lu_about"]), r["name"]))
    return {
        "start": start, "end": end, "teammates": rows,
        "you": {"decisions": dict(decisions), "asked_by": asked_by.most_common(6),
                "total": sum(decisions.values())},
        "unattributed_verdicts": unattributed,
    }


def summary_lines(cur: dict, prev: dict | None = None, min_reviewed: int = 10, min_notes: int = 15) -> list[str]:
    """A few plain lines for the 1st-of-month post: only what may call for a change."""
    out = []
    rows = cur.get("teammates") or []
    old = {r["name"]: r for r in ((prev or {}).get("teammates") or [])}
    ranked = [r for r in rows if r["reviewed"] >= min_reviewed and r["return_pct"] is not None]
    if ranked:
        worst = max(ranked, key=lambda r: r["return_pct"])
        if worst["return_pct"] >= 20:
            was = old.get(worst["name"], {}).get("return_pct")
            out.append(f"{worst['label']}：{worst['reviewed']} 次审查里被打回 {worst['returned']} 次（{worst['return_pct']}%"
                       + (f"，上月 {was}%" if was is not None else "") + "）。看角色卡或换模型。")
    talked = [r for r in rows if r["lu_about"] >= min_notes and r["correction_pct"] is not None and r["name"] != "pm"]
    if talked:
        worst = max(talked, key=lambda r: r["correction_pct"])
        if worst["correction_pct"] >= 20:
            out.append(f"{worst['label']}：你说到它的活 {worst['lu_about']} 次，其中约 {worst['correction_pct']}% 是纠正。"
                       "这个数靠关键词，先看具体是哪类问题。")
    for r in rows:
        o = old.get(r["name"])
        if not o or not r["models"] or not o.get("models"):
            continue
        if r["models"][0]["model"] != o["models"][0]["model"] and r["reviewed"] >= min_reviewed and o.get("reviewed", 0) >= min_reviewed:
            better = (r["return_pct"] or 0) <= (o.get("return_pct") or 0)
            out.append(f"{r['label']} 换了模型（{o['models'][0]['model']} → {r['models'][0]['model']}）："
                       f"打回率 {o.get('return_pct')}% → {r['return_pct']}%，{'保留' if better else '考虑换回'}。")
    chased = [r for r in rows if r.get("nudges", 0) >= 20]
    if chased:
        top = max(chased, key=lambda r: r["nudges"])
        out.append(f"你催了{top['label']} {top['nudges']} 次（问进度、「继续」）。看它是不是做完不报、或卡住不说。")
    priced = [r for r in rows if r.get("usd")]
    if priced:
        top = max(priced, key=lambda r: r["usd"])
        total = sum(r["usd"] for r in priced)
        if total and top["usd"] / total >= 0.35:
            out.append(f"{top['label']} 占这个月 API 折合价的 {round(100 * top['usd'] / total)}%（${round(top['usd'])}）。")
    d = (cur.get("you") or {}).get("decisions") or {}
    if d.get("merge", 0) >= 20:
        out.append(f"你这个月回了 {d['merge']} 次「合」。")
    return out
