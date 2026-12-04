"""What Lu would most likely send next, written by a small model, offered in the empty message box.

Lu, 12-04: "CodeX 现在比如说改东西，它都会直接给你出提示词，按 Tab 就可以了" → she chose an AI-written
suggestion (not rules). One suggestion per message waiting on her, cached; a daily cap; the model runs
headless with no tools, no MCP, no settings and no saved session, so it can't act and doesn't show up
in the token report as a teammate.
"""
import asyncio
import os
import re
import shutil
import tempfile
import time

DEFAULTS = {
    "enabled": True,
    # the cheapest Claude: print mode, no tools, no MCP servers, no hooks/settings, nothing saved
    "command": ["claude", "-p", "--model", "claude-haiku-5-5", "--tools", "", "--strict-mcp-config",
                "--setting-sources", "", "--no-session-persistence"],
    "daily_cap": 150,
    "timeout_s": 25,
}

SYSTEM = (
    "你替 Lu 写她在团队聊天里下一句最可能发的话。Lu 是产品设计师，在指挥一组 AI 队友。"
    "规则：只输出这句话本身，不加引号、不解释。中文口语，短，一到两句。"
    "要具体：点名谁（@handle）、在哪一版或哪一行上改、只改什么、交什么（例如原速视频）。"
    "对方给了带字母的选项，就写「A：…」这样的格式，挑对方标了推荐的，除非上下文显示 Lu 不满意。"
    "队友交的东西 Lu 之前反复不满意，就写出具体要改的点，不写客套话。"
    "不确定 Lu 会说什么，就写一句最有用的追问。不编造数字和文件名。"
    "只回应「Lu 现在要回的是这条」说的事；「说话的样子」只学语气，里面提到的别的项目和内容一律不用。"
)

_cache: dict = {}            # (channel, target id) -> text
_count = {"day": "", "n": 0}
_inflight: dict = {}


def settings(config: dict) -> dict:
    s = dict(DEFAULTS)
    s.update(((config or {}).get("suggest") or {}))
    return s


def _short(text: str, n: int) -> str:
    t = re.sub(r"\s+", " ", str(text or "")).strip()
    return t if len(t) <= n else t[:n] + "…"


def pick_target(messages: list[dict], owner: str, reply_to: int | None) -> dict | None:
    """The message Lu is answering: the one she opened a reply on, else the newest message in the
    channel from a teammate that names her or carries choices for her."""
    by_id = {int(m["id"]): m for m in messages if m.get("id") is not None}
    if reply_to is not None and int(reply_to) in by_id:
        return by_id[int(reply_to)]
    tag = "@" + owner.lower()
    for m in reversed(messages):
        if m.get("type", "chat") not in ("chat", "decision"):
            continue
        if str(m.get("sender", "")).lower() == owner.lower():
            return None                       # she spoke last: nothing waiting on her
        if tag in str(m.get("text", "")).lower() or m.get("type") == "decision" or m.get("choices"):
            return m
    return None


def build_prompt(target: dict, context: list[dict], mine: list[dict], labels: dict) -> str:
    name = lambda h: labels.get(str(h).split("-")[0].lower(), h)   # noqa: E731
    lines = ["最近的对话（旧→新）："]
    for m in context:
        lines.append(f"- {name(m.get('sender'))}（@{m.get('sender')}）：{_short(m.get('text'), 500)}")
    lines.append("")
    lines.append(f"Lu 现在要回的是这条（@{target.get('sender')}）：{_short(target.get('text'), 1200)}")
    if mine:
        lines.append("")
        lines.append("Lu 平时说话的样子（只学语气，不用内容）：")
        lines += [f"- {_short(m.get('text'), 160)}" for m in mine]
    lines.append("")
    lines.append("Lu 下一句：")
    return "\n".join(lines)


def _clean(out: str) -> str:
    t = (out or "").strip().splitlines()
    t = [x for x in t if x.strip()]
    if not t:
        return ""
    s = " ".join(x.strip() for x in t[:3])
    s = s.strip().strip("“”\"'「」").strip()
    s = re.sub(r"^(Lu[：:]\s*|下一句[：:]\s*)", "", s)
    return s[:400]


async def run_model(cfg: dict, prompt: str) -> tuple[str, str]:
    cmd = list(cfg.get("command") or DEFAULTS["command"])
    if not cmd or not shutil.which(cmd[0]):
        return "", f"{cmd[0] if cmd else 'command'} not found"
    if cmd[0] == "claude" and "--system-prompt" not in cmd:
        cmd += ["--system-prompt", SYSTEM]
        body = prompt
    else:
        body = SYSTEM + "\n\n" + prompt
    work = tempfile.mkdtemp(prefix="sc-suggest-")      # an empty folder: no project files to read
    env = {k: v for k, v in os.environ.items() if not k.startswith("SCRANTON_")}
    try:
        p = await asyncio.create_subprocess_exec(*cmd, cwd=work, env=env, stdin=asyncio.subprocess.PIPE,
                                                 stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
        try:
            out, err = await asyncio.wait_for(p.communicate(body.encode("utf-8")), timeout=float(cfg.get("timeout_s", 25)))
        except asyncio.TimeoutError:
            p.kill()
            return "", "timed out"
        if p.returncode != 0:
            return "", (err.decode("utf-8", "replace").strip() or f"exit {p.returncode}")[-300:]
        return _clean(out.decode("utf-8", "replace")), ""
    finally:
        shutil.rmtree(work, ignore_errors=True)


async def suggest(store, config: dict, channel: str, reply_to: int | None, owner: str, labels: dict,
                  runner=None) -> dict:
    cfg = settings(config)
    if not cfg.get("enabled"):
        return {"text": "", "why": "off"}
    if reply_to is not None:
        got = store.get_by_id(int(reply_to))
        if got and got.get("channel"):
            channel = got["channel"]          # the conversation is where that message is
    recent = store.get_recent(40, channel=channel)
    if reply_to is not None and not any(int(m["id"]) == int(reply_to) for m in recent):
        got = store.get_by_id(int(reply_to))
        if got:
            recent = recent + [got]
    target = pick_target(recent, owner, reply_to)
    if not target:
        return {"text": "", "why": "nothing waiting on you"}
    key = (channel, int(target["id"]))
    if key in _cache:
        return {"text": _cache[key], "for": key[1]}
    day = time.strftime("%Y-%m-%d")
    if _count["day"] != day:
        _count.update(day=day, n=0)
    if _count["n"] >= int(cfg.get("daily_cap", 150)):
        return {"text": "", "why": "daily cap"}
    if key in _inflight:
        return await _inflight[key]

    async def work():
        tid = int(target["id"])
        thread = [m for m in recent if int(m["id"]) < tid and (m.get("reply_to") == target.get("reply_to")
                                                                 or m.get("id") == target.get("reply_to"))]
        context = (thread or [m for m in recent if int(m["id"]) < tid])[-6:]
        # her tone, from short lines only, so other projects' details don't leak in
        mine = [m for m in store.get_recent(200) if str(m.get("sender", "")).lower() == owner.lower()
                and not str(m.get("text", "")).startswith(">") and len(str(m.get("text", ""))) <= 40][-5:]
        _count["n"] += 1
        text, err = await (runner or run_model)(cfg, build_prompt(target, context, mine, labels))
        if text:
            _cache[key] = text
            if len(_cache) > 500:
                _cache.pop(next(iter(_cache)))
        return {"text": text, "for": tid, **({"why": err} if err else {})}

    task = asyncio.ensure_future(work())
    _inflight[key] = task
    try:
        return await task
    finally:
        _inflight.pop(key, None)
