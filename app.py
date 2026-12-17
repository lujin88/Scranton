"""agentchattr — FastAPI web UI + agent auto-trigger."""

from safe_io import atomic_write, quarantine
import os
import asyncio
import json
import re as _re
import time as _time_feed
_VIA_RE = _re.compile(r"[a-z][a-z0-9 -]{0,19}")   # "via Claude": who sent a message on your behalf
import sys
import threading
import uuid
import logging
from pathlib import Path

from fastapi import FastAPI, WebSocket, WebSocketDisconnect, UploadFile, File, Form
from fastapi.requests import Request
from fastapi.responses import FileResponse, JSONResponse, Response
from starlette.middleware.base import BaseHTTPMiddleware

from store import MessageStore
from rules import RuleStore
from summaries import SummaryStore
from jobs import JobStore
from schedules import ScheduleStore, parse_schedule_spec
import scranton_quota as _sc_quota
import scranton_due as _sc_due_mod
import scranton_quota_ask as _sc_qask
import scranton_today as _sc_today_mod
import scranton_said as _sc_said_mod
import scranton_apikeys as _sc_keys
from router import Router
from agents import AgentTrigger
from registry import RuntimeRegistry
from session_store import SessionStore, validate_session_template
from session_engine import SessionEngine

log = logging.getLogger(__name__)

app = FastAPI(title="Scranton")

# --- globals (set by configure()) ---
store: MessageStore | None = None
rules: RuleStore | None = None
summaries: SummaryStore | None = None
jobs: JobStore | None = None
schedules: ScheduleStore | None = None
router: Router | None = None
agents: AgentTrigger | None = None
registry: RuntimeRegistry | None = None
session_store: SessionStore | None = None
session_engine: SessionEngine | None = None
config: dict = {}
ws_clients: set[WebSocket] = set()

# --- Security: session token (set by configure()) ---
session_token: str = ""

# Room settings (persisted to data/settings.json)
room_settings: dict = {
    "title": "Scranton",
    # Shown beside the title, so several servers can be told apart without
    # renaming the product itself. "" hides it.
    "subtitle": "",
    "username": "user",
    "font": "sans",
    "channels": ["general"],
    "history_limit": "all",
    "contrast": "normal",
    "custom_roles": [],
}

HISTORY_CAP = 1000  # messages per channel sent when a page opens
INITIAL_HISTORY = 150   # ...of which the page gets this many now; older ones load on scroll-up

# Channel validation
_CHANNEL_NAME_RE = _re.compile(r'^[a-z0-9][a-z0-9\-]{0,19}$')

# Agent hats (persisted to data/hats.json)
agent_hats: dict[str, str] = {}  # { agent_name: svg_string }


def _hats_path() -> Path:
    data_dir = config.get("server", {}).get("data_dir", "./data")
    return Path(data_dir) / "hats.json"


def _load_hats():
    # Scranton: hats are off. They were inline SVG from agents, which can carry script.
    global agent_hats
    agent_hats = {}


def _save_hats():
    p = _hats_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    atomic_write(p, json.dumps(agent_hats), "utf-8")


def _sanitize_svg(svg: str) -> str:
    """Strip dangerous content from SVG string."""
    svg = _re.sub(r'<script[^>]*>.*?</script>', '', svg, flags=_re.DOTALL | _re.IGNORECASE)
    svg = _re.sub(r'\bon\w+\s*=', '', svg, flags=_re.IGNORECASE)
    svg = _re.sub(r'javascript\s*:', '', svg, flags=_re.IGNORECASE)
    return svg


def set_agent_hat(agent: str, svg: str) -> str | None:
    """Validate, sanitize, and store a hat SVG. Returns error string or None."""
    return "Hats are turned off in Scranton."
    svg = svg.strip()
    if not svg.lower().startswith("<svg"):
        return "Hat must be an SVG element (starts with <svg)."
    if len(svg) > 5120:
        return "Hat SVG too large (max 5KB)."
    svg = _sanitize_svg(svg)
    agent_hats[agent.lower()] = svg
    _save_hats()
    if _event_loop:
        asyncio.run_coroutine_threadsafe(broadcast_hats(), _event_loop)
    return None


def clear_agent_hat(agent: str):
    """Remove an agent's hat."""
    key = agent.lower()
    if key in agent_hats:
        del agent_hats[key]
        _save_hats()
        if _event_loop:
            asyncio.run_coroutine_threadsafe(broadcast_hats(), _event_loop)


def _settings_path() -> Path:
    data_dir = config.get("server", {}).get("data_dir", "./data")
    return Path(data_dir) / "settings.json"


ROOM_SUBTITLE_MAX = 40


def normalize_room_subtitle(value):
    """Clean a room subtitle, or return None if it is not usable.

    Collapses any internal whitespace so a pasted newline cannot break the
    header across two lines, and caps the length so a long name cannot crowd
    out the rest of the header.
    """
    if not isinstance(value, str):
        return None
    return " ".join(value.split())[:ROOM_SUBTITLE_MAX]


def apply_room_subtitle(new: dict):
    """Apply a subtitle from a settings payload, if present and usable."""
    if "subtitle" not in new:
        return
    cleaned = normalize_room_subtitle(new["subtitle"])
    if cleaned is not None:
        room_settings["subtitle"] = cleaned


_settings_loaded_from = ""   # which settings.json this process read; only that one may be written


def _load_settings():
    global _settings_loaded_from
    p = _settings_path()
    _settings_loaded_from = str(p.resolve())
    if p.exists():
        try:
            saved = json.loads(p.read_text("utf-8"))
            room_settings.update(saved)
        except Exception:
            moved = quarantine(p)   # keep the broken file instead of overwriting it
            print(f"  settings.json couldn't be read; kept a copy at {moved}")
    # settings.json is hand-editable, so the file bypasses every check the
    # live update path applies. Re-normalise on load rather than trust it.
    room_settings["subtitle"] = normalize_room_subtitle(room_settings.get("subtitle")) or ""
    # Ensure "general" always exists and is first
    if "channels" not in room_settings or not room_settings["channels"]:
        room_settings["channels"] = ["general"]
    elif "general" not in room_settings["channels"]:
        room_settings["channels"].insert(0, "general")
    # Scranton: your display name defaults to [team].owner until you change it.
    _owner = str((config or {}).get("team", {}).get("owner", "") or "").strip()
    if _owner and room_settings.get("username", "user") == "user":
        room_settings["username"] = _owner[:20]
    # Scranton: channels listed under [team].channels in config.toml always
    # exist. Channels you add in the UI are kept too; nothing is removed.
    # Each one is added once; if you later delete or rename it, it stays gone.
    seeded = set(room_settings.get("seeded_channels", []) or [])
    for ch in (config or {}).get("team", {}).get("channels", []) or []:
        ch = str(ch).strip().lower()
        if not _CHANNEL_NAME_RE.match(ch) or ch in seeded:
            continue
        if ch not in room_settings["channels"]:
            room_settings["channels"].append(ch)
        seeded.add(ch)
    room_settings["seeded_channels"] = sorted(seeded)

    # Scranton: who is in each channel. [team.members] in config.toml fills a channel the
    # first time; after that Lu's adds and removes in the UI are kept.
    members = room_settings.get("channel_members")
    if not isinstance(members, dict):
        members = {}
    known = set((config or {}).get("agents", {}))
    seeded_m = set(room_settings.get("seeded_members", []) or [])
    for ch, names in ((config or {}).get("team", {}).get("members", {}) or {}).items():
        ch = str(ch).strip().lower()
        if ch in seeded_m or not isinstance(names, list):
            continue
        cur = [n for n in members.get(ch, []) if n in known]
        for n in names:
            n = str(n).strip().lower()
            if n in known and n not in cur:
                cur.append(n)
        members[ch] = cur
        seeded_m.add(ch)
    room_settings["channel_members"] = {ch: [n for n in ns if n in known] for ch, ns in members.items()
                                        if isinstance(ns, list)}
    room_settings["seeded_members"] = sorted(seeded_m)


_last_logged: dict = {}


def _log_rate_limited(what: str, every: float = 300):
    """log.exception at most once per `every` seconds per kind: loud enough to find, not a flood."""
    import time as _t
    now = _t.time()
    if now - _last_logged.get(what, 0) >= every:
        _last_logged[what] = now
        log.exception(what)


def _label_of(name: str) -> str:
    """The name Lu sees for a teammate (its label), not the handle."""
    base = str(name).split("-")[0]
    agents_cfg = (config or {}).get("agents", {}) or {}
    return str((agents_cfg.get(name) or agents_cfg.get(base) or {}).get("label") or name)


def _sc_stall_guard(): pass   # holds .at: when the presence loop last ran


def _report_start(res: dict, channel: str, why: str):
    """Tell the channel which teammates are starting and which can't."""
    team = (config or {}).get("agents", {})
    label = lambda n: str(team.get(n, {}).get("label", n))
    if res.get("started"):
        names = "、".join(label(n) for n in res["started"])
        store.add("system", f"Starting {names}. They'll reply in a few seconds.",
                  msg_type="system", channel=channel)
    for n, reason in (res.get("failed") or {}).items():
        store.add("system", f"{label(n)} can't start: {reason}.", msg_type="system", channel=channel)


def _channel_members(ch: str) -> list[str]:
    return list((room_settings.get("channel_members") or {}).get(ch, []))


def _add_members(ch: str, names: list[str]) -> list[str]:
    """Add configured teammates to a channel. Returns the ones that were new."""
    if ch.startswith("dm-") or ch not in room_settings.get("channels", []):
        return []
    known = (config or {}).get("agents", {})
    cur = _channel_members(ch)
    added = [n for n in dict.fromkeys(names) if n in known and n not in cur]
    if added:
        room_settings.setdefault("channel_members", {})[ch] = cur + added
    return added


# Texts that shipped before Scranton remembered what it seeded, so old installs still update.
_OLD_SCHEDULE_TEXTS = {
    "daily-plan": "今日计划：按 handoff.md「下一步」和各人手上的活，列出今天每个人做什么（谁｜做什么｜要不要等 Lu），最后一行写今天需要 @Lu 决定的事（没有就写没有）。不超过 10 行。",
    "daily-summary": "每日总结：今天做完了什么（附 PR 链接）｜卡在哪、谁卡住了｜等 Lu 决定的事｜明天先做什么。只写真实发生的，不超过 10 行，最后 @Lu。",
}


def _seed_team_schedules(cfg: dict):
    """Scranton: [[team.schedules]] in config.toml become recurring posts, e.g. the 21:00
    "@pm daily backup" that harness-core asks for. Each one is created once (keyed by its
    'id'); deleting it in the UI keeps it deleted. Posted by "Scranton", so no teammate
    has to stay awake for it."""
    if not schedules:
        return
    seeded = set(room_settings.get("seeded_schedules", []) or [])
    if getattr(schedules, "lost", False):
        seeded = set()   # schedules.json was unreadable: bring the built-in ones back
    changed = False
    for item in (cfg or {}).get("team", {}).get("schedules", []) or []:
        sid = str(item.get("id", "")).strip()
        at = str(item.get("daily_at", "")).strip()
        to = [str(t).strip().lower() for t in (item.get("to") or []) if str(t).strip()]
        text = str(item.get("text", "")).strip()
        if not sid or sid in seeded or not _re.fullmatch(r"\d{1,2}:\d{2}", at) or not to or not text:
            continue
        try:
            created = schedules.create(prompt=text, targets=to, channel=str(item.get("channel", "general")),
                                       interval_seconds=86400, daily_at=at, created_by="Scranton")
        except ValueError:
            continue
        room_settings.setdefault("seeded_schedule_ids", {})[sid] = created.get("id")
        seeded.add(sid)
        changed = True
    # The 21:00 backup used to carry the summary too; the summary is its own post now.
    for s in schedules.list_all():
        if s.get("created_by") == "Scranton" and str(s.get("prompt", "")).startswith("每日备份和每日总结"):
            new = next((str(i.get("text", "")) for i in (cfg or {}).get("team", {}).get("schedules", []) or [] if i.get("id") == "daily-backup"), "")
            if new:
                schedules.set_fields(s["id"], prompt=new)
                room_settings.setdefault("seeded_schedule_ids", {})["daily-backup"] = s["id"]
                changed = True
    # Config text changed since it was seeded: update the post, unless Lu edited it in the UI.
    texts = room_settings.setdefault("seeded_schedule_texts", {})
    live = {s.get("id"): s for s in schedules.list_all()}
    for item in (cfg or {}).get("team", {}).get("schedules", []) or []:
        sid = str(item.get("id", "")).strip()
        text = str(item.get("text", "")).strip()
        sched = live.get((room_settings.get("seeded_schedule_ids", {}) or {}).get(sid))
        if not sid or not text or not sched:
            continue
        base = texts.get(sid) or _OLD_SCHEDULE_TEXTS.get(sid, text)
        if sched.get("prompt") == base and base != text:
            schedules.set_fields(sched["id"], prompt=text)
            changed = True
        if texts.get(sid) != text and sched.get("prompt") in (base, text):
            texts[sid] = text
            changed = True
    if changed:
        room_settings["seeded_schedules"] = sorted(seeded)
        _save_settings()


def _daily_ids(cfg: dict) -> list[str]:
    ids = room_settings.get("seeded_schedule_ids", {}) or {}
    daily = [str(i.get("id")) for i in (cfg or {}).get("team", {}).get("schedules", []) or [] if i.get("daily")]
    return [ids[d] for d in daily if d in ids]


def _save_settings():
    p = _settings_path()
    # 12-04: the local settings.json once came back with 3 of its 21 channels. Something saved the
    # built-in defaults over it before reading it. A process that never read this file doesn't write it.
    if str(p.resolve()) != _settings_loaded_from:
        log.warning("settings not saved: %s was never loaded by this process", p)
        return
    p.parent.mkdir(parents=True, exist_ok=True)
    atomic_write(p, json.dumps(room_settings, indent=2), "utf-8")


def _extract_agent_token(request: Request) -> str:
    auth = request.headers.get("authorization", "")
    if auth and auth.lower().startswith("bearer "):
        return auth[7:].strip()
    return request.headers.get("x-agent-token", "").strip()


def _resolve_authenticated_agent(request: Request) -> dict | None:
    if not registry:
        return None
    token = _extract_agent_token(request)
    if not token:
        return None
    return registry.resolve_token(token)


# --- Security middleware ---
# Paths that don't require the session token (public assets).
_PUBLIC_PREFIXES = ("/", "/static/")


def _install_security_middleware(token: str, cfg: dict):
    """Add token validation and origin checking middleware to the app."""
    import app as _self
    _self.session_token = token
    port = cfg.get("server", {}).get("port", 8300)
    allowed_origins = {
        f"http://127.0.0.1:{port}",
        f"http://localhost:{port}",
    }
    # Scranton: extra origins for phone access through Tailscale Serve,
    # e.g. "https://mac-mini.tail1234.ts.net". Exact match only, no wildcards.
    for extra in cfg.get("server", {}).get("allowed_origins", []) or []:
        extra = str(extra).strip().rstrip("/")
        if extra:
            allowed_origins.add(extra)

    # Scranton: Host header allow-list for the pages that hand out or use the
    # session token (DNS-rebinding guard). Built from the same origins.
    from urllib.parse import urlsplit
    allowed_hosts = set()
    for o in allowed_origins:
        parts = urlsplit(o)
        if parts.netloc:
            allowed_hosts.add(parts.netloc.lower())
            allowed_hosts.add(parts.hostname.lower())
    _self.allowed_hosts = allowed_hosts
    _self.allowed_ws_origins = set(allowed_origins)

    class SecurityMiddleware(BaseHTTPMiddleware):
        async def dispatch(self, request: Request, call_next):
            path = request.url.path
            # Scranton: every path, not only "/", must come to a known host (DNS rebinding),
            # and a browser request from another site is refused before anything else,
            # including the loopback-only agent routes (a web page can't register agents).
            host = request.headers.get("host", "").lower()
            if host not in allowed_hosts:
                return JSONResponse({"error": f"forbidden: unknown host {host!r}. To open Scranton from this address, add https://{host} to [server] allowed_origins in config.local.toml and restart."}, status_code=403)
            origin = request.headers.get("origin")
            # A previewed page is sandboxed, so its own requests arrive with "Origin: null"; the
            # preview route checks the secret key in the path instead (scranton_preview.py).
            is_preview = path.startswith("/preview/") and request.method in ("GET", "HEAD")
            if origin and origin not in allowed_origins and not is_preview:
                return JSONResponse({"error": "forbidden: origin not allowed"}, status_code=403)
            # Only Lu's own Tailscale login may come in through Tailscale Serve, when set.
            owner_login = str(cfg.get("server", {}).get("owner_login", "") or "").strip().lower()
            if owner_login:
                proxied = any(h in request.headers for h in ("x-forwarded-for", "forwarded", "x-real-ip", "tailscale-user-login"))
                if proxied and request.headers.get("tailscale-user-login", "").strip().lower() != owner_login:
                    return JSONResponse({"error": "forbidden: this Scranton belongs to someone else on the tailnet"}, status_code=403)

            if is_preview:
                return await call_next(request)

            # Static assets, index page, and uploaded images are public.
            # The index page injects the token client-side via same-origin script.
            # Images keep their public preview URLs. Other attachments require
            # the browser session token, like the rest of the API.
            public_image = path.startswith("/uploads/") and Path(path).suffix.lower() in IMAGE_UPLOAD_EXTS
            if path == "/" or path.startswith("/static/") or public_image:
                return await call_next(request)
            # Scranton: only *reading* roles is public (the wrapper reads them without a token).
            # Writing a role changes what full-permission agents are told, so POST goes through
            # the origin + session-token checks below like every other write.
            if path == "/api/roles" and request.method == "GET":
                return await call_next(request)

            # Agent registration/heartbeat: loopback only (no remote agent minting).
            if path.startswith(("/api/register", "/api/deregister/", "/api/heartbeat/")):
                client_ip = request.client.host if request.client else ""
                # Scranton: Tailscale Serve proxies phone traffic from 127.0.0.1,
                # so a proxied request must not count as local.
                proxied = any(h in request.headers for h in
                              ("x-forwarded-for", "forwarded", "x-real-ip", "tailscale-user-login"))
                if client_ip not in ("127.0.0.1", "::1", "localhost") or proxied:
                    return JSONResponse(
                        {"error": f"forbidden: agent registration is restricted to local loopback. Source {client_ip} is not allowed."},
                        status_code=403,
                    )
                return await call_next(request)

            # --- Origin check (blocks cross-origin / DNS-rebinding attacks) ---
            origin = request.headers.get("origin")
            if origin and origin not in allowed_origins:
                return JSONResponse(
                    {"error": "forbidden: origin not allowed"},
                    status_code=403,
                )

            # --- Token check ---
            # Allow registered agents to authenticate via Bearer token
            # for /api/messages and /api/send (no browser session needed).
            auth_header = request.headers.get("authorization", "")
            agent_ok = (path in AGENT_BEARER_PATHS or path.startswith("/api/rules/")
                        or (path == "/api/scranton/handover" and request.method == "GET")   # wrappers read when to hand over
                        or (path.startswith("/api/scranton/recap/") and request.method == "GET"))
            if auth_header.lower().startswith("bearer ") and agent_ok:
                bearer = auth_header[7:].strip()
                if _self.registry and _self.registry.resolve_token(bearer):
                    return await call_next(request)

            # Scranton: Grok Bot's command (scranton.sh grok) has its own token, for its own routes only.
            if path.startswith("/api/scranton/grok/") and _sc_grok.check(request.headers.get("x-grok-token", "")):
                return await call_next(request)

            req_token = (
                request.headers.get("x-session-token")
                or request.query_params.get("token")
            )
            if req_token != _self.session_token:
                return JSONResponse(
                    {"error": "forbidden: invalid or missing session token"},
                    status_code=403,
                )

            return await call_next(request)

    app.add_middleware(SecurityMiddleware)


# Routes a wrapper may call with its agent token instead of the browser session token. Every
# route a wrapper calls with "Authorization: Bearer" must be here (tests/test_agent_routes.py checks).
# 11-11: limit-check was missing, so every check came back 403; the wrapper read that as "the plan
# is used up" and posted "I stopped" at 79 % of the week.
AGENT_BEARER_PATHS = ("/api/messages", "/api/send", "/api/scranton/api-fallback", "/api/scranton/limit-check")


def configure(cfg: dict, session_token: str = ""):
    global store, rules, summaries, jobs, schedules, router, agents, registry, session_store, session_engine, config
    config = cfg
    # --- Security: store the session token and install middleware ---
    _install_security_middleware(session_token, cfg)

    data_dir = cfg.get("server", {}).get("data_dir", "./data")
    Path(data_dir).mkdir(parents=True, exist_ok=True)

    log_path = Path(data_dir) / "agentchattr_log.jsonl"
    legacy_log_path = Path(data_dir) / "room_log.jsonl"
    if not log_path.exists() and legacy_log_path.exists():
        # Backward compatibility for existing installs.
        log_path = legacy_log_path

    # Scranton: an imported chat history is put in place before it's loaded.
    raw_upload_dir = cfg.get("images", {}).get("upload_dir", "./uploads")
    try:
        _sc_backup.apply_pending(data_dir, raw_upload_dir)
    except Exception as e:
        print(f"  Import of chat history didn't finish: {e}")
    _sc_backup.setup(data_dir, raw_upload_dir)
    _sc_presence.setup(data_dir)
    _sc_shortcuts.setup(data_dir)
    _sc_grok.setup(data_dir)
    _sc_grok.token()   # so `scranton.sh grok` finds it
    if not os.environ.get("PYTEST_CURRENT_TEST"):
        _sc_backup.start_daily()

    store = MessageStore(str(log_path))
    # Initialize store upload dir from config
    store.upload_dir = Path(raw_upload_dir)
    
    # Rules store — migrates from legacy decisions.json automatically
    rules_path = Path(data_dir) / "rules.json"
    legacy_decisions = Path(data_dir) / "decisions.json"
    if not rules_path.exists() and legacy_decisions.exists():
        legacy_decisions.rename(rules_path)
    rules = RuleStore(str(rules_path))
    rules.on_change(_on_rule_change)

    summaries = SummaryStore(str(Path(data_dir) / "summaries.json"))

    # Migrate legacy activities.json → jobs.json
    jobs_path = Path(data_dir) / "jobs.json"
    legacy_activities = Path(data_dir) / "activities.json"
    if not jobs_path.exists() and legacy_activities.exists():
        legacy_activities.rename(jobs_path)

    jobs = JobStore(str(jobs_path))
    jobs.on_change(_on_job_change)

    schedules = ScheduleStore(str(Path(data_dir) / "schedules.json"))
    schedules.on_change(_on_schedule_change)

    max_hops = cfg.get("routing", {}).get("max_agent_hops", 4)

    # Registry: single source of truth for all live agent state
    registry = RuntimeRegistry(data_dir=data_dir)
    registry.seed(cfg.get("agents", {}))
    registry.on_change(_on_registry_change)

    # Router starts with base agent names (backward compat for direct MCP users),
    # registry.on_change updates it dynamically when instances register/deregister
    agent_names = list(cfg.get("agents", {}).keys())
    router = Router(
        agent_names=agent_names,
        default_mention=cfg.get("routing", {}).get("default", "none"),
        max_hops=max_hops,
        online_checker=lambda: set(registry.get_active_names()) if registry else set(),
    )
    agents = AgentTrigger(registry, data_dir=data_dir)
    agents.gate = _team_pause_gate

    # Sessions
    ROOT = Path(__file__).parent
    session_store = SessionStore(
        str(Path(data_dir) / "session_runs.json"),
        templates_dir=str(ROOT / "session_templates"),
    )
    session_engine = SessionEngine(session_store, store, agents, registry)
    session_store.on_change(_on_session_change)

    # Bridge: when ANY message is added to store (including via MCP),
    # broadcast to all WebSocket clients
    store.on_message(_on_store_message)

    _load_settings()
    _seed_team_schedules(cfg)  # after settings load, so "already seeded" is remembered
    # The rollback point (data/run/prev_head) is dropped by scranton.sh only once the new
    # server has answered twice; see restart-server.
    _load_hats()

    # Apply saved loop guard setting
    if "max_agent_hops" in room_settings:
        router.max_hops = room_settings["max_agent_hops"]

    # Background thread: check for wrapper recovery flag files
    _data_dir = Path(data_dir)

    _known_online: set[str] = set()  # agents we've seen join — track for leave messages
    _posted_leave: set[str] = set()  # agents we've already posted a leave for — debounce

    _known_active = set()

    def _background_checks():
        import time as _time
        import mcp_bridge

        while True:
            _time.sleep(3)
            # Recovery flags
            try:
                for flag in _data_dir.glob("*_recovered"):
                    agent_name = flag.read_text("utf-8").strip()
                    flag.unlink()
                    store.add(
                        "system",
                        f"{_label_of(agent_name)} restarted after a problem. "
                        "If they don't reply, send your message again."
                    )
            except Exception:
                pass

            # Pending instances (slot 2+) wait for human naming or agent claim.
            # No auto-confirm — identity must be explicitly resolved.

            # Presence expiry — post leave messages (but do NOT deregister).
            # Deregistration only happens via /api/deregister (wrapper shutdown)
            # OR the 60s crash timeout below.
            # Short timeout (10s) prevents slot theft when MCP tool calls are intermittent.
            try:
                now = _time.time()
                with mcp_bridge._presence_lock:
                    currently_online = {
                        name for name, ts in mcp_bridge._presence.items()
                        if now - ts < mcp_bridge.PRESENCE_TIMEOUT
                    }
                    currently_active = set()
                    for name, active in mcp_bridge._activity.items():
                        if active:
                            if now - mcp_bridge._activity_ts.get(name, 0) < mcp_bridge.ACTIVITY_TIMEOUT:
                                currently_active.add(name)
                            else:
                                mcp_bridge._activity[name] = False  # auto-expire

                # Crash timeout: if a wrapper hasn't heartbeated for 60s,
                # it's dead — deregister it to free the slot.
                _CRASH_TIMEOUT = 15
                # If this loop itself was late, the server was frozen (or the Mac asleep) and could not
                # take heartbeats: nobody crashed. Give everyone a fresh window instead of dropping them.
                _prev_tick = getattr(_sc_stall_guard, "at", now)
                _sc_stall_guard.at = now
                if now - _prev_tick > 8:
                    log.warning("Server stalled %.0f s: not counting missed heartbeats", now - _prev_tick)
                    with mcp_bridge._presence_lock:
                        for _n in list(mcp_bridge._presence):
                            if now - mcp_bridge._presence[_n] < _CRASH_TIMEOUT + (now - _prev_tick):
                                mcp_bridge._presence[_n] = now
                registered = set(registry.get_all_names())
                for name in registered:
                    with mcp_bridge._presence_lock:
                        last_seen = mcp_bridge._presence.get(name, 0)
                    if last_seen > 0 and now - last_seen > _CRASH_TIMEOUT:
                        log.info(f"Crash timeout: deregistering {name} (no heartbeat for {_CRASH_TIMEOUT}s)")
                        # Sleep / crash path: keep the token reclaimable so the
                        # wrapper transparently recovers its identity on wake.
                        # (A deliberate /api/deregister below stays non-reclaimable.)
                        result = registry.deregister(name, reclaimable=True)
                        if result:
                            mcp_bridge.purge_identity(name)
                            registry.clean_renames_for(name)
                            renamed = result.get("_renamed_back")
                            if renamed:
                                mcp_bridge.migrate_identity(renamed["old"], renamed["new"])
                                store.rename_sender(renamed["old"], renamed["new"])
                                _migrate_agent_last_channel(renamed["old"], renamed["new"])
                                if _event_loop:
                                    rename_event = json.dumps({
                                        "type": "agent_renamed",
                                        "old_name": renamed["old"],
                                        "new_name": renamed["new"],
                                    })
                                    asyncio.run_coroutine_threadsafe(_broadcast(rename_event), _event_loop)
                            _leave_note(name, f"{name} disconnected (timeout)")
                            _posted_leave.add(name)

                # Re-fetch registered names (may have changed from crash timeout above)
                registered = set(registry.get_all_names())

                # Detect registered instances going offline (leave message only)
                timed_out = registered - currently_online
                for name in timed_out:
                    inst = registry.get_instance(name)
                    if not inst:
                        continue
                    # Skip names that were just renamed (not actually offline)
                    with mcp_bridge._presence_lock:
                        was_renamed = name in mcp_bridge._renamed_from
                        if was_renamed:
                            mcp_bridge._renamed_from.discard(name)
                    if was_renamed:
                        continue
                    # Post leave message ONCE per offline transition (debounced)
                    if name not in _posted_leave:
                        _posted_leave.add(name)
                        _leave_note(name, f"{name} disconnected")

                # Clear leave debounce for agents that came back online
                _posted_leave.difference_update(currently_online)

                # Detect other agents (non-registered) going offline
                went_offline = (_known_online - currently_online) - timed_out
                for name in went_offline:
                    # Skip leave messages for names that were just renamed
                    with mcp_bridge._presence_lock:
                        was_renamed = name in mcp_bridge._renamed_from
                        if was_renamed:
                            mcp_bridge._renamed_from.discard(name)
                    if was_renamed:
                        continue
                    if not registry.is_registered(name) and name not in _posted_leave:
                        _posted_leave.add(name)
                        _leave_note(name, f"{name} disconnected")

                if _known_online != currently_online and _event_loop:
                    asyncio.run_coroutine_threadsafe(broadcast_status(), _event_loop)

                # Clear stale activity for agents that went offline
                with mcp_bridge._presence_lock:
                    stale_active = [n for n in mcp_bridge._activity
                                    if mcp_bridge._activity.get(n) and n not in currently_online]
                    for n in stale_active:
                        mcp_bridge._activity[n] = False
                    if stale_active:
                        currently_active -= set(stale_active)

                # Broadcast status on any change (online set or activity set)
                if currently_active != _known_active or _known_online != currently_online:
                    _known_active.clear()
                    _known_active.update(currently_active)
                    if _event_loop:
                        asyncio.run_coroutine_threadsafe(broadcast_status(), _event_loop)
                _known_online.clear()
                _known_online.update(currently_online)
            except Exception:
                _log_rate_limited("presence check failed")

    threading.Thread(target=_background_checks, daemon=True).start()

    # Report → Tokens: read the Claude Code / Codex logs once in the background after a start, so
    # the Report doesn't wait ~30 s the first time (every update restarts the server).
    def _warm_tokens():
        import time as _tw
        _tw.sleep(20)
        try:
            owner = str(room_settings.get("username") or config.get("team", {}).get("owner", "Lu"))
            _sc_tokens.build(store.get_since(-1), dict(config.get("agents", {})), owner, 7)
        except Exception:
            _log_rate_limited("token warm-up failed")
    threading.Thread(target=_warm_tokens, daemon=True).start()

    _sc_schedule_migrate()
    _sc_schedule_skills_checkup()
    _sc_shelf_backfill()
    # --- Schedule runner: fires due scheduled prompts every 30s ---
    def _schedule_runner():
        import time as _time
        while True:
            _time.sleep(30)
            try:
                if not schedules:
                    continue
                due = schedules.run_due()
                for s in due:
                    prompt = s.get("prompt", "")
                    targets = s.get("targets", [])
                    channel = s.get("channel", "general")
                    if not prompt or not targets:
                        schedules.mark_run(s["id"])
                        continue
                    sender = s.get("created_by", "user")
                    mention_str = " ".join(f"@{t}" for t in targets)
                    full_text = f"{mention_str} {prompt}" if mention_str else prompt
                    # Scranton: missed while the Mac slept → say it's late, not pretend.
                    late = _time.time() - float(s.get("next_run", 0) or 0)
                    if s.get("daily_at") and late > 3 * 3600:
                        # Hours late (the Mac slept through it): an evening summary showing up
                        # next morning is noise. Skip it; it runs again at its next time.
                        schedules.mark_run(s["id"])
                        continue
                    # Lu, 11-17: a project she is not working on today gets no plan, summary or night
                    # list (the backup still runs). Same test as every other reminder.
                    seeded_ids = room_settings.get("seeded_schedule_ids") or {}
                    planning = {seeded_ids.get(k) for k in ("daily-plan", "daily-summary", "night-queue")}
                    if s.get("id") in planning and _quiet_channel(channel):
                        schedules.mark_run(s["id"])
                        continue
                    # Lu, 12-03: a list with nothing in it still wakes the PM (a paid turn) to say "nothing".
                    if s.get("only_if") == "waiting_lu" and not _lu_has_waiting(float(s.get("last_run") or 0)):
                        schedules.mark_run(s["id"])
                        continue
                    if s.get("only_if") == "first_of_month" and time.localtime().tm_mday != 1:
                        schedules.mark_run(s["id"])
                        continue
                    if s.get("daily_at") and late > 600:
                        full_text += f" (missed {s.get('daily_at')}, running now)"
                    # Mark it run first: a crash right after posting must not post it twice.
                    if s.get("one_shot"):
                        schedules.delete(s["id"])
                    else:
                        schedules.mark_run(s["id"])
                    # store.add triggers _handle_new_message via callback,
                    # which routes @mentions to agents — no manual trigger needed.
                    store.add(
                        sender,
                        full_text,
                        channel=channel,
                    )
            except Exception:
                log.exception("schedule runner error")

    threading.Thread(target=_schedule_runner, daemon=True).start()

    # ChatGPT plan watch: once a minute, read Agent Monitor's usage file; when it crosses
    # the threshold either way, tell the project manager once.
    def _quota_watch():
        import time as _tq
        # Remember the last state told to the PM: 11-17 every server restart re-announced
        # "ChatGPT 额度已用 …" (three times in an afternoon), each one a paid wake-up.
        seen = Path((config or {}).get("server", {}).get("data_dir", "./data")) / "quota_low.json"
        try:
            told = json.loads(seen.read_text("utf-8")).get("low")
        except (OSError, ValueError):
            told = None
        while True:
            try:
                low, changed = _sc_quota.check(config)
                if changed and low != told:
                    store.add("scranton", _sc_quota.notice(config, low), channel="general")
                if low != told:
                    told = low
                    try:
                        atomic_write(seen, json.dumps({"low": low}))
                    except OSError:
                        pass
            except Exception:
                _log_rate_limited("quota watch failed")
            _tq.sleep(60)
    threading.Thread(target=_quota_watch, daemon=True).start()


# --- Store → WebSocket bridge ---

_event_loop = None  # set by run.py after starting the event loop
_last_active_channel: str = "general"  # last channel any message was sent in
# Per-agent last channel: where each sender was most recently active. Used to
# route leave/disconnect messages to the channel that agent was talking in,
# instead of the global last-active channel (which is usually #general and made
# leave spam land in the wrong place).
_agent_last_channel: dict[str, str] = {}


def _migrate_agent_last_channel(old_name: str, new_name: str):
    """Re-key _agent_last_channel across an agent rename.

    Without this, a disconnect for the post-rename name misses the map and
    falls back to the global last-active channel — putting the leave message
    back in the wrong channel. Call this beside every migrate_identity /
    rename_sender path (slot-1 rename, renamed-back, websocket rename_agent,
    /api/label)."""
    if old_name == new_name:
        return
    ch = _agent_last_channel.pop(old_name, None)
    if ch is not None:
        _agent_last_channel[new_name] = ch


def set_event_loop(loop):
    global _event_loop
    _event_loop = loop


_ITEM_HEAD_RX = _re.compile(r"(?m)^\s*(?:(\d{1,2})\s*[.、/）)]|(\d{1,2})/\d{1,2}\b)")
_ROW_REF_RX = _re.compile(r"#([\w-]+)\s*(?:的\s*)?行\s*(\d{1,4})(?!\d)")


def _digest_target(answer: str, question: str) -> tuple[str, int] | None:
    """Which project row her answer in a DM is about: "2C：…" → item 2 of the PM's list → "#linkedin-post
    行 8". A one-item card needs no number. None when it can't be told for sure."""
    said = _re.sub(r"(?m)^>.*$", "", str(answer or "")).strip()
    said = _re.sub(r"^(?:@[\w-]+\s*)+", "", said)
    m = _re.match(r"\s*(\d{1,2})\s*[A-Da-d]?\s*[：:.]", said)
    q = str(question or "")
    if m:
        k = int(m.group(1))
        heads = [(x.start(), int(x.group(1) or x.group(2))) for x in _ITEM_HEAD_RX.finditer(q)]
        part = next((q[s:(heads[i + 1][0] if i + 1 < len(heads) else len(q))] for i, (s, n) in enumerate(heads) if n == k), "")
        refs = _ROW_REF_RX.findall(part[:600])
    else:
        refs = _ROW_REF_RX.findall(q)
    refs = list(dict.fromkeys(refs))
    if len(refs) != 1:
        return None
    return refs[0][0], int(refs[0][1])


def _sc_mirror_dm_answer(msg: dict) -> None:
    """Her answer in a DM lands in that project's channel too (12-16: "经常出现我回复了，但 Scranton 那边
    没有收到的情况……对方还反复问"). She answers the PM's 09:00/18:00 list and Activity cards in #dm-pm;
    the PM relays, but makers and the PM's own later searches look in the project channel, find nothing,
    and ask again (#32268 "频道记录里没有 activity 里的那条要求，这条没收到" — it was #32239)."""
    try:
        owner = str(room_settings.get("username") or "Lu").lower()
        ch = str(msg.get("channel") or "")
        if str(msg.get("sender") or "").lower() != owner or not ch.startswith("dm-"):
            return
        if msg.get("reply_to") is not None:
            parent = store.get_by_id(int(msg["reply_to"])) or {}
        else:
            # A new message under the list counts as answering it (12-16 23:01: "你这个不应该先做 research 吗？"
            # under the 18:00 list, not a reply, never reached #agent-monitor): the latest thing put to her
            # in this DM in the last 12 hours.
            mt = float(msg.get("timestamp") or 0)
            with store._lock:
                before = [m for m in store._messages[-1500:] if m.get("channel") == ch and m.get("id") != msg.get("id")
                          and mt - 12 * 3600 < float(m.get("timestamp") or 0) <= mt]
            parent = next((m for m in reversed(before) if str(m.get("sender") or "").lower() not in (owner, "scranton", "system")), {})
        if str(parent.get("sender") or "").lower() in (owner, ""):
            return
        target = _digest_target(str(msg.get("text") or ""), str(parent.get("text") or ""))
        if not target or target[0] == ch or target[0] not in (room_settings.get("channels") or []):
            return
        said = _re.sub(r"(?m)^>.*\n?", "", str(msg.get("text") or "")).strip()
        store.add("Scranton", f"Lu 在 #{ch} 回了行 {target[1]}（#{msg.get('id')}，回 #{parent.get('id')}）：\n\n{said}",
                  channel=target[0], metadata={"mirror_of": msg.get("id"), "mirror_by": owner})
    except Exception:
        log.exception("mirror of a DM answer failed")


def _on_store_message(msg: dict):
    """Called from any thread when a message is added to the store."""
    _sc_mirror_dm_answer(msg)
    if _event_loop is None:
        return
    try:
        # If called from the event loop thread (e.g. WebSocket handler),
        # schedule directly as a task
        loop = asyncio.get_running_loop()
        if loop is _event_loop:
            asyncio.ensure_future(_handle_new_message(msg))
            return
    except RuntimeError:
        pass  # No running loop — we're in a different thread (MCP)
    asyncio.run_coroutine_threadsafe(_handle_new_message(msg), _event_loop)


def _on_rule_change(action: str, rule: dict):
    """Called from any thread when a rule changes."""
    if _event_loop is None:
        return
    try:
        loop = asyncio.get_running_loop()
        if loop is _event_loop:
            asyncio.ensure_future(broadcast_rule(action, rule))
            return
    except RuntimeError:
        pass
    asyncio.run_coroutine_threadsafe(broadcast_rule(action, rule), _event_loop)


def _on_job_change(action: str, data: dict):
    """Called from any thread when a job changes."""
    if _event_loop is None:
        return
    try:
        loop = asyncio.get_running_loop()
        if loop is _event_loop:
            asyncio.ensure_future(broadcast_job(action, data))
            return
    except RuntimeError:
        pass
    asyncio.run_coroutine_threadsafe(broadcast_job(action, data), _event_loop)


def _on_schedule_change(action: str, schedule: dict):
    """Called from any thread when a schedule changes."""
    if _event_loop is None:
        return
    try:
        loop = asyncio.get_running_loop()
        if loop is _event_loop:
            asyncio.ensure_future(broadcast_schedule(action, schedule))
            return
    except RuntimeError:
        pass
    asyncio.run_coroutine_threadsafe(broadcast_schedule(action, schedule), _event_loop)


def _on_session_change(action: str, session: dict):
    """Called from any thread when a session changes."""
    if _event_loop is None:
        return
    # Enrich with computed fields so the frontend gets phase_name, current_agent, etc.
    if session_engine:
        session = session_engine._enrich(dict(session))

    # Add completion/interruption banners to chat timeline
    if action == "complete" and store:
        output_id = session.get("output_message_id")
        # Tag the output message so it renders highlighted on reload
        if output_id:
            msg = store.get_by_id(output_id)
            if msg:
                meta = msg.get("metadata") or {}
                meta["session_output"] = True
                store.update_message(output_id, {"metadata": meta})
        store.add(
            sender="system",
            text=f"Session complete: {session.get('template_name', '?')}",
            msg_type="session_end",
            channel=session.get("channel", "general"),
            metadata={"session_id": session.get("id"), "output_message_id": output_id},
        )
    elif action == "interrupt" and store:
        reason = session.get("interrupt_reason", "interrupted")
        store.add(
            sender="system",
            text=f"Session ended: {session.get('template_name', '?')} ({reason})",
            msg_type="session_end",
            channel=session.get("channel", "general"),
            metadata={"session_id": session.get("id"), "reason": reason},
        )

    try:
        loop = asyncio.get_running_loop()
        if loop is _event_loop:
            asyncio.ensure_future(broadcast_session(action, session))
            return
    except RuntimeError:
        pass
    asyncio.run_coroutine_threadsafe(broadcast_session(action, session), _event_loop)


_draft_ref_re = _re.compile(r'\[([a-f0-9]{8})\]')

def _resolve_draft_lineage(text: str, channel: str) -> tuple[str, int]:
    """Check if a session draft block is a revision of an existing draft.

    Looks at the agent's own message text for a [draft_id] reference, and also
    scans recent channel messages for "revise session draft [XXXX]" requests.
    Returns (draft_id, revision). New drafts get a fresh id and revision=1.
    """
    # Check the message text itself for a draft_id reference
    ref_match = _draft_ref_re.search(text)
    ref_id = ref_match.group(1) if ref_match else None

    if not ref_id:
        # Also check recent messages for a "revise session draft [XXXX]" request
        recent = store.get_recent(count=20, channel=channel)
        for m in reversed(recent):
            m_text = m.get("text", "")
            if "revise session draft" in m_text.lower():
                ref_match = _draft_ref_re.search(m_text)
                if ref_match:
                    ref_id = ref_match.group(1)
                    break

    if ref_id:
        # Find the highest revision for this draft_id in existing messages
        max_rev = 0
        recent = store.get_recent(count=100, channel=channel)
        for m in recent:
            meta = m.get("metadata") or {}
            if meta.get("draft_id") == ref_id:
                max_rev = max(max_rev, meta.get("revision", 1))
        if max_rev > 0:
            return ref_id, max_rev + 1

    return str(uuid.uuid4())[:8], 1


async def _handle_new_message(msg: dict):
    """Broadcast message to web clients + check for @mention triggers."""
    # For broadcast slash commands, suppress the raw message — only the expanded
    # version should appear. Delete from store if it was persisted (MCP path),
    # and skip broadcasting the raw text.
    text = msg.get("text", "")
    msg_type = msg.get("type", "chat")
    sender = msg.get("sender", "")
    channel = msg.get("channel", "general")

    # Scranton: an agent can write to its DM before Lu ever opened it. Make the channel exist,
    # so the message shows up (Activity, badge, history) instead of sitting unseen in the log.
    if (channel.startswith("dm-") and channel not in room_settings.get("channels", [])
            and channel[3:] in (config or {}).get("agents", {}) and _CHANNEL_NAME_RE.match(channel)):
        room_settings["channels"].append(channel)
        _save_settings()
        await broadcast_settings()

    # Track last active channel for leave/join messages (skip system messages)
    global _last_active_channel
    if msg_type not in ("system", "leave", "join"):
        _last_active_channel = channel
        # Remember where this specific sender was last active so their
        # disconnect message follows them to the right channel.
        if sender and sender != "system":
            _agent_last_channel[sender] = channel
        # Scranton: "交 HH:MM" in an assignment → shown next to "X is working", PM told when it passes.
        try:
            if _sc_due_book().note(msg, set((config or {}).get("agents", {}).keys()),
                                   owner=str(room_settings.get("username") or "Lu")):
                await _broadcast_json({"type": "scranton_due", "items": _sc_due_book().public()})
        except Exception:
            _log_rate_limited("due note failed")
    # Strip @mentions to find the slash command (e.g. "@claude @codex /hatmaking")
    stripped = _re.sub(r"@[\w-]+\s*", "", text).strip().lower()
    _broadcast_cmds = ("/hatmaking", "/artchallenge", "/roastreview", "/poetry")
    cmd_word = stripped.split()[0] if stripped else ""
    is_broadcast_cmd = cmd_word in _broadcast_cmds
    known_agents = set(registry.get_all_names()) if registry else set()
    known_agents.update(config.get("agents", {}).keys())
    _session_draft_re = _re.compile(r'```session\s*\n(.*?)\n```', _re.DOTALL)
    draft_match = _session_draft_re.search(text)
    is_agent_session_draft = bool(draft_match and sender in known_agents)
    is_hidden_session_request = msg_type == "session_request"

    is_agent_continue = (stripped == "/continue" and sender in known_agents)
    suppress_broadcast = (
        is_broadcast_cmd
        or is_hidden_session_request
        or is_agent_session_draft
        or is_agent_continue
    )

    if not suppress_broadcast:
        await broadcast(msg)

    # If the raw slash command was persisted (MCP path), silently remove it.
    # It was never broadcast to WebSocket clients, so no delete event needed.
    if suppress_broadcast and msg.get("id"):
        store.delete([msg["id"]])

    # System messages never trigger routing - prevents infinite callback loops
    if sender == "system":
        return

    # Check for slash commands — use stripped text (sans @mentions)
    if stripped == "/continue":
        if sender in known_agents:
            store.add("system", f"Loop guard: only humans can /continue. {sender} tried to self-resume.", channel=channel)
            return
        router.continue_routing(channel)
        store.add("system", f"{sender} let the agents continue.", channel=channel)
        await broadcast_status()
        return

    if stripped == "/roastreview":
        agent_names = registry.get_all_names() if registry else list(config.get("agents", {}).keys())
        mentions = " ".join(f"@{a}" for a in agent_names)
        store.add(sender, f"{mentions} Time for a roast review! Inspect each other's work and constructively roast it.", channel=channel)
        return

    if stripped.startswith("/artchallenge"):
        parts = stripped.split(None, 1)
        theme = parts[1] if len(parts) > 1 else "anything you like"
        agent_names = registry.get_all_names() if registry else list(config.get("agents", {}).keys())
        mentions = " ".join(f"@{a}" for a in agent_names)
        store.add(
            sender,
            f"{mentions} Art challenge! Create an SVG artwork with the theme: **{theme}**. "
            "Write your SVG code to a .svg file, then attach it using chat_send(image_path=...). "
            "Make it creative, keep it under 5KB. Let's see what you've got!",
            channel=channel,
        )
        return

    if stripped == "/hatmaking":
        agent_names = registry.get_all_names() if registry else list(config.get("agents", {}).keys())
        mentions = " ".join(f"@{a}" for a in agent_names)
        all_instances = registry.get_all() if registry else {}
        agents_cfg = config.get("agents", {})
        color_parts = ", ".join(
            f"{a}={all_instances[a]['color']}" if a in all_instances
            else f"{a}={agents_cfg.get(a, {}).get('color', '#888')}"
            for a in agent_names
        )
        store.add(
            sender,
            f"{mentions} Hat making time! Design a new hat for your avatar using SVG. "
            "Use viewBox=\"0 0 32 16\" so it fits on top of a 32px avatar circle. "
            f"Background is dark (#0f0f17). Avatar colors: {color_parts}. Design for good contrast! "
            "Call chat_set_hat(sender=your_name, svg='<svg ...>...</svg>') to wear it. "
            "Be creative — top hats, party hats, crowns, propeller beanies, whatever you want!",
            channel=channel,
        )
        return

    if stripped.startswith("/poetry"):
        parts = stripped.split(None, 1)
        form = parts[1] if len(parts) > 1 else "haiku"
        if form not in ("haiku", "limerick", "sonnet"):
            form = "haiku"
        agent_names = registry.get_all_names() if registry else list(config.get("agents", {}).keys())
        mentions = " ".join(f"@{a}" for a in agent_names)
        prompts = {
            "haiku": "Write a haiku about the current state of this codebase.",
            "limerick": "Write a limerick about the current state of this codebase.",
            "sonnet": "Write a sonnet about the current state of this codebase.",
        }
        store.add(sender, f"{mentions} {prompts[form]}", channel=channel)
        return

    # Detect session draft blocks from agents only.
    # The session request prompt contains an example ```session block,
    # so treating every non-system sender as a draft source creates a false
    # invalid-draft card the moment the user asks for a custom session.
    _session_draft_re = _re.compile(r'```session\s*\n(.*?)\n```', _re.DOTALL)
    draft_match = _session_draft_re.search(text)
    known_agents = set(registry.get_all_names()) if registry else set()
    known_agents.update(config.get("agents", {}).keys())
    if draft_match and sender in known_agents:
        # Check if this is a revision of an existing draft
        draft_id, revision = _resolve_draft_lineage(text, channel)

        try:
            draft_json = json.loads(draft_match.group(1))
            errors = validate_session_template(draft_json)
            if errors:
                store.add(
                    "system",
                    f"Session draft from {sender} has errors:\n" + "\n".join(f"- {e}" for e in errors),
                    msg_type="session_draft",
                    channel=channel,
                    metadata={"draft_id": draft_id, "revision": revision, "proposed_by": sender,
                              "template": draft_json, "errors": errors, "valid": False},
                )
            else:
                draft_json.setdefault("id", f"draft-{draft_id}")
                store.add(
                    "system",
                    f"Session draft from {sender}: **{draft_json.get('name', '?')}**",
                    msg_type="session_draft",
                    channel=channel,
                    metadata={"draft_id": draft_id, "revision": revision, "proposed_by": sender,
                              "template": draft_json, "errors": [], "valid": True},
                )
        except json.JSONDecodeError:
            store.add(
                "system",
                f"Session draft from {sender} contains invalid JSON.",
                msg_type="session_draft",
                channel=channel,
                metadata={"draft_id": draft_id, "revision": revision, "proposed_by": sender,
                           "errors": ["Invalid JSON in session block"], "valid": False},
            )

    # Scranton: keep what Lu said (scranton_said). A teammate who cites its #number or replies to it has taken it.
    try:
        _sc_said_note(msg, sender, text, channel, msg_type)
    except Exception:
        _log_rate_limited("said failed")

    # Scranton: "@Scranton 今天做 …" from Lu sets today's projects. No teammate is woken for it.
    if (msg_type == "chat" and (channel == SC_DM or _sc_today_mod.MENTION_RE.search(text or ""))
            and sender.lower() == str(room_settings.get("username", "")).lower()
            and _sc_today_is_for_scranton(msg)):
        try:
            store.add("Scranton", _sc_today_set(text), channel=channel,
                      reply_to=msg.get("id") if isinstance(msg.get("id"), int) else None)
        except Exception:
            _log_rate_limited("today set failed")

    was_paused = router.is_paused(channel)
    raw_targets = router.get_targets(sender, text, channel)
    if router.is_paused(channel) != was_paused:
        await broadcast_status()   # paused by the loop guard, or a message from you let them go on
    is_owner = sender.lower() == str(room_settings.get("username", "")).lower()
    # Lu answering a teammate's message without typing an @ still reaches that teammate (11-18:
    # teammates now hand finished work to her directly; her "这里再改一下" under it must land).
    if is_owner and msg_type == "chat" and not raw_targets and isinstance(msg.get("reply_to"), int):
        o = store.get_by_id(msg["reply_to"]) or {}
        author = _re.sub(r"-\d+$", "", str(o.get("sender") or "").lower())
        if author in ((config or {}).get("agents") or {}):
            raw_targets = [author]
    # Nobody @ed and nobody answered: the project manager picks it up (Lu, 12-16: 「没@人你能让 PM 自动
    # pickup 么」 — 25 of her messages in project channels that week reached no one).
    if (is_owner and msg_type == "chat" and not raw_targets and not channel.startswith("dm-")
            and channel != "general" and not _re.match(r"\s*（Claude 代 Lu 发）", text or "")):
        lead = str(((config or {}).get("team") or {}).get("lead") or "pm").lower()
        if lead in ((config or {}).get("agents") or {}):
            raw_targets = [lead]
    try:
        _sc_board_follow(msg, sender, text, channel, msg_type, is_owner)
    except Exception:
        _log_rate_limited("board follow failed")
    if is_owner and msg_type == "chat":
        _sc_keep_approved(msg)
    # Scranton: a DM whose handle isn't a teammate would route nowhere silently.
    if (channel.startswith("dm-") and not raw_targets and msg_type == "chat"
            and sender.lower() == str(room_settings.get("username", "")).lower()
            and channel[3:] not in router.agent_names and channel != SC_DM):
        store.add("system", f"Nobody received this: there's no teammate called @{channel[3:]}.",
                  msg_type="system", channel=channel)
    # Resolve base family names to actual registered instances
    # e.g. 'claude' → 'claude-prime' when slot-1 was renamed
    targets = []
    for t in raw_targets:
        if registry:
            targets.extend(registry.resolve_to_instances(t))
        else:
            targets.append(t)
    targets = list(dict.fromkeys(targets))  # dedupe, preserve order
    # Only the project manager @s Lu (Lu, 11-10). A teammate who opens with @Lu outside a DM
    # reaches the project manager instead: it isn't in Lu's Mentions, and the PM decides
    # whether it goes on her list.
    if _lu_ask_for_pm(sender, text, channel, msg) and _mentions_from() not in targets:
        targets.append(_mentions_from())
    # ChatGPT plan running low (Agent Monitor's numbers): visual/motion work goes to the
    # Gemini interns instead (Lu, 11-10). DMs are left alone, and so is everything while Lu's
    # "API first" pick for that plan holds (11-15: #13209 moved visual at 97% despite it).
    targets, _quota_moved = _sc_quota.reroute(
        config, targets, channel, sender,
        api_ok=_sc_qa().api_ok(_sc_quota.settings(config)["source"]))
    if _quota_moved:
        pct = _sc_quota.status().get("percent")
        pairs = "、".join(f"{_label_of(a)} → {_label_of(b)}" for a, b in _quota_moved.items())
        store.add("system", f"转给 {pairs}（ChatGPT 额度 {pct:.0f}%）" if pct is not None else f"转给 {pairs}",
                  msg_type="system", channel=channel)

    if router.is_paused(channel):
        # Only emit the loop guard notice once per pause
        if not router.is_guard_emitted(channel):
            router.set_guard_emitted(channel)
            store.add(
                "system",
                f"The agents passed this back and forth {router.pause_hops(channel)} times, so I paused them. "
                "Type /continue to let them go on.",
                channel=channel
            )
        return

    # Build a readable message string for the wake prompt
    chat_msg = f"{sender}: {text}" if text else ""
    custom_prompt = text if is_hidden_session_request else ""

    # Session turn guard: if a session is active on this channel and the sender
    # is an agent, only allow triggering the agent whose turn it is.
    # Human @mentions are always allowed (the session engine handles pausing).
    sender_is_agent = sender in known_agents
    allowed_agent = session_engine.get_allowed_agent(channel) if session_engine and sender_is_agent else None

    # Scranton: if this message is a thread reply, woken agents answer in that thread.
    thread_root = _thread_root_of(msg, channel)

    for target in targets:
        # Session guard: suppress out-of-turn agent triggers
        if allowed_agent and target != allowed_agent:
            continue
        msg_for = chat_msg
        orig = next((a for a, b in _quota_moved.items() if b == target), "")
        if orig and chat_msg:
            msg_for = (f"{chat_msg}\n\n(Scranton: this was addressed to @{orig}; ChatGPT's plan is low, "
                       f"so it's yours. Read the thread for context and do it as @{orig} would.)")
        if _sc_batchable(sender, target, msg_type, text, custom_prompt, channel):
            _sc_batch_add(target, sender, text, channel, thread_root)
            continue
        await _wake_teammate(target, msg_for, channel, custom_prompt, thread_root)


# Lu, 11-17 (A): she writes to the project manager in bursts (348 messages that day, 181 of them
# under 30 s after the one before), and each one was a full paid turn, often undoing the last.
# Her messages to the PM wait until she has been quiet for BATCH_WAIT seconds (BATCH_MAX at most),
# then arrive as one. 紧急 goes straight through. [team] batch_seconds = 0 turns it off.
BATCH_MAX = 60
_sc_batches: dict = {}


def _sc_batch_wait() -> float:
    try:
        return float((config or {}).get("team", {}).get("batch_seconds", 60))   # 60 since 11-19: she sent 502 messages in 36 h, nearly each one woke the project manager
    except (TypeError, ValueError):
        return 20.0


def _sc_batchable(sender, target, msg_type, text, custom_prompt, channel) -> bool:
    via = _mentions_from()
    return bool(via and _sc_batch_wait() > 0 and msg_type == "chat" and not custom_prompt
                and str(sender).lower() == str(room_settings.get("username", "")).lower()
                and _re.sub(r"-\d+$", "", str(target).lower()) == via
                and "紧急" not in str(text or "") and "urgent" not in str(text or "").lower())


def _sc_batch_text(sender: str, texts: list) -> str:
    if len(texts) == 1:
        return f"{sender}: {texts[0]}"
    body = "\n".join(f"{i}) {t}" for i, t in enumerate(texts, 1))
    return (f"{sender}: ({len(texts)} messages sent one after another. Read them all first: a later one may "
            f"change an earlier one. Then answer once.)\n{body}")


def _sc_batch_add(target: str, sender: str, text: str, channel: str, thread_root) -> None:
    now = time.time()
    b = _sc_batches.get(target)
    if b is None:
        b = _sc_batches[target] = {"first": now, "items": [], "task": None, "sender": sender}
    b["items"].append((text, channel, thread_root))
    if b["task"] is not None:
        b["task"].cancel()
    delay = max(0.0, min(_sc_batch_wait(), b["first"] + BATCH_MAX - now))
    b["task"] = asyncio.ensure_future(_sc_batch_flush(target, delay))


async def _sc_batch_flush(target: str, delay: float) -> None:
    try:
        await asyncio.sleep(delay)
    except asyncio.CancelledError:
        return
    b = _sc_batches.pop(target, None)
    if not b:
        return
    by_ch: dict = {}
    for text, ch, th in b["items"]:
        by_ch.setdefault(ch, []).append((text, th))
    for ch, items in by_ch.items():
        threads = {th for _, th in items}
        try:
            await _wake_teammate(target, _sc_batch_text(b["sender"], [t for t, _ in items]), ch, "",
                                 threads.pop() if len(threads) == 1 else None)
        except Exception:
            _log_rate_limited("batch flush failed")


def _per_turn_agent(name: str) -> bool:
    """Cursor's CLI opens a new connection for every reply and drops it 10 s later, and extra copies
    register as name-2, name-3 (11-17: 38 of the day's 62 "disconnected" lines were webdev). That
    isn't someone going away, so it isn't announced."""
    base = _re.sub(r"-\d+$", "", str(name or "").lower())
    cmd = str(((config or {}).get("agents", {}).get(base, {}) or {}).get("command") or "")
    return base != str(name or "").lower() or Path(cmd).name in ("agent", "cursor-agent")


def _leave_note(name: str, text: str) -> None:
    if _per_turn_agent(name):
        return
    store.add(name, text, msg_type="leave", channel=_agent_last_channel.get(name, _last_active_channel))


def _mentions_from() -> str:
    """[team] mentions_from: the one teammate whose @owner reaches the owner's Mentions
    ("" = anyone). Lu's own choice is "pm" (11-10); it's a setting, not a rule of Scranton."""
    return str((config or {}).get("team", {}).get("mentions_from", "") or "").strip().lower()


def _asks_direct() -> set[str]:
    """[team] asks_owner: teammates whose own decision cards reach the owner without the project
    manager in between (Lu, 11-19: "可以让视觉直接 @我，不需要 PM 再转交"). Only a card with
    options counts ("需要我完整做决策了再 @我，否则就不要 @"); their plain @owner still goes to
    the project manager, as everyone's does."""
    v = (config or {}).get("team", {}).get("asks_owner") or []
    return {str(x).strip().lower() for x in (v if isinstance(v, list) else [v]) if str(x).strip()}


def _is_card(msg: dict | None) -> bool:
    return bool(msg and (msg.get("type") == "decision" or ((msg.get("metadata") or {}).get("choices") or [])))


# A message with no picture has to open with 「无图：<why>。」 (the picture check), so the @ that
# says who it is for comes after that clause: "无图：文案稿。@Lu 行 2 …要你给 4 样东西". 11-29: that
# reply was not seen as addressed to her, so the four things asked of her never reached Activity.
_LEAD_RE = _re.compile(r"^\s*(?:无图[:：][^。\n@]{0,40}。\s*)?(?:@[\w-]+[\s,，、]*)+")


def _is_delivery(msg: dict | None) -> bool:
    """Finished work handed to Lu: it carries a picture and asks nothing (no card, doesn't end on
    a question). Lu, 11-18: on that day 162 of the project manager's 165 messages to her passed on
    a teammate's report, a minute later and a paid turn each. A delivery goes to her directly;
    questions and choices still come from the project manager only."""
    if not isinstance(msg, dict) or not msg.get("attachments") or msg.get("type") == "decision":
        return False
    if ((msg.get("metadata") or {}).get("choices")):
        return False
    last = next((l for l in reversed(str(msg.get("text") or "").strip().split("\n")) if l.strip()), "")
    return not _re.search(r"[?？]\s*$|吗[。 ]?$", last.strip())


_ROW_RE = _re.compile(r"(?:\brow|行)\s*#?\s*(\d{1,3})(?!\d)", _re.I)
_ROW_LIST_RE = _re.compile(r"(?:\brow|行)\s*#?\s*(\d{1,3}(?:\s*[、,，/和&]\s*#?\d{1,3})*)(?!\d)", _re.I)


_ACK_RE = _re.compile(r"^\W*(?:(?:row|行)\s*#?\d{1,3}\W*)?(?:（[^）]{0,20}）\W*)?(?:收到|已读|明白|了解|好的|noted|got it)", _re.I)


def _row_ids(text: str) -> set[int]:
    """Row numbers a message names, also as a list: "行 61、48、67"."""
    return {int(n) for grp in _ROW_LIST_RE.findall(text or "") for n in _re.findall(r"\d{1,3}", grp)}


def _sc_github_waits(row: dict) -> str:
    """The PR link of a 等你 row that only Lu can finish on GitHub and that is still open, or ""."""
    import scranton_merges
    if row.get("state") != "waiting_lu":
        return ""
    src = [str(row.get("link") or ""), str(row.get("note") or "")]
    try:
        m = store.get_by_id(int(row.get("msg") or 0)) if row.get("msg") and store is not None else None
    except Exception:
        m = None
    if m:
        src.append(str(m.get("text") or ""))
    url = scranton_merges.pr_url(" ".join(src))
    if not url or not scranton_merges.lu_only(url):
        return ""
    return url if _sc_report.pr_state(url) is False else ""


_MERGE_NUDGED: dict[str, float] = {}
_MERGE_NUDGED_FILE = Path(__file__).parent / "data" / "merge-nudged.json"


def _merge_nudged_load() -> None:
    if _MERGE_NUDGED:
        return
    try:
        _MERGE_NUDGED.update(json.loads(_MERGE_NUDGED_FILE.read_text("utf-8")))
    except (OSError, ValueError):
        pass


def _merge_nudged_save(now: float) -> None:
    for k in [k for k, t in _MERGE_NUDGED.items() if now - float(t) > 7 * 86400]:
        _MERGE_NUDGED.pop(k, None)
    try:
        _MERGE_NUDGED_FILE.parent.mkdir(parents=True, exist_ok=True)
        atomic_write(_MERGE_NUDGED_FILE, json.dumps(_MERGE_NUDGED))
    except OSError:
        pass


async def _sc_merge_card_tick(now: float | None = None) -> list[str]:
    """Every 10 min: reviews all passed over two hours ago and Lu has no merge card → tell the
    project manager once (Lu, 11-29: PR #257 sat a day with every check passed)."""
    import mcp_bridge, scranton_merges
    now = time.time() if now is None else now
    cfg = (((config or {}).get("team") or {}).get("merge_cards") or {})
    repos = [str(x).lower() for x in (cfg.get("repos") or ["LuJin-Portfolio"])]
    lead = str(((config or {}).get("team") or {}).get("lead") or "pm")
    sent = []
    _merge_nudged_load()
    for ch in room_settings.get("channels", ["general"]):
        if _quiet_channel(ch):
            continue
        for it in scranton_merges.unsent_cards(store.get_recent(800, channel=ch), now, owner=mcp_bridge._owner_name(), lead=lead):
            key = f"{it['url']}@{int(it['at'])}"
            if key in _MERGE_NUDGED:
                continue
            gh_only = scranton_merges.lu_only(it["url"])
            repo = scranton_merges.PR_RE.search(it["url"]).group(2).lower()
            if repo not in repos and not gh_only:
                continue                          # QA merges these itself; no card is owed
            if _sc_report.pr_state(it["url"]) is not False:
                continue                          # merged already, or GitHub can't be read: say nothing
            _MERGE_NUDGED[key] = now
            store.add("Scranton", scranton_merges.nudge_text(lead, it, gh_only), channel=ch,
                      reply_to=it["msg"] if isinstance(it["msg"], int) else None)
            sent.append(it["url"])
    if sent:
        _merge_nudged_save(now)
    return sent


_WANTS_HER_RE = _re.compile(r"要你|需要你|请你|等你|你给|你提供|你来定|你定|你选|你确认|你点|你合|由你")
_NOT_HER_RE = _re.compile(r"不需要你|不用你|不要你|你不用|你什么都不用|跟你没关系|和你没关系|不用等你")


def _sc_answer_to_her(board, msg: dict, sender: str, text: str, channel: str) -> bool:
    """She asked about a row ("行 2：有什么需要我做的吗？"); a teammate answers in that thread. If the
    answer asks something of her ("要你给 4 样东西才能上线") the row is hers: 等你, pointing at the
    answer. If it asks nothing ("现在不需要你做什么") the row keeps its state and only notes the
    answer, so no card comes up for a reply that wants nothing from her."""
    rid = msg.get("reply_to")
    if not isinstance(rid, int):
        return False
    done = False
    for r in board.rows(channel):
        note = str(r.get("note") or "")
        if not note.startswith(f"Lu 问了（#{rid}）"):
            continue
        rest = note.split("｜", 1)[1] if "｜" in note else ""
        wants = bool(_WANTS_HER_RE.search(text or "")) and not _NOT_HER_RE.search(text or "")
        if wants:
            board.upsert(channel, "Scranton", id=r["id"], state="waiting_lu", msg=msg["id"],
                         note=f"{sender} 回了她的提问，要她做事（#{msg['id']}）｜{rest[:100]}")
        else:
            board.upsert(channel, "Scranton", id=r["id"], state=r.get("state") or "doing",
                         note=f"{sender} 回了她的提问（#{msg['id']}），不用她做事｜{rest[:100]}")
        done = True
    return done


def _sc_back_to_her(board, msg: dict, sender: str, text: str, channel: str) -> bool:
    """She answered a row; the teammate did what she said and posted the result with a picture,
    naming the row but not @-ing her (often on purpose, at night). The row stayed 在做 with the
    note "Lu 回了（#…）：<her words>", and four hours later Activity showed it as "No update" with
    her own answer on it: to her, "I replied and it is still there" (11-28 22:30 to 11-29: rows
    12, 88, 86 in #lu-portfolio, each delivered within 15 minutes). The result is hers to look at:
    the row goes back to 等你 and points at the result. Nobody is pinged."""
    if not msg.get("attachments") or ((msg.get("metadata") or {}).get("choices")):
        return False
    import mcp_bridge
    if mcp_bridge.STILL_GOING_RE.search(text or ""):
        return False
    lead = _LEAD_RE.match(text or "")
    body = (text or "")[len(lead.group(0)):] if lead else (text or "")
    if _ACK_RE.match(body):
        return False
    ids = _row_ids(_re.split(r"[：:。\n]", body, maxsplit=1)[0][:40])
    done = False
    for r in board.rows(channel):
        if int(r.get("id") or 0) in ids and r.get("state") == "doing" and str(r.get("note") or "").startswith("Lu 回了"):
            board.upsert(channel, "Scranton", id=r["id"], state="waiting_lu", msg=msg["id"],
                         note=f"{sender} 按她的回复改好了（#{msg['id']}），等她看｜{str(r.get('note') or '')[:80]}")
            done = True
    return done


def _lu_has_waiting(since: float) -> bool:
    """Is there anything for Lu's 09:00 / 18:00 list? A board row waiting on her, or a teammate
    @-ing her since the list last ran. When unsure, yes: a list too many beats a missed one."""
    try:
        import mcp_bridge
        board = mcp_bridge.BOARD
        if board is not None:
            for ch in list(board.data.keys()):
                if any(r.get("state") == "waiting_lu" for r in board.rows(ch)):
                    return True
        owner = str(room_settings.get("username") or (config or {}).get("team", {}).get("owner", "Lu"))
        tag = f"@{owner}".lower()
        for m in store.get_recent(600) if store is not None else []:
            if float(m.get("timestamp") or 0) <= since or m.get("type", "chat") != "chat":
                continue
            if m.get("sender") not in (owner, "system", "scranton", "Scranton") and tag in str(m.get("text") or "").lower():
                return True
        return False
    except Exception:
        log.exception("waiting check")
        return True


def _sc_schedule_migrate() -> None:
    """Once (12-03): the 09:00 and 18:00 lists for Lu only run when something waits on her, and the
    separate low-priority list is switched off (the 18:00 list already takes it in). Off, not deleted."""
    if schedules is None or room_settings.get("schedules_migrated_1203"):
        return
    try:
        for s in schedules.list_all():
            p = str(s.get("prompt") or "")
            if p.startswith(("09:00 的清单", "18:00 的清单")):
                schedules.set_fields(s["id"], only_if="waiting_lu")
            elif p.startswith("低优先级项目") and s.get("active"):
                schedules.toggle(s["id"])
        room_settings["schedules_migrated_1203"] = True
        _save_settings()
    except Exception:
        log.exception("schedule migrate")


SKILL_CHECKUP_PROMPT = """每月 1 号的 skill 体检（Lu，2026-12-11 选 B）。今天只出方案，不改任何 skill：
1. 把 ~/.claude/skills、~/.agents/skills 里 Lu 自己的 skill（jin-design-taste、design-review-checklist 等，第三方装的不动）逐个读一遍。每个列出：哪几句是新模型不需要的手把手指令、哪几句和别处重复、哪句已经过时。只列要删或要合并的原句，不重写全文。
2. 把 Scranton 里 Lu 点了 Keep 的教训（每个项目的教训清单）和上个月的定稿卡挑一遍：同一个纠正出现两次以上、但还没写进对应 skill 的，写成一行准备补进去。
3. 「为什么不要」：在上个月 Lu 的消息里找她说「不要 / 太 X / 不喜欢 / 不对」并带了原因的，整理成「不要 X，因为 Y（#消息号）」，准备写进 jin-design-taste。没说原因的不编原因，标「原因待 Lu 补」。
4. 在本频道发一张卡给 @Lu：每个 skill 一段（删几句、补几句，附原句），choices 用「全部照改」「我逐条看」「这个月不改」。Lu 说改之前一个字都不动；改完开 PR 或照她说的方式落地。
5. 不跑 npx skills update / add / remove（那是 Harness Manager 另外的流程，要先发改动摘要给 Lu 批准）。"""


def _sc_schedule_skills_checkup() -> None:
    """Once (12-11, B): the monthly skill check-up, 09:17 on the 1st, by the Harness Manager."""
    if schedules is None or room_settings.get("skills_checkup_1211"):
        return
    try:
        target = "harness" if "harness" in ((config or {}).get("agents") or {}) else str(((config or {}).get("team") or {}).get("lead") or "pm")
        s = schedules.create(SKILL_CHECKUP_PROMPT, [target], channel=f"dm-{target}", daily_at="09:17", created_by="scranton")
        schedules.set_fields(s["id"], only_if="first_of_month")
        room_settings["skills_checkup_1211"] = True
        _save_settings()
    except Exception:
        log.exception("skills checkup schedule")


def _row_waits_on(r: dict, rid: int) -> bool:
    """Does this row wait on message `rid`? Yes when the row points at it, names it in its note, or
    points at a question asked inside the thread `rid` started: an answer given from Activity is
    filed under the thread's first message, not under the question (12-01: the PM's A/B #27749 was
    a reply in her own thread #27745; her "B" was filed under #27745 and the row never moved)."""
    if int(r.get("msg") or 0) == rid or _re.search(rf"#{rid}(?!\d)", str(r.get("note") or "")):
        return True
    try:
        q = store.get_by_id(int(r.get("msg") or 0)) if store is not None and r.get("msg") else None
    except Exception:
        q = None
    return bool(q and q.get("reply_to") == rid)


_sc_shelf_obj = None


def _sc_shelf():
    """data/approved: what Lu said yes to, with its files (scranton_approved.py, Lu 12-07)."""
    global _sc_shelf_obj
    if _sc_shelf_obj is None:
        import scranton_approved
        data_dir = Path((config or {}).get("server", {}).get("data_dir", "./data"))
        uploads = Path(((config or {}).get("images", {}) or {}).get("upload_dir", "./uploads"))
        _sc_shelf_obj = scranton_approved.Shelf(data_dir / "approved", Path.home(), uploads)
    return _sc_shelf_obj


def _sc_keep_approved(msg: dict, wait: bool = False) -> None:
    """Copying files can take a moment: done off the event loop."""
    import threading
    import scranton_approved

    def work():
        try:
            owner = str(room_settings.get("username") or "Lu")
            team = set(((config or {}).get("agents") or {}).keys())
            item = scranton_approved.consider(_sc_shelf(), msg, store.get_by_id, owner, team,
                                              recent=lambda ch: store.get_recent(4000, channel=ch))
            if item and not wait:
                _sc_spec_ask(item)
        except Exception:
            log.exception("approved shelf")
    if wait:
        work()
    else:
        threading.Thread(target=work, daemon=True).start()


def _sc_spec_ask(item: dict) -> None:
    """Lu just approved a picture/motion: the project manager writes down what it is (12-11, A)."""
    import scranton_spec
    if _re.sub(r"-\d+$", "", str(item.get("by") or "").lower()) not in scranton_spec.MAKERS:
        return
    lead = str(((config or {}).get("team") or {}).get("lead") or "pm")
    ch = item.get("channel") or "general"
    row = f"行 {item['row']} " if item.get("row") else ""
    had = "，替换现在那张" if scranton_spec.read(ch) else ""
    store.add("Scranton", f"@{lead} Lu 认可了 {item.get('by')} 的 {row}（#{item.get('target')}）。用 spec_card 把这一版定了什么写成 "
                          f"3–8 行定稿卡{had}：颜色、字体、构图、角色特征、尺寸或速度，写能检查的，不写「高级」「干净」。"
                          f"以后的版本都照它做。", channel=ch, reply_to=item.get("approval"))


def _sc_shelf_backfill() -> None:
    """Once: go through what Lu already approved, so the shelf starts with the past weeks."""
    global _sc_shelf_obj
    if room_settings.get("approved_backfilled_1207d") or store is None:
        return
    # the first pass (12-07 19:5x) also kept two "not yet" answers and quoted cards: start the shelf over,
    # keeping that first one beside it
    shelf_dir = Path((config or {}).get("server", {}).get("data_dir", "./data")) / "approved"
    if shelf_dir.exists():
        shelf_dir.rename(shelf_dir.with_name(f"approved.first-pass-{int(_time_feed.time())}"))
        _sc_shelf_obj = None
    import threading

    def work():
        try:
            owner = str(room_settings.get("username") or "Lu").lower()
            for m in store.get_since(0):
                if str(m.get("sender") or "").lower() == owner:        # replies and "@video 行 90：可以" alike
                    _sc_keep_approved(m, wait=True)
            room_settings["approved_backfilled_1207d"] = True
            _save_settings()
        except Exception:
            log.exception("approved backfill")
    threading.Thread(target=work, daemon=True).start()


def _sc_board_follow(msg: dict, sender: str, text: str, channel: str, msg_type: str, is_owner: bool) -> None:
    """The board keeps up by itself (Lu, 11-18: "很多东西我已经回复了，点进去并没有更新，一直在等待").
    - She answers a message a 等你 row points at (the row's message, or a #number in its note):
      the row goes back to 在做 with her answer noted.
    - A teammate hands her finished work and names the row ("行 48"): the row becomes 等你."""
    import mcp_bridge
    board = mcp_bridge.BOARD
    if board is None or msg_type != "chat" or not isinstance(msg.get("id"), int):
        return
    if is_owner:
        rid = msg.get("reply_to")
        # answered from Activity: her message opens with the row ("@pm 行 45：…")
        named = _row_ids((text or "")[:60])
        if not isinstance(rid, int) and not named:
            return
        said = _sc_said_mod.body_of(text)[:60]
        # Rows in other channels count too, when she answers the very message they wait on: the
        # twice-a-day list is sent in dm-pm for rows that live in the project channels (12-01:
        # "3C：但是 Lumi 要动起来哦" under the list left row 15 of #lumin-sotry-telling on her list).
        elsewhere = []
        if isinstance(rid, int):
            for ch in [c for c in list(board.data) if c != channel]:
                elsewhere += [(ch, r) for r in board.rows(ch) if r.get("state") == "waiting_lu" and _row_waits_on(r, rid)]
        try:
            asked = store.get_by_id(rid) if store is not None and isinstance(rid, int) else None
        except Exception:
            asked = None
        items = len(_re.findall(r"(?m)^\s*\d{1,2}[.、．]\s*\S", str((asked or {}).get("text") or "")))
        if len(elsewhere) > 1 or items > 1:
            # One message that asks about several rows: her answer says which ("3C", "第 3 件").
            # A remark that names no item moves nothing; it could be about any of them.
            n = _re.match(r"\s*(?:第\s*)?(\d{1,2})\s*(?:件|[A-Da-d]\b|[：:.、，,]|$)", said)
            elsewhere = [(ch, r) for ch, r in elsewhere
                         if n and _re.search(rf"第\s*{n.group(1)}\s*件", str(r.get("note") or ""))]
        for ch, r in [(channel, r) for r in board.rows(channel)] + elsewhere:
            hit = int(r.get("id") or 0) in named or (isinstance(rid, int) and _row_waits_on(r, rid))
            if ch != channel:
                named_here, channel_of_row = set(), ch
            else:
                named_here, channel_of_row = named, channel
            by_name = int(r.get("id") or 0) in named_here
            hers = str(r.get("who") or "").lower() in (str(room_settings.get("username") or "Lu").lower(), "lu")
            # naming the row answers it whatever it said before, also a row she was doing herself
            if hit and (r.get("state") in (("waiting_lu", "blocked") if by_name else ("waiting_lu",))
                        or (by_name and hers and r.get("state") != "live")
                        or (by_name and r.get("state") != "live" and _sc_said_mod.asks_back(text))):
                # Once she has answered, the row is the team's again: its owner is whoever keeps the
                # row (11-19: a row with who = Lu came straight back as "yours" after she had said
                # "这个可以删掉了"). The row keeps pointing at the team's question, not at her answer.
                gh = _sc_github_waits(r)
                if gh:
                    # Only her click on GitHub finishes this one; whatever she writes here, it stays
                    # on her list until the PR is merged (the board tick takes merged rows off).
                    board.upsert(channel_of_row, "Scranton", id=r["id"], state="waiting_lu",
                                 note=f"Lu 回了（#{msg['id']}）：{said}｜还差她在 GitHub 上点：{gh}")
                    continue
                if _sc_said_mod.asks_back(text):
                    # Her reply is a question, not a decision. A row waiting for her stays on her
                    # list; a stuck or running row stays what it was (11-29: "@copy 行 2：有什么需要
                    # 我做的吗？" turned a blocked row into 在做 · "Lu 回了"). Whoever answers her
                    # decides what happens next: see _sc_answer_to_her.
                    board.upsert(channel_of_row, "Scranton", id=r["id"], state=r.get("state") or "waiting_lu",
                                 note=f"Lu 问了（#{msg['id']}）：{said}｜{_re.sub(r'^Lu 问了（#[0-9]+）：[^｜]*｜', '', str(r.get('note') or ''))[:120]}")
                    continue
                board.upsert(channel_of_row, "Scranton", id=r["id"], state="doing",
                             who=(str(r.get("by") or "") if str(r.get("by") or "").lower() not in ("", "scranton", "lu") else "pm") if hers else "",
                             note=f"Lu 回了（#{msg['id']}）：{said}")
    elif _sc_answer_to_her(board, msg, sender, text, channel) or _sc_back_to_her(board, msg, sender, text, channel):
        return
    elif _is_delivery(msg):
        lead = _LEAD_RE.match(text or "")
        owner = _re.escape(str(room_settings.get("username") or "Lu"))
        if not lead or not _re.search(r"(^|[^\w])@(" + owner + r"|lu)(?![\w-])", lead.group(0), _re.I):
            return
        if mcp_bridge.STILL_GOING_RE.search(text or ""):
            return   # a picture with "接着做，15:00 交" is progress: the row stays where it is
        # Only the row the message opens with, and not an acknowledgement. 11-20: QA's "@Lu 行 146
        # 收到：… @dev … 你手上的行 144 交完再做" put row 144 on her list with row 146's text and
        # picture: every row number anywhere in the message was linked, and "收到" counted as work.
        body = (text or "")[len(lead.group(0)):]
        if _ACK_RE.match(body):
            return
        ids = _row_ids(_re.split(r"[：:。\n]", body, maxsplit=1)[0][:40])
        for r in board.rows(channel):
            if int(r.get("id") or 0) in ids and r.get("state") not in ("live", "waiting_lu"):
                board.upsert(channel, "Scranton", id=r["id"], state="waiting_lu", msg=msg["id"],
                             note=f"{sender} 交给 Lu 了（#{msg['id']}）")


def _sc_board_seen(target: dict, mid: int, emoji: str) -> int:
    """Lu, 11-18: "不需要我回答的，我就 thumbs up 表明我看到过了，但是它并没有消失". Her reaction on a
    message closes the 等你 rows that point at it: seen, nothing more wanted. Nobody is woken;
    the note says what happened, and anyone who still needs an answer sets the row back."""
    import mcp_bridge
    said = _sc_said()
    if said is not None and emoji not in ("👎", "❌"):
        said.accept_result(int(mid))     # her reaction on a result accepts what it was shown for
    board = mcp_bridge.BOARD
    if board is None:
        return 0
    ch = target.get("channel") or "general"
    n = 0
    for r in board.rows(ch):
        if r.get("state") == "waiting_lu" and (int(r.get("msg") or 0) == mid or _re.search(rf"#{mid}(?!\d)", str(r.get("note") or ""))):
            board.upsert(ch, "Scranton", id=r["id"], state="live", note=f"Lu {emoji} 看过了（#{mid}），不用再等她")
            n += 1
    return n


def _lu_ask_for_pm(sender: str, text: str, channel: str, msg: dict | None = None) -> bool:
    """True when a teammate other than [team] mentions_from opens a channel message with @owner.
    A delivery (see _is_delivery) is not routed to the project manager: it is hers to look at."""
    if _is_delivery(msg):
        return False
    who = str(sender or "").lower()
    if _is_card(msg) and _re.sub(r"-\d+$", "", who) in _asks_direct():
        return False        # their question, with options, is hers to answer
    owner = str(room_settings.get("username", "") or "").lower()
    via = _mentions_from()
    if (not owner or not via or who in ("", "system", owner) or _re.sub(r"-\d+$", "", who) == via
            or str(channel or "").startswith("dm-")
            or via not in ((config or {}).get("agents") or {})):
        return False
    lead = _LEAD_RE.match(str(text or ""))
    if not lead:
        return False
    return bool(_re.search(r"(^|[^\w])@(" + _re.escape(owner) + r"|lu)(?![\w-])", lead.group(0), _re.I))


def _thread_root_of(msg: dict, channel: str):
    """The id of the thread this message is in (None if it's top level)."""
    thread_root = None
    try:
        rt = msg.get("reply_to")
        seen = set()
        while rt is not None and rt not in seen:
            seen.add(rt)
            parent = store.get_by_id(int(rt))
            if not parent or parent.get("channel", "general") != channel:
                break  # a thread never crosses channels
            thread_root = parent["id"]
            rt = parent.get("reply_to")
    except Exception:
        thread_root = None
    return thread_root



def _team_handles() -> set:
    """Teammates a message can be handed to (Grok Bot reads its own mentions, so it isn't one)."""
    return {str(a).lower() for a in (config or {}).get("agents", {})} - {_sc_grok.HANDLE}


def _is_humans_chat(m) -> bool:
    """A chat message you wrote (not a teammate's, the system's or Grok Bot's)."""
    if not m or m.get("type", "chat") != "chat":
        return False
    who = str(m.get("sender", "")).lower()
    agents_lc = {str(a).lower() for a in (config or {}).get("agents", {})}
    return not (who in agents_lc or who.rsplit("-", 1)[0] in agents_lc or who in ("system", "grok"))


def _added_mentions(old: str, new: str) -> list:
    """Teammates @-ed in the new text but not in the old one."""
    if not router:
        return []
    before = {m.lower() for m in router.parse_mentions(old or "")}
    after = [m.lower() for m in router.parse_mentions(new or "")]
    return sorted({m for m in after if m not in before} & _team_handles())

async def _wake_teammate(target: str, chat_msg: str, channel: str, custom_prompt: str = "", thread_root=None):
    """Hand one message to one teammate: start them if needed, add them to the channel, trigger."""
    import mcp_bridge
    if True:
        # Skip pending instances — they haven't been named/claimed yet
        if registry:
            inst = registry.get_instance(target)
            if inst and inst.get("state") == "pending":
                return
        if target == _sc_grok.HANDLE:
            return   # Grok Bot isn't a CLI here: it reads its mentions with `scranton.sh grok mentions`
        available = agents.is_available(target)
        if not available and target in (config or {}).get("agents", {}):
            # Scranton: @-ing a teammate who isn't running starts them; the message waits in
            # their queue (kept across the start), and they join this channel.
            res = await asyncio.to_thread(_scranton_ops.ensure_running, [target], config)
            if target in res.get("failed", {}):
                _report_start(res, channel, "mentioned")
                return
            if res.get("started"):
                _report_start(res, channel, "mentioned")
        elif not available:
            store.add("system", f"{target} isn't on the team, so nobody got this.", msg_type="system", channel=channel)
            return
        elif not mcp_bridge.is_online(target):
            store.add("system", f"{_label_of(target)} isn't running. They'll get this when they start.", msg_type="system", channel=channel)
        if not channel.startswith("dm-") and _add_members(channel, [target]):
            _save_settings()
            await broadcast_settings()
        await agents.trigger(target, message=chat_msg, channel=channel, prompt=custom_prompt,
                             thread=thread_root)


# --- broadcasting ---

async def _broadcast(raw_json: str):
    """Send a pre-serialized JSON string to all WebSocket clients."""
    dead = set()
    for client in list(ws_clients):
        try:
            await client.send_text(raw_json)
        except Exception:
            dead.add(client)
    ws_clients.difference_update(dead)


async def broadcast(msg: dict):
    data = json.dumps({"type": "message", "data": msg})
    dead = set()
    for client in list(ws_clients):
        try:
            await client.send_text(data)
        except Exception:
            dead.add(client)
    ws_clients.difference_update(dead)


async def broadcast_status():
    status = agents.get_status()
    paused = [ch for ch in room_settings.get("channels", ["general"]) if router.is_paused(ch)]
    status["paused"] = bool(paused)
    status["paused_channels"] = paused   # Scranton: the page shows the pause card only where it's true
    tp = _team_paused()
    status["team_paused"] = {"since": tp["since"], "held": _team_held_count()} if tp else None
    data = json.dumps({"type": "status", "data": status})
    dead = set()
    for client in list(ws_clients):
        try:
            await client.send_text(data)
        except Exception:
            dead.add(client)
    ws_clients.difference_update(dead)


async def broadcast_typing(agent_name: str, is_typing: bool):
    data = json.dumps({"type": "typing", "agent": agent_name, "active": is_typing})
    dead = set()
    for client in list(ws_clients):
        try:
            await client.send_text(data)
        except Exception:
            dead.add(client)
    ws_clients.difference_update(dead)


async def broadcast_clear(channel: str | None = None):
    payload = {"type": "clear"}
    if channel:
        payload["channel"] = channel
    data = json.dumps(payload)
    dead = set()
    for client in list(ws_clients):
        try:
            await client.send_text(data)
        except Exception:
            dead.add(client)
    ws_clients.difference_update(dead)


async def broadcast_todo_update(msg_id: int, status: str | None):
    data = json.dumps({"type": "todo_update", "data": {"id": msg_id, "status": status}})
    dead = set()
    for client in list(ws_clients):
        try:
            await client.send_text(data)
        except Exception:
            dead.add(client)
    ws_clients.difference_update(dead)


async def broadcast_settings():
    data = json.dumps({"type": "settings", "data": room_settings})
    dead = set()
    for client in list(ws_clients):
        try:
            await client.send_text(data)
        except Exception:
            dead.add(client)
    ws_clients.difference_update(dead)


async def broadcast_rule(action: str, rule: dict):
    data = json.dumps({"type": "rule", "action": action, "data": rule})
    dead = set()
    for client in list(ws_clients):
        try:
            await client.send_text(data)
        except Exception:
            dead.add(client)
    ws_clients.difference_update(dead)


async def broadcast_job(action: str, data: dict):
    payload = json.dumps({"type": "job", "action": action, "data": data})
    dead = set()
    for client in list(ws_clients):
        try:
            await client.send_text(payload)
        except Exception:
            dead.add(client)
    ws_clients.difference_update(dead)


async def broadcast_schedule(action: str, schedule: dict):
    payload = json.dumps({"type": "schedule", "action": action, "data": schedule})
    dead = set()
    for client in list(ws_clients):
        try:
            await client.send_text(payload)
        except Exception:
            dead.add(client)
    ws_clients.difference_update(dead)


async def broadcast_session(action: str, session: dict):
    payload = json.dumps({"type": "session", "action": action, "data": session})
    dead = set()
    for client in list(ws_clients):
        try:
            await client.send_text(payload)
        except Exception:
            dead.add(client)
    ws_clients.difference_update(dead)


async def broadcast_hats():
    data = json.dumps({"type": "hats", "data": agent_hats})
    dead = set()
    for client in list(ws_clients):
        try:
            await client.send_text(data)
        except Exception:
            dead.add(client)
    ws_clients.difference_update(dead)


async def broadcast_agents():
    """Send updated agent config (from registry) to all WebSocket clients."""
    agent_cfg = registry.get_agent_config() if registry else {}
    data = json.dumps({"type": "agents", "data": agent_cfg})
    dead = set()
    for client in list(ws_clients):
        try:
            await client.send_text(data)
        except Exception:
            dead.add(client)
    ws_clients.difference_update(dead)


def _on_registry_change():
    """Called from registry (any thread) when instances register/deregister/claim/rename."""
    # Update router with current agent names (base names + registered instances)
    if router and registry:
        base_names = list(registry.get_bases().keys())
        # Only include active instances in routing (pending ones are inert)
        instance_names = registry.get_active_names()
        all_names = list(set(base_names + instance_names))
        router.update_agents(all_names)
    # Broadcast to WebSocket clients
    if _event_loop:
        asyncio.run_coroutine_threadsafe(broadcast_agents(), _event_loop)
        asyncio.run_coroutine_threadsafe(broadcast_status(), _event_loop)


# --- WebSocket ---


# A request whose body is not JSON is the caller's mistake: answer 400, not a 500 with a stack
# trace in server.log (12-03: 40 endpoints read the body unguarded).
@app.exception_handler(json.JSONDecodeError)
async def _bad_json(request: Request, exc: json.JSONDecodeError):
    return JSONResponse({"error": "the request body is not valid JSON"}, status_code=400)

@app.websocket("/ws")
async def websocket_endpoint(websocket: WebSocket):
    # --- Security: validate session token on WebSocket connect ---
    token = websocket.query_params.get("token", "")
    # Scranton: browsers always send Origin on WebSockets; only our own pages may connect.
    ws_origin = getattr(websocket, "headers", {}).get("origin")
    if ws_origin and ws_origin.rstrip("/") not in getattr(sys.modules[__name__], "allowed_ws_origins", set()):
        token = ""  # fall through to the same rejection as a bad token
    if token != session_token:
        # Must accept before closing so the browser receives the close frame.
        # Code 4003 triggers an auto-reload in the client to pick up the new token.
        await websocket.accept()
        await websocket.close(code=4003, reason="forbidden: invalid session token")
        return

    await websocket.accept()
    ws_clients.add(websocket)

    # Send settings
    await websocket.send_text(json.dumps({"type": "settings", "data": room_settings}))

    # Send registered instances (used for pills/mentions)
    agent_cfg = registry.get_agent_config() if registry else {}
    await websocket.send_text(json.dumps({"type": "agents", "data": agent_cfg}))

    # Send base agent colors (used for message coloring, no pills)
    base_colors = {}
    for name, cfg in config.get("agents", {}).items():
        base_colors[name] = {"color": cfg.get("color", "#888"), "label": cfg.get("label", name)}
    await websocket.send_text(json.dumps({"type": "base_colors", "data": base_colors}))

    # Send todos {msg_id: status}
    await websocket.send_text(json.dumps({"type": "todos", "data": store.get_todos()}))

    # Send rules
    await websocket.send_text(json.dumps({"type": "rules", "data": rules.list_all()}))

    # Send hats
    await websocket.send_text(json.dumps({"type": "hats", "data": agent_hats}))

    # Send jobs
    await websocket.send_text(json.dumps({"type": "jobs", "data": jobs.list_all()}))

    # Send schedules
    await websocket.send_text(json.dumps({"type": "schedules", "data": schedules.list_all()}))

    # Send pending instances (so late-connecting browsers still see the naming lightbox)
    if registry:
        for inst in registry.get_all().values():
            if inst.get("state") == "pending":
                await websocket.send_text(json.dumps({
                    "type": "pending_instance",
                    "name": inst["name"],
                    "base": inst.get("base", ""),
                    "label": inst.get("label", inst["name"]),
                    "color": inst.get("color", "#888"),
                }))

    # Send history (per channel based on history_limit)
    limit_val = room_settings.get("history_limit", "all")
    # Scranton: "all" meant 10,000 per channel, sent and rendered on every page load and
    # every reconnect (18 MB at 30k messages). The newest 1,000 per channel is plenty to read;
    # search still covers everything.
    count = HISTORY_CAP if limit_val == "all" else min(int(limit_val), HISTORY_CAP)
    
    # Scranton (Lu, 11-10: phone and Mac app took ~5 s to open): the page opens with the newest
    # INITIAL_HISTORY per channel; scrolling up loads the rest, and Activity gets its own list
    # (/api/scranton/inbox-feed), so nothing that needs Lu is missed.
    count = min(count, INITIAL_HISTORY)
    history = []
    for ch in room_settings["channels"]:
        history.extend(store.get_recent(count, channel=ch))
    # A thread whose first message is older than that still shows where it started.
    have = {m.get("id") for m in history}
    for m in list(history):
        rt, hops = m.get("reply_to"), 0
        while rt is not None and rt not in have and hops < 20:
            root = store.get_by_id(int(rt))
            if not root:
                break
            have.add(root["id"])
            history.append({**root, "_extra": True})
            rt, hops = root.get("reply_to"), hops + 1
    
    # Sort history by timestamp to interleave messages from different channels correctly
    history.sort(key=lambda m: m.get("timestamp", 0))
    
    # Saved messages have their own boundary; presence updates can arrive at
    # any time and must never make old history look like new chat.
    for offset in range(0, len(history), 100):
        await websocket.send_text(json.dumps({
            "type": "history", "messages": history[offset:offset + 100],
        }))
        await asyncio.sleep(0)
    await websocket.send_text(json.dumps({"type": "history_complete"}))

    # Send status
    await broadcast_status()

    try:
        while True:
            raw = await websocket.receive_text()
            try:
                event = json.loads(raw)
            except ValueError:
                continue
            if not isinstance(event, dict):
                continue   # a stray "null" must not close the connection (sending would then fail)

            if event.get("type") == "message":
                text = event.get("text", "").strip()
                attachments = event.get("attachments", [])
                sender = event.get("sender") or room_settings.get("username", "user")
                channel = event.get("channel", "general")
                # Scranton: a stale view (renamed/deleted channel) must not store
                # messages where no list shows them.
                if channel not in room_settings.get("channels", ["general"]):
                    channel = "general"

                if not text and not attachments:
                    continue

                # Command handling
                if text.startswith("/"):
                    cmd_parts = text.split()
                    cmd = cmd_parts[0].lower()
                    if cmd == "/clear":
                        store.clear(channel=channel)
                        await broadcast_clear(channel=channel)
                        continue
                    if cmd in ("/接回", "/catchup", "/catch-up"):
                        _sc_catch_up(channel)
                        continue
                    if cmd in ("/暂停", "/pause", "/恢复", "/resume"):
                        await _team_set_paused(cmd in ("/暂停", "/pause"), by=sender)
                        continue
                    if cmd == "/continue":
                        # Resume the channel it was typed in (no argument resumed #general),
                        # and say so: the command itself isn't stored as a message.
                        router.continue_routing(channel)
                        store.add("system", f"{_label_of(sender)} let the agents continue.", channel=channel)
                        await broadcast_status()
                        continue
                    # Broadcast slash commands — expand without storing the raw command.
                    # _handle_new_message will store the expanded version.
                    if cmd in ("/hatmaking", "/artchallenge", "/roastreview", "/poetry"):
                        await _handle_new_message({"sender": sender, "text": text, "channel": channel})
                        continue

                # Store message — the on_message callback handles broadcast + triggers
                reply_to = event.get("reply_to")
                if reply_to is not None:
                    reply_to = int(reply_to)

                # Scranton: a message sent on your behalf by another tool (a Claude session) keeps
                # your name but says so: "via Claude" (Lu, 11-09, 4B).
                via = str(event.get("via") or "").strip().lower()
                meta = {"via": via} if _VIA_RE.fullmatch(via or "") else None
                store.add(sender, text, attachments=attachments, reply_to=reply_to,
                          channel=channel, metadata=meta)

            elif event.get("type") == "react":
                # Scranton: toggle an emoji reaction by the human on a message.
                try:
                    mid = int(event.get("id"))
                except (TypeError, ValueError):
                    continue
                emoji = str(event.get("emoji") or "")[:16]
                if not emoji or any(c.isspace() for c in emoji):
                    continue
                target = store.get_by_id(mid)
                if not target:
                    continue
                who = room_settings.get("username", "user")
                reactions = {k: list(v) for k, v in (target.get("reactions") or {}).items()}
                users = reactions.get(emoji, [])
                if who in users:
                    users.remove(who)
                else:
                    users.append(who)
                if users:
                    reactions[emoji] = users
                else:
                    reactions.pop(emoji, None)
                if len(reactions) > 20:
                    continue
                store.update_message(mid, {"reactions": reactions})
                await _broadcast(json.dumps({"type": "reaction", "id": mid, "reactions": reactions}))
                if who in users:
                    try:
                        _sc_board_seen(target, mid, emoji)
                    except Exception:
                        _log_rate_limited("board seen failed")
                continue

            elif event.get("type") == "delete":
                ids = event.get("ids", [])
                if ids:
                    # Scranton: deleting a thread's first message takes its replies with it, so
                    # they don't linger in search with nothing to open.
                    want = {int(i) for i in ids}
                    grew = True
                    while grew:
                        extra = {m["id"] for m in store.get_since(-1)
                                 if m.get("reply_to") is not None and int(m["reply_to"]) in want and m["id"] not in want}
                        grew = bool(extra)
                        want |= extra
                    deleted = store.delete(sorted(want))
                    if deleted:
                        data = json.dumps({"type": "delete", "ids": deleted})
                        dead = set()
                        for client in list(ws_clients):
                            try:
                                await client.send_text(data)
                            except Exception:
                                dead.add(client)
                        ws_clients.difference_update(dead)
                continue

            elif event.get("type") == "edit_text":
                # Scranton: fix a typo in your own message. Agents already got the original, so
                # an edit doesn't wake anyone again; the message shows "edited".
                try:
                    mid = int(event.get("id"))
                except (TypeError, ValueError):
                    continue
                text = str(event.get("text") or "").strip()
                if not text or len(text) > 20000:
                    continue
                cur = store.get_by_id(mid)
                if not _is_humans_chat(cur):
                    continue   # only your own chat messages
                if text == cur.get("text"):
                    continue
                # Teammates the edit @s for the first time never got this message: the page offers
                # to send it to them (Lu, 11-09). Nobody is woken without that click.
                added = _added_mentions(cur.get("text", ""), text)
                import time as _tedit
                updated = store.update_message(mid, {"text": text, "edited": _tedit.time()})
                if updated:
                    payload = json.dumps({"type": "edit", "message": updated, "added_mentions": added})
                    for client in list(ws_clients):
                        try:
                            await client.send_text(payload)
                        except Exception:
                            pass
                continue

            elif event.get("type") == "edit_resend":
                # Scranton: after an edit added @someone, you chose to send the edited message to them.
                try:
                    mid = int(event.get("id"))
                except (TypeError, ValueError):
                    continue
                cur = store.get_by_id(mid)
                if not _is_humans_chat(cur):
                    continue
                mentioned = {m.lower() for m in router.parse_mentions(cur.get("text", ""))} if router else set()
                to = [str(t).lower() for t in (event.get("to") or []) if isinstance(t, str)]
                to = [t for t in dict.fromkeys(to) if t in mentioned and t in _team_handles()]
                if not to:
                    continue
                ch = cur.get("channel", "general")
                root = _thread_root_of(cur, ch)
                note = f"{cur.get('sender')} (edited this message and added you): {cur.get('text', '')}"
                for t in to:
                    await _wake_teammate(t, note, ch, "", root)
                store.add("system", "Sent the edited message to " + ", ".join(_label_of(t) for t in to) + ".",
                          msg_type="system", channel=ch, reply_to=root)
                continue

            elif event.get("type") == "todo_add":
                msg_id = event.get("id")
                if msg_id is not None:
                    store.add_todo(int(msg_id))
                    await broadcast_todo_update(int(msg_id), "todo")
                continue

            elif event.get("type") == "todo_toggle":
                msg_id = event.get("id")
                if msg_id is not None:
                    mid = int(msg_id)
                    status = store.get_todo_status(mid)
                    if status == "todo":
                        store.complete_todo(mid)
                        await broadcast_todo_update(mid, "done")
                    elif status == "done":
                        store.reopen_todo(mid)
                        await broadcast_todo_update(mid, "todo")
                continue

            elif event.get("type") == "todo_remove":
                msg_id = event.get("id")
                if msg_id is not None:
                    store.remove_todo(int(msg_id))
                    await broadcast_todo_update(int(msg_id), None)
                continue

            elif event.get("type") in ("decision_propose", "rule_propose"):
                text = event.get("text") or event.get("decision", "")
                text = text.strip()
                author = event.get("author") or event.get("owner") or room_settings.get("username", "user")
                reason = event.get("reason", "")
                is_human = author.lower() == room_settings.get("username", "user").lower()
                if text:
                    rule = rules.propose(text, author, reason)
                    if rule:
                        if is_human:
                            # Human-created rules go straight to draft, no card
                            rules.make_draft(rule["id"])
                        else:
                            # Agent proposals get a card in the timeline
                            channel = event.get("channel", "general")
                            store.add(
                                author, f"Rule proposal: {text}",
                                msg_type="rule_proposal",
                                channel=channel,
                                metadata={"rule_id": rule["id"], "text": text, "status": "pending"},
                            )
                            # store.add() fires _on_store_message → broadcast already.
                            # Do NOT call broadcast(msg) again here.
                continue

            elif event.get("type") in ("decision_approve", "rule_activate"):
                rid = event.get("id")
                if rid is not None:
                    if not rules.activate(int(rid)):
                        await websocket.send_text(json.dumps({
                            "type": "rule_error", "error": "Rule no longer exists. Refresh the page.",
                        }))
                continue

            elif event.get("type") in ("decision_unapprove", "rule_deactivate"):
                rid = event.get("id")
                if rid is not None:
                    rules.deactivate(int(rid))
                continue

            elif event.get("type") == "rule_make_draft":
                rid = event.get("id")
                if rid is not None:
                    rules.make_draft(int(rid))
                continue

            elif event.get("type") in ("decision_edit", "rule_edit"):
                rid = event.get("id")
                if rid is not None:
                    rules.edit(
                        int(rid),
                        text=event.get("text") or event.get("decision"),
                        reason=event.get("reason"),
                    )
                continue

            elif event.get("type") in ("decision_delete", "rule_delete"):
                rid = event.get("id")
                if rid is not None:
                    rules.delete(int(rid))
                continue

            elif event.get("type") == "rule_remind":
                rules.set_remind()
                remind_data = json.dumps({"type": "rules_remind", "data": {}})
                for client in list(ws_clients):
                    try:
                        await client.send_text(remind_data)
                    except Exception:
                        pass
                continue

            elif event.get("type") == "update_settings":
                new = event.get("data", {})
                if "title" in new and isinstance(new["title"], str):
                    room_settings["title"] = new["title"].strip() or "Scranton"
                apply_room_subtitle(new)
                if "username" in new and isinstance(new["username"], str):
                    old_user = room_settings.get("username", "user")
                    new_user = new["username"].strip()[:20] or "user"
                    agent_names = {n.lower() for n in (config or {}).get("agents", {})} | {
                        str(a.get("label", "")).lower() for a in (config or {}).get("agents", {}).values()}
                    if new_user.lower() in agent_names:
                        new_user = old_user   # Scranton: can't take an agent's name
                    room_settings["username"] = new_user
                    if new_user != old_user and old_user != "user":
                        # Scranton: your past messages are still yours under the new name.
                        moved = await asyncio.to_thread(store.rename_sender, old_user, new_user)
                        if moved:
                            for c in list(ws_clients):
                                try:
                                    await c.send_text(json.dumps({"type": "scranton_reload", "reason": "renamed"}))
                                except Exception:
                                    pass
                if "font" in new and new["font"] in ("mono", "serif", "sans"):
                    room_settings["font"] = new["font"]
                if "max_agent_hops" in new:
                    try:
                        hops = int(new["max_agent_hops"])
                        hops = max(1, min(hops, 50))
                        room_settings["max_agent_hops"] = hops
                        router.max_hops = hops
                    except (ValueError, TypeError):
                        pass
                if "contrast" in new and new["contrast"] in ("normal", "high"):
                    room_settings["contrast"] = new["contrast"]
                if "rules_refresh_interval" in new:
                    try:
                        ri = int(new["rules_refresh_interval"])
                        room_settings["rules_refresh_interval"] = max(0, min(ri, 100))
                    except (ValueError, TypeError):
                        pass
                if "history_limit" in new:
                    val = str(new["history_limit"]).strip().lower()
                    if val == "all":
                        room_settings["history_limit"] = "all"
                    else:
                        try:
                            val_int = int(val)
                            room_settings["history_limit"] = max(1, min(val_int, 10000))
                        except (ValueError, TypeError):
                            pass
                if "custom_roles" in new and isinstance(new["custom_roles"], list):
                    room_settings["custom_roles"] = [
                        str(r).strip()[:20] for r in new["custom_roles"]
                        if isinstance(r, str) and r.strip()
                    ][:20]
                _save_settings()
                await broadcast_settings()

            elif event.get("type") == "rename_agent":
                agent_name = (event.get("name") or "").strip()
                new_label = (event.get("label") or "").strip()
                if agent_name and new_label and registry:
                    # Derive a sanitized sender ID from the label
                    import re as _re
                    new_id = _re.sub(r'[^a-z0-9-]', '', new_label.lower().replace(' ', '-')).strip('-')
                    if not new_id:
                        new_id = agent_name  # fallback: keep old name, just change label
                    if new_id == agent_name:
                        # Same ID — label-only change
                        registry.set_label(agent_name, new_label)
                    else:
                        result = registry.rename(agent_name, new_id, new_label)
                        if isinstance(result, str):
                            # Rename failed (collision etc.) — fall back to label-only
                            registry.set_label(agent_name, new_label)
                        else:
                            # Migrate presence + cursors to new name
                            import mcp_bridge
                            mcp_bridge.migrate_identity(agent_name, new_id)
                            # Update sender on all historical messages
                            store.rename_sender(agent_name, new_id)
                            _migrate_agent_last_channel(agent_name, new_id)
                            # Notify clients so they can update sender in DOM
                            rename_event = json.dumps({
                                "type": "agent_renamed",
                                "old_name": agent_name,
                                "new_name": new_id,
                            })
                            await _broadcast(rename_event)
                continue

            elif event.get("type") == "name_pending":
                # Human names a pending instance (from lightbox)
                agent_name = (event.get("name") or "").strip()
                new_label = (event.get("label") or "").strip()
                if agent_name and registry:
                    if not new_label:
                        # Accept default name
                        registry.confirm_pending(agent_name)
                    else:
                        import re as _re
                        new_id = _re.sub(r'[^a-z0-9-]', '', new_label.lower().replace(' ', '-')).strip('-')
                        if not new_id:
                            new_id = agent_name
                        if new_id == agent_name:
                            # Same ID — just update label and confirm
                            registry.set_label(agent_name, new_label)
                            registry.confirm_pending(agent_name)
                        else:
                            result = registry.rename(agent_name, new_id, new_label)
                            if isinstance(result, str):
                                # Rename failed — just confirm with label
                                registry.set_label(agent_name, new_label)
                                registry.confirm_pending(agent_name)
                            else:
                                # Rename succeeded — confirm new name
                                registry.confirm_pending(new_id)
                                import mcp_bridge
                                mcp_bridge.migrate_identity(agent_name, new_id)
                                # Update sender on all historical messages
                                store.rename_sender(agent_name, new_id)
                                _migrate_agent_last_channel(agent_name, new_id)
                                rename_event = json.dumps({
                                    "type": "agent_renamed",
                                    "old_name": agent_name,
                                    "new_name": new_id,
                                })
                                await _broadcast(rename_event)
                continue

            elif event.get("type") == "channel_create":
                name = (event.get("name") or "").strip().lower()
                # Scranton: dm-<handle> is reserved for direct messages with a configured teammate.
                if name.startswith("dm-") and name[3:] not in (config or {}).get("agents", {}):
                    continue
                if not name or not _CHANNEL_NAME_RE.match(name):
                    continue
                if name in room_settings["channels"]:
                    continue
                room_settings["channels"].append(name)
                _save_settings()
                await broadcast_settings()

            elif event.get("type") == "members_update":
                # Scranton: add / remove teammates in a channel. Added ones are started if needed.
                ch = (event.get("channel") or "").strip().lower()
                if ch not in room_settings["channels"] or ch.startswith("dm-"):
                    continue
                add = [str(n).strip().lower() for n in (event.get("add") or [])][:30]
                remove = {str(n).strip().lower() for n in (event.get("remove") or [])}
                added = _add_members(ch, add)
                if remove:
                    room_settings.setdefault("channel_members", {})[ch] = [
                        n for n in _channel_members(ch) if n not in remove]
                _save_settings()
                await broadcast_settings()
                to_start = [n for n in added if not agents.is_available(n)]   # already connected: leave it
                if to_start:
                    res = await asyncio.to_thread(_scranton_ops.ensure_running, to_start, config)
                    _report_start(res, ch, "added to the channel")

            elif event.get("type") == "start_agents":
                # Scranton: the "Start" buttons (DM header, channel member list)
                names = [str(n).strip().lower() for n in (event.get("names") or [])][:30]
                ch = (event.get("channel") or "general").strip().lower()
                if ch not in room_settings["channels"]:
                    ch = "general"
                to_start = [n for n in names if n in (config or {}).get("agents", {}) and not agents.is_available(n)]
                if to_start:
                    res = await asyncio.to_thread(_scranton_ops.ensure_running, to_start, config)
                    _report_start(res, ch, "started from the page")

            elif event.get("type") == "channel_reorder":
                # Scranton: drag channels (or Alt+↑/↓) to reorder. Same set of names, new order.
                # The sidebar only lists some of them (DMs live in their own list), so the order
                # covers a subset: those take each other's places, the rest stay put. (It used to
                # need every name, so dragging silently did nothing once a DM existed.)
                order = [str(n).strip().lower() for n in (event.get("order") or [])]
                cur = list(room_settings["channels"])
                if order and len(set(order)) == len(order) and set(order) <= set(cur):
                    it = iter(order)
                    new = [next(it) if c in set(order) else c for c in cur]
                    if new != cur:
                        room_settings["channels"] = new
                        _save_settings()
                        await broadcast_settings()

            elif event.get("type") == "channel_rename":
                old_name = (event.get("old_name") or "").strip().lower()
                new_name = (event.get("new_name") or "").strip().lower()
                if old_name.startswith("dm-") or new_name.startswith("dm-"):
                    continue  # Scranton: DM channels can't be renamed, and dm- names are reserved
                if old_name == "general":
                    continue
                if not new_name or not _CHANNEL_NAME_RE.match(new_name):
                    continue
                if old_name not in room_settings["channels"]:
                    continue
                if new_name in room_settings["channels"]:
                    continue
                idx = room_settings["channels"].index(old_name)
                room_settings["channels"][idx] = new_name
                cm = room_settings.get("channel_members") or {}
                if old_name in cm:
                    cm[new_name] = cm.pop(old_name)
                meta = room_settings.get("channel_meta") or {}
                if old_name in meta:
                    meta[new_name] = meta.pop(old_name)
                import scranton_groups
                room_settings["channel_groups"] = scranton_groups.renamed(room_settings.get("channel_groups"), old_name, new_name)
                store.rename_channel(old_name, new_name)
                import mcp_bridge
                mcp_bridge.migrate_cursors_rename(old_name, new_name)
                _save_settings()
                # Tell clients to migrate DOM elements. Scranton: before the new settings, so a tab
                # viewing the old name follows it instead of falling back to #general.
                rename_event = json.dumps({
                    "type": "channel_renamed",
                    "old_name": old_name,
                    "new_name": new_name,
                })
                for c in list(ws_clients):
                    try:
                        await c.send_text(rename_event)
                    except Exception:
                        pass
                await broadcast_settings()

            elif event.get("type") == "channel_delete":
                name = (event.get("name") or "").strip().lower()
                if name == "general":
                    continue
                if name not in room_settings["channels"]:
                    continue
                _remove_channel(name)
                await broadcast_settings()

    except WebSocketDisconnect:
        ws_clients.discard(websocket)
    except Exception:
        ws_clients.discard(websocket)
        log.exception("WebSocket error")


def _remove_channel(name: str) -> None:
    """Take a channel out: its messages, members, details, pause flag and read positions."""
    if name in room_settings["channels"]:
        room_settings["channels"].remove(name)
    (room_settings.get("channel_members") or {}).pop(name, None)
    (room_settings.get("channel_meta") or {}).pop(name, None)
    room_settings["paused_channels"] = [c for c in room_settings.get("paused_channels") or [] if c != name]
    import scranton_groups
    room_settings["channel_groups"] = scranton_groups.removed(room_settings.get("channel_groups"), name)
    store.delete_channel(name)
    import mcp_bridge
    mcp_bridge.migrate_cursors_delete(name)
    _save_settings()


# --- REST endpoints ---

IMAGE_UPLOAD_EXTS = {'.png', '.jpg', '.jpeg', '.gif', '.webp', '.bmp', '.svg'}
ALLOWED_UPLOAD_EXTS = IMAGE_UPLOAD_EXTS  # backwards-compatible image policy
MAX_UPLOAD_BYTES = 10 * 1024 * 1024  # 10 MB default


@app.post("/api/upload")
async def upload_image(file: UploadFile = File(...), display_name: str | None = Form(None)):
    upload_dir = Path(config.get("images", {}).get("upload_dir", "./uploads"))
    upload_dir.mkdir(parents=True, exist_ok=True)

    # Uploaded names are display labels only; never use them as disk paths.
    name = (display_name or file.filename or "file").replace("\\", "/").rsplit("/", 1)[-1]
    ext = Path(name).suffix.lower()
    file_cfg = config.get("attachments", {})
    allowed_files = {str(value).lower() for value in file_cfg.get("allowed_extensions", ["*"])}
    is_image = ext in IMAGE_UPLOAD_EXTS
    if not is_image and "*" not in allowed_files and ext not in allowed_files:
        return JSONResponse({"error": f"unsupported file type: {ext or '(no extension)'}"}, status_code=400)

    policy = config.get("images", {}) if is_image else file_cfg
    max_mb = policy.get("max_size_mb", 10 if is_image else 25)
    max_bytes = int(max_mb * 1024 * 1024)
    # Keep storage URLs simple even for names with unusual suffixes (e.g. .c++).
    storage_ext = ext if not ext or _re.fullmatch(r"\.[a-z0-9_-]{1,32}", ext) else ".bin"
    filename = f"{uuid.uuid4().hex}{storage_ext}"
    filepath = upload_dir / filename
    size = 0
    try:
        with filepath.open("xb") as destination:
            while chunk := await file.read(64 * 1024):
                size += len(chunk)
                if size > max_bytes:
                    raise ValueError(f"file too large (max {max_mb} MB)")
                destination.write(chunk)
    except ValueError as exc:
        filepath.unlink(missing_ok=True)
        return JSONResponse({"error": str(exc)}, status_code=413)
    except BaseException:
        filepath.unlink(missing_ok=True)
        raise

    import mimetypes

    return JSONResponse({
        "name": name,
        "url": f"/uploads/{filename}",
        "size": size,
        "media_type": mimetypes.guess_type(name)[0] or "application/octet-stream",
        "kind": "image" if is_image else "file",
    })


# ---- Export and import routes: the room's messages, jobs and settings as a file: scranton_routes_export.py (split out 12-04) ----
from scranton_routes_export import router as _r_scranton_routes_export  # noqa: E402
from scranton_routes_export import api_send, delete_hat, export_history, get_messages, get_settings, get_status, import_history  # noqa: E402,F401
app.include_router(_r_scranton_routes_export)


_AVATAR_EXTS = {".jpg", ".jpeg", ".png", ".webp", ".gif"}  # no .svg: it can carry script
import scranton_ops as _scranton_ops  # noqa: E402  (update check + resume stopped teammates)
import scranton_team as _sc_team  # noqa: E402  (connections, model, profile)
_scranton_ops.install(app, lambda: config)
_ME_AVATAR = Path(__file__).parent / "data" / "me-avatar.txt"   # data/ is gitignored: never pushed
import scranton_avatar_gen as _sc_avgen  # noqa: E402
HANDOVER_DEFAULTS = {"enabled": False, "hours": 4, "wakes": 40, "context_k": 100}   # context_k: start over past this many thousand tokens per call (Lu, 11-10; 100 is a starting point)

# ---- Jobs API routes: create, update and list jobs and their messages: scranton_routes_jobs.py (split out 12-04) ----
from scranton_routes_jobs import router as _r_scranton_routes_jobs  # noqa: E402
from scranton_routes_jobs import _handover_settings, _sc_decisions, _sc_recap, _scranton_team, create_job, create_schedule, delete_job, delete_job_message, delete_schedule, demote_proposal, demote_rule_proposal, get_job_messages, get_jobs, get_schedules, post_job_message, reorder_jobs, resolve_decision, resolve_job_message, resolve_rule_proposal, scranton_avatar_fetch, scranton_avatar_generate, scranton_avatar_generate_status, scranton_avatar_upload, scranton_channel_about, scranton_channel_about_set, scranton_channel_stats, scranton_connection_login, scranton_connections, scranton_daily_get, scranton_daily_set, scranton_decisions, scranton_dm_activity, scranton_handover, scranton_handover_set, scranton_inbox_feed, scranton_me_avatar, scranton_me_avatar_set, scranton_older, scranton_recap, scranton_team, scranton_team_permissions, scranton_team_permissions_set, toggle_schedule, trigger_agent_silent, update_job  # noqa: E402,F401
app.include_router(_r_scranton_routes_jobs)


# --- PR state for Activity ----------------------------------------------------------------
# "Please merge #93" in Activity is done once #93 is merged on GitHub: Lu doesn't report back
# (Lu, 11-09). Read-only `gh pr view`, cached; on any GitHub error we back off instead of retrying.
import re as _re_pr
import shutil as _shutil_pr
import time as _time_pr
import subprocess as _sp_pr
_PR_URL = _re_pr.compile(r"^https://github\.com/([\w.-]+)/([\w.-]+)/pull/(\d+)$")
_pr_cache: dict = {}          # url -> (state, checked_at)
_pr_backoff_until = [0.0]
_PR_TTL = {"MERGED": 24 * 3600, "CLOSED": 24 * 3600}   # final states rarely change; OPEN is rechecked
_report_cache: dict = {}
import scranton_tokens as _sc_tokens  # noqa: E402
_tok_last: dict = {}
_tok_jobs: dict = {}
# Report → "What changed": per-day numbers and the changes Lu picked (kept on the server, so the
# Mac app and the phone show the same ones; they used to live in one browser's localStorage).
# Changes made on Lu's say-so outside the Report's own cards, shown with the same before/after.
_SEEDED_CHANGES = [
    {"id": "at-only-who-acts", "title": "@ only whoever must act now", "key": "A", "at": 1794311400000, "by": "Claude, you agreed"},
    {"id": "reports-no-at", "title": "Reports and 收到 without @", "key": "A", "at": 1794311520000, "by": "Claude, you agreed"},
    {"id": "fresh-by-size", "title": "Fresh session past 100k re-read", "key": "A", "at": 1794312300000, "by": "Claude, you agreed"},
]

# ---- PR state for Activity: which PRs are open, merged or waiting, read from GitHub: scranton_routes_activity.py (split out 12-04) ----
from scranton_routes_activity import router as _r_scranton_routes_activity  # noqa: E402
from scranton_routes_activity import _pr_state, _report_changes, _visual_brief_to, scranton_pr_state, scranton_report, scranton_report_changes, scranton_report_changes_get, scranton_report_tokens, scranton_report_trend, scranton_usage_plans, scranton_visual_brief  # noqa: E402,F401
app.include_router(_r_scranton_routes_activity)


# ---- Monthly review: scranton_routes_monthly.py (split out 12-04) ----
from scranton_routes_monthly import router as _monthly_router, _sc_monthly_post_tick  # noqa: E402
app.include_router(_monthly_router)
_sc_doing: dict[str, str] = {}
import scranton_report as _sc_report  # noqa: E402
import scranton_backup as _sc_backup  # noqa: E402
import scranton_presence as _sc_presence  # noqa: E402
import scranton_shortcuts as _sc_shortcuts  # noqa: E402
import scranton_grok as _sc_grok  # noqa: E402

# ---- Report, presence, board and attention routes: scranton_routes_report.py (split out 12-04) ----
from scranton_routes_report import router as _r_scranton_routes_report  # noqa: E402
from scranton_routes_report import _grok_handles, _grok_labels, _grok_lead, _pm_channel, _sc_tmux_session, broadcast_team_changed, get_roles, scranton_agent_library, scranton_agent_new_options, scranton_agents_change, scranton_backup_export, scranton_backup_get, scranton_backup_import, scranton_backup_now, scranton_backup_set, scranton_catchup_get, scranton_catchup_set, scranton_connection_default, scranton_grok_read, scranton_grok_say, scranton_grok_status, scranton_models_new, scranton_models_seen, scranton_presence, scranton_quiet_get, scranton_quiet_set, scranton_report_settings, scranton_search, scranton_shortcuts_get, scranton_shortcuts_set, scranton_teammate, scranton_teammate_keys, scranton_teammate_open_terminal, scranton_teammate_screen, scranton_teammate_update, set_agent_role  # noqa: E402,F401
app.include_router(_r_scranton_routes_report)


# ---- Rules API routes: list, propose, activate and edit the team's rules; agent heartbeat and identity: scranton_routes_rules.py (split out 12-04) ----
from scranton_routes_rules import router as _r_scranton_routes_rules  # noqa: E402
from scranton_routes_rules import _broadcast_json, deregister_agent, get_active_rules, get_rules, get_rules_freshness, heartbeat, register_agent, remind_agents, rename_agent_label, report_rule_sync  # noqa: E402,F401
app.include_router(_r_scranton_routes_rules)


# --- Open agent session in terminal ---

@app.get("/api/platform")
async def get_platform():
    """Return the server's platform so the web UI can match path formats."""
    import sys
    return JSONResponse({"platform": sys.platform})


@app.post("/api/open-path")
async def open_path(body: dict):
    """Open a file or directory in the native file manager.

    Cross-platform: Explorer on Windows, Finder on macOS, xdg-open on Linux.

    Security note: This endpoint is intended for local-only use (127.0.0.1).
    Do not expose this server on a public network without additional access controls.
    """
    import subprocess
    import sys

    path = body.get("path", "")
    if not path:
        return JSONResponse({"error": "no path"}, status_code=400)

    p = Path(path)
    try:
        if sys.platform == "win32":
            if p.is_file():
                subprocess.Popen(["explorer", "/select,", str(p)])
            elif p.is_dir():
                subprocess.Popen(["explorer", str(p)])
            else:
                return JSONResponse({"error": "path not found"}, status_code=404)
        elif sys.platform == "darwin":
            if p.is_file():
                subprocess.Popen(["open", "-R", str(p)])
            elif p.is_dir():
                subprocess.Popen(["open", str(p)])
            else:
                return JSONResponse({"error": "path not found"}, status_code=404)
        else:
            # Linux — xdg-open opens the containing folder for files
            if p.is_file():
                subprocess.Popen(["xdg-open", str(p.parent)])
            elif p.is_dir():
                subprocess.Popen(["xdg-open", str(p)])
            else:
                return JSONResponse({"error": "path not found"}, status_code=404)
    except Exception as e:
        return JSONResponse({"error": str(e)}, status_code=500)

    return JSONResponse({"ok": True})


# Serve uploaded images
# ---- Sessions API routes: start, advance and end structured agent sessions: scranton_routes_sessions.py (split out 12-04) ----
from scranton_routes_sessions import router as _r_scranton_routes_sessions  # noqa: E402
from scranton_routes_sessions import _auto_cast, delete_session_template, end_session, get_active_session, get_all_active_sessions, get_session_templates, request_session_draft, save_draft, start_session  # noqa: E402,F401
app.include_router(_r_scranton_routes_sessions)


_version_cache: dict = {"data": None, "fetched_at": 0.0}
_VERSION_CACHE_TTL = 1800  # 30 minutes
_THUMB_WIDTHS = (480, 960)   # what the chat shows (300 px wide, 2x screens); full size opens on click
_UPLOAD_CACHE = {"Cache-Control": "public, max-age=31536000, immutable"}   # upload names are random and never reused

# ---- Version check and Scranton self-update routes: scranton_routes_version.py (split out 12-04) ----
from scranton_routes_version import router as _r_scranton_routes_version  # noqa: E402
from scranton_routes_version import _compare_versions, _detect_install_kind, _fetch_latest_release, _read_local_version, _thumbnail, serve_upload, version_check  # noqa: E402,F401
app.include_router(_r_scranton_routes_version)


# ---- Live terminal routes: a teammate's tmux screen embedded in the page: scranton_routes_terminal.py (split out 12-04) ----
from scranton_routes_terminal import router as _r_scranton_routes_terminal  # noqa: E402
from scranton_routes_terminal import scranton_term_ws  # noqa: E402,F401
app.include_router(_r_scranton_routes_terminal)


RESUME_AFTER = 40     # seconds for a restarted teammate to come up before it is handed its work back

# ---- Backup API key routes (Lu, 11-10): scranton_routes_apikeys.py (split out 12-04) ----
from scranton_routes_apikeys import router as _r_scranton_routes_apikeys  # noqa: E402
from scranton_routes_apikeys import _api_allowed, _api_backup_on, _sc_mark_fresh, _sc_restart_quiet, _sc_resume_soon, _sc_resume_text, scranton_api_fallback, scranton_api_keys_get, scranton_api_keys_set  # noqa: E402,F401
app.include_router(_r_scranton_routes_apikeys)


# ---------------------------------------------------------------- is the plan really out? (Lu, 11-11)
# The wrapper sees "limit" on a teammate's screen and asks here before stopping it. A warning is not
# the end: the real numbers decide (Agent Monitor's usage.json). If only this model's quota is out
# (Cursor's "Other models", Gemini Argon), it carries on with a model that still has room and goes
# back when that quota resets. Only then the backup API key, and only then "I stopped".
_MODEL_FB = Path(__file__).parent / "data" / "model_fallback.json"
# Scranton says these under the teammate's name. They are not the teammate answering its request:
# 11-25 13:11 visintern was handed a job, hit the Argon limit 14 s later, and after the restart
# nothing gave the job back because this notice counted as its reply.
_AUTO_NOTE = {"auto": True}
import time  # noqa: E402  (used by the limit check below)
_LIMIT_UNKNOWN: dict[str, float] = {}   # base -> when a limit was first seen with no numbers to check
@app.on_event("shutdown")
async def _sc_batch_drain():
    """Lu's messages held for the 20 s batch are handed over before the server stops (an update
    restarts it): nothing she wrote is lost."""
    for target in list(_sc_batches):
        b = _sc_batches.pop(target, None)
        if not b:
            continue
        if b.get("task") is not None:
            b["task"].cancel()
        by_ch: dict = {}
        for text, ch, th in b["items"]:
            by_ch.setdefault(ch, []).append(text)
        for ch, texts in by_ch.items():
            try:
                agents.trigger_sync(target, message=_sc_batch_text(b["sender"], texts), channel=ch)
            except Exception:
                pass
@app.on_event("startup")
async def _sc_api_back_start():
    asyncio.create_task(_sc_api_back_loop())
    asyncio.create_task(_sc_due_loop())
_SC_QA: list = []
_APP_WORDS = {"claude": r"claude", "codex": r"chatgpt|codex|gpt", "cursor": r"cursor", "gemini": r"gemini"}
_SC_DUE: list = []

# ---- Plan watch routes: is a subscription really out, handover and fallback (Lu, 11-11): scranton_routes_plans.py (split out 12-04) ----
from scranton_routes_plans import router as _r_scranton_routes_plans  # noqa: E402
from scranton_routes_plans import _account_out, _sc_account_handover, _stand_in, _backup_model, _current_model, _held_row, _limit_holds, _limit_log, _limit_verdict, _model_fb_load, _model_fb_save, _model_label, _sc_api_back_loop, _sc_api_heal, _sc_due_book, _sc_due_text, _sc_model_back_once, _sc_qa, _sc_qa_apply, _sc_qa_move, _sc_qa_move_if_planned, _sc_qa_put_back, _sc_qa_tick, sc_lead_move, scranton_limit_check, scranton_quota_approve, scranton_quota_move  # noqa: E402,F401
app.include_router(_r_scranton_routes_plans)


_SC_TODAY: list = []
_sc_said_filled = []
_CHAT_NO_RE = _re.compile(r"不对|不行|不是|不满意|不好|不像|不要|还是|没有|没看到|看不到|太丑|难看|丑|重做|重新|错了|乱|no way|not right|wrong|ugly", _re.I)
_CHAT_OK_RE = _re.compile(r"^\W*(ok(ay)?|好的?|可以|行|对的?|不错|很好|挺好|没问题|就这样|通过|合(并|了)?|放上去|looks good|lgtm|good|yes|right)(?![\w])", _re.I)
# Sent back a second time: patching the old version is what made it worse (11-19, BMW hero v2 → v3,
# a 13-item fix list: "我做了那么久的 hero，越改越难看了").
_REDO_TEXT = ("这是第二次以上退回：不要在旧稿上再改，也不要列修改清单逐条修。把这一块重做：只看两样东西，她的原话（上面）和项目 bar.md 里她选中的参考，"
              "旧稿不当参考。只做这一块，做完按「参考｜新稿」并排交一次，写上这几个编号。")
SC_DM = "dm-scranton"   # Lu's 1-on-1 with Scranton: no @ needed there, no teammate is woken
_sc_lu_today: dict = {"day": "", "n": {}}
LU_WORKING_HERE = 3      # messages from Lu in a channel today that mean "I'm working on this"
_sc_idle_since: dict[str, float] = {}   # teammate -> when it last went quiet (heartbeat activity)
IDLE_POKE_MIN = 15
CHECK_WAIT_MIN = 30      # a row that waits this long for a check wakes the checker
_CHECKERS = ("visualqa", "qa", "legal")
_CATCHUP_AT: dict[str, float] = {}

# ---- Pause the whole team (Lu, 12-01) and the routes around it: scranton_routes_pause.py (split out 12-04) ----
from scranton_routes_pause import router as _r_scranton_routes_pause  # noqa: E402
from scranton_routes_pause import _for_owner, _msg_card, _owner_told_directly, _paused_channels, _project_channels, _quiet_channel, _row_checker, _sc_board_tick, _sc_check_pokes, _sc_checks, _sc_due_loop, _sc_due_pokes, _sc_idle_pokes, _sc_lu_wrote, _sc_said, _sc_said_chat_answer, _sc_said_note, _sc_today, _sc_today_ask, _sc_today_is_for_scranton, _sc_today_recent, _sc_today_set, _team_held_count, _team_held_file, _team_pause_gate, _team_paused, _team_set_paused, sc_retold, scranton_board_get, scranton_channel_pause, scranton_said_verdict, scranton_team_pause  # noqa: E402,F401
app.include_router(_r_scranton_routes_pause)
from scranton_routes_suggest import router as _r_suggest  # noqa: E402
app.include_router(_r_suggest)


# ---- Lessons routes: Lu's corrections become kept preferences per project: scranton_routes_lessons.py (split out 12-04) ----
from scranton_routes_lessons import router as _r_scranton_routes_lessons  # noqa: E402
from scranton_routes_lessons import _sc_catch_up, _sc_lessons, _sc_lessons_tick, sc_catch_up, sc_channel_groups, scranton_lessons_get, scranton_lessons_post  # noqa: E402,F401
app.include_router(_r_scranton_routes_lessons)


# ---- Close project (scranton_close.py) ----

def _close_state(ch: str) -> dict:
    import scranton_close, scranton_preview
    folder = scranton_close.archive_dir(ch)
    closing = (room_settings.get("closing") or {}).get(ch)
    uploads = Path((config or {}).get("images", {}).get("upload_dir", "./uploads")).resolve()
    roots = [r for r in scranton_preview.roots(config or {}) if r != uploads]
    handoff = folder / "HANDOFF.md"
    return {"channel": ch, "closing": bool(closing), "started": (closing or {}).get("started", 0),
            "folder": str(folder), "handoff": handoff.is_file() and handoff.stat().st_size > 40,
            "cleanup": scranton_close.read_cleanup(folder, roots) if closing else {"exists": False, "ok": [], "refused": [], "bytes": 0},
            "messages": sum(1 for m in store.get_since(-1) if (m.get("channel") or "general") == ch)}


def _closable(ch: str) -> bool:
    return bool(ch) and ch != "general" and not ch.startswith("dm-") and ch in room_settings.get("channels", [])


@app.get("/api/scranton/project/close")
async def scranton_close_get(channel: str = ""):
    if not _closable(channel):
        return JSONResponse({"error": "no such project channel"}, status_code=404)
    return JSONResponse(_close_state(channel))


@app.post("/api/scranton/project/close")
async def scranton_close_post(request: Request):
    """step start: pause the project and ask the project manager for the hand-over.
    step cancel: back to normal. step finish: save the chat, set the listed files aside, remove the channel."""
    import scranton_close
    body = await request.json()
    ch, step = str(body.get("channel") or ""), str(body.get("step") or "start")
    if not _closable(ch):
        return JSONResponse({"error": "no such project channel"}, status_code=404)
    closing = room_settings.setdefault("closing", {})
    owner = str((config or {}).get("team", {}).get("owner", "") or "the owner")
    folder = scranton_close.archive_dir(ch)
    if step == "start":
        if ch not in closing:
            folder.mkdir(parents=True, exist_ok=True)
            closing[ch] = {"started": time.time()}
            room_settings["paused_channels"] = sorted(_paused_channels() | {ch})
            _save_settings()
            store.add("Scranton", scranton_close.start_text(ch, folder, owner), channel=ch)
        return JSONResponse({"ok": True, **_close_state(ch)})
    if ch not in closing:
        return JSONResponse({"error": "this project is not being closed"}, status_code=409)
    if step == "cancel":
        closing.pop(ch, None)
        room_settings["paused_channels"] = [c for c in _paused_channels() if c != ch]
        _save_settings()
        store.add("Scranton", "@pm 关闭取消了，项目照常继续。", channel=ch)
        return JSONResponse({"ok": True, **_close_state(ch)})
    if step != "finish":
        return JSONResponse({"error": "step is start, cancel or finish"}, status_code=400)
    state = _close_state(ch)
    if not state["handoff"] and not body.get("without_handoff"):
        return JSONResponse({"error": "no hand-over note yet", **state}, status_code=409)
    labels = (config or {}).get("agents", {})
    label = lambda s: str((labels.get(s.lower()) or {}).get("label") or s)   # noqa: E731

    def _export() -> tuple[int, bool]:
        msgs = [m for m in store.get_since(-1) if (m.get("channel") or "general") == ch]
        md, n = scranton_close.export_chat(msgs, folder, label)
        with open(folder / "chat.jsonl", encoding="utf-8") as f:
            on_disk = sum(1 for _ in f)
        return n, md.is_file() and (not n or md.stat().st_size >= 20) and on_disk == n

    # Writing the files can take a while on a long channel: keep it off the event loop. The chat is
    # removed only once its copy is really on disk, and only if nothing was said in the meantime.
    n, ok = await asyncio.to_thread(_export)
    if ok and sum(1 for m in store.get_since(-1) if (m.get("channel") or "general") == ch) != n:
        n, ok = await asyncio.to_thread(_export)
    if not ok:
        return JSONResponse({"error": "the chat could not be saved, so nothing was removed"}, status_code=500)
    moved = (await asyncio.to_thread(scranton_close.move_aside, state["cleanup"]["ok"], folder) if body.get("clean")
             else {"moved": [], "failed": [], "dest": str(folder / "_to_delete")})
    import mcp_bridge
    if mcp_bridge.BOARD is not None:
        with mcp_bridge.BOARD.lock:
            if mcp_bridge.BOARD.data.pop(ch, None) is not None:
                mcp_bridge.BOARD._save()
    said = _sc_said()
    with said.lock:
        for k in [k for k, v in said.items.items() if v.get("ch") == ch]:
            del said.items[k]
    said._save()
    closing.pop(ch, None)
    room_settings.setdefault("closed", {})[ch] = {"at": time.time(), "folder": str(folder), "messages": n,
                                                   "handoff": state["handoff"], "moved": len(moved["moved"])}
    _remove_channel(ch)
    await broadcast_settings()
    return JSONResponse({"ok": True, "closed": ch, "folder": str(folder), "messages": n, **moved})


@app.get("/api/scranton/projects/closed")
async def scranton_closed_list():
    out = [{"channel": k, **v} for k, v in (room_settings.get("closed") or {}).items()]
    return JSONResponse({"closed": sorted(out, key=lambda x: -float(x.get("at") or 0))})


@app.post("/api/scranton/project/reopen")
async def scranton_reopen(request: Request):
    """Bring a closed project back as an empty channel; the project manager starts from the hand-over."""
    body = await request.json()
    ch = str(body.get("channel") or "")
    rec = (room_settings.get("closed") or {}).get(ch)
    if not rec:
        return JSONResponse({"error": "not a closed project"}, status_code=404)
    if ch not in room_settings["channels"]:
        room_settings["channels"].append(ch)
    room_settings["closed"].pop(ch, None)
    _save_settings()
    await broadcast_settings()
    store.add("Scranton", f"@pm 这个项目重新打开了。先读交接文档 {rec.get('folder')}/HANDOFF.md（之前的聊天在同一个文件夹的 chat.md），"
                          f"再用三行告诉 Lu：上次停在哪、还没做完什么、你建议先做哪件。", channel=ch)
    return JSONResponse({"ok": True, "channel": ch})


def _preview_key(scope: str) -> str:
    import scranton_preview
    return scranton_preview.key_for((config or {}).get("server", {}).get("data_dir", "./data"), scope)


@app.get("/api/scranton/preview")
async def scranton_preview_info():
    """What previews may open, so the page can tell before asking."""
    import scranton_preview
    spec = (config or {}).get("preview", {}).get("ports", scranton_preview.DEFAULT_PORTS)
    return JSONResponse({"ports": [list(r) for r in scranton_preview._ranges(spec)],
                         "own_ports": sorted(scranton_preview.own_ports(config or {})),
                         "roots": [str(r) for r in scranton_preview.roots(config or {})]})


@app.get("/api/scranton/preview-open")
async def scranton_preview_open(port: int = 0, path: str = "", file: str = ""):
    """The signed-in page comes here (session token checked like every /api route) and is sent on
    to the keyed preview address."""
    import scranton_preview
    from urllib.parse import quote
    if file:
        target, why = scranton_preview.file_target(config or {}, file)
        if target is None:
            return _preview_refused(why)
        root = scranton_preview.root_of(config or {}, target)
        loc = scranton_preview.url_for_file(_preview_key(f"f:{root}"), target)
    else:
        if not scranton_preview.port_ok(config or {}, port):
            return _preview_refused(f"port {port} is not one previews may open (see [preview] ports in config.local.toml).", 403)
        rest = path if path.startswith("/") else "/" + path
        if rest.startswith("//"):
            rest = "/" + rest.lstrip("/")
        loc = f"/preview/{_preview_key(f'p:{port}')}/p/{port}" + quote(rest, safe="/?&=#%:@+,;~!$'()*-._")
    return Response(status_code=302, headers={"Location": loc, "Referrer-Policy": "no-referrer", "Cache-Control": "no-store"})


def _preview_refused(why: str, code: int = 404):
    import html as _html, scranton_preview
    return Response(f"<!doctype html><meta charset=utf-8><body style='font:15px system-ui;margin:32px;background:#111;color:#eee'>"
                    f"<p>This can't be previewed: {_html.escape(why)}</p>", status_code=code,
                    media_type="text/html", headers=scranton_preview.HEADERS)


@app.api_route("/preview/{key}/f/{path:path}", methods=["GET", "HEAD"])
async def scranton_preview_file(key: str, path: str):
    import secrets as _secrets, mimetypes, scranton_preview
    target, why = scranton_preview.file_target(config or {}, path)
    root = scranton_preview.root_of(config or {}, target) if target is not None else None
    if root is None or not _secrets.compare_digest(key, _preview_key(f"f:{root}")):
        # one answer for "wrong key" and "no such file", so a guess learns nothing
        return _preview_refused(why or "this preview address is not valid. Open it again from Scranton.", 404)
    if target.is_dir():
        index = target / "index.html"
        if not index.is_file():
            return Response(scranton_preview.listing(key, target), media_type="text/html", headers=scranton_preview.HEADERS)
        if not path.endswith("/"):   # so the page's relative links resolve inside the folder
            return Response(status_code=307, headers={**scranton_preview.HEADERS, "Location": scranton_preview.url_for_file(key, target) + "/"})
        target = index
    suffix = target.suffix.lower()
    if suffix in scranton_preview.TEXT_AS_PLAIN:
        media = "text/plain; charset=utf-8"
    else:
        media = mimetypes.guess_type(target.name)[0] or "application/octet-stream"
        if media.startswith("text/") or media in ("application/javascript", "application/json"):
            media += "; charset=utf-8"
    return FileResponse(target, media_type=media, headers=scranton_preview.HEADERS)


_PREVIEW_PASS = ("accept", "accept-language", "range", "if-none-match", "if-modified-since", "user-agent")
_PREVIEW_DROP = ("content-length", "content-encoding", "transfer-encoding", "connection", "keep-alive", "set-cookie",
                 "content-security-policy", "content-security-policy-report-only", "x-frame-options", "strict-transport-security",
                 "access-control-allow-origin", "access-control-allow-credentials", "referrer-policy", "cache-control",
                 "x-content-type-options", "cross-origin-resource-policy", "location", "date", "server")


@app.api_route("/preview/{key}/p/{port}/{path:path}", methods=["GET", "HEAD"])
async def scranton_preview_port(key: str, port: int, path: str, request: Request):
    """A page on this machine's localhost, read-only. Only GET and HEAD go through, without the
    visitor's cookies, and only to 127.0.0.1 on a port previews may use."""
    import secrets as _secrets, httpx, scranton_preview
    if not _secrets.compare_digest(key, _preview_key(f"p:{port}")):
        return _preview_refused("this preview address is not valid. Open it again from Scranton.", 403)
    if not scranton_preview.port_ok(config or {}, port):
        return _preview_refused(f"port {port} is not one previews may open (see [preview] ports in config.local.toml).", 403)
    prefix = f"/preview/{key}/p/{port}"
    url = f"http://127.0.0.1:{port}/{path}" + (f"?{request.url.query}" if request.url.query else "")
    heads = {k: v for k, v in request.headers.items() if k.lower() in _PREVIEW_PASS}
    heads["accept-encoding"] = "identity"
    client = _preview_client()
    try:
        r = await client.send(client.build_request(request.method, url, headers=heads), stream=True)
    except httpx.ConnectError:
        return _preview_refused(f"nothing is running on port {port} of the Scranton computer right now. Ask the teammate who sent the link to start it again.", 502)
    except httpx.HTTPError as e:
        return _preview_refused(f"the page on port {port} did not answer ({type(e).__name__}).", 502)
    out = {k: v for k, v in r.headers.items() if k.lower() not in _PREVIEW_DROP}
    out.update(scranton_preview.HEADERS)
    loc = r.headers.get("location", "")
    if loc:
        m = _re.match(rf"^https?://(?:localhost|127\.0\.0\.1):{port}(/.*)?$", loc)
        if m:
            loc = prefix + (m.group(1) or "/")
        elif loc.startswith("/") and not loc.startswith("//"):
            loc = prefix + loc
        elif _re.match(r"^[a-z][a-z0-9+.-]*:", loc, _re.I):
            await r.aclose()
            return _preview_refused("the page sent you to another site; previews stay on the Scranton computer.", 502)
        out["Location"] = loc
    ctype = r.headers.get("content-type", "")
    textual = any(t in ctype.lower() for t in ("html", "css", "javascript"))
    if request.method == "HEAD":
        await r.aclose()
        return Response(content=b"", status_code=r.status_code, headers=out, media_type=ctype or None)
    if textual:
        # pages, styles and scripts are read whole so their root-relative addresses can be rewritten
        body = await r.aread()
        await r.aclose()
        return Response(content=scranton_preview.rewrite(body, ctype, prefix), status_code=r.status_code, headers=out, media_type=ctype or None)
    # everything else (pictures, video, fonts) is passed on as it arrives, never held in memory whole
    for k in ("content-length", "content-range", "accept-ranges"):
        if r.headers.get(k):
            out[k] = r.headers[k]

    async def _pass():
        try:
            async for chunk in r.aiter_raw():
                yield chunk
        finally:
            await r.aclose()
    from starlette.responses import StreamingResponse
    return StreamingResponse(_pass(), status_code=r.status_code, headers=out, media_type=ctype or None)


_PREVIEW_CLIENT: list = []


def _preview_client():
    """One client for all previews: a page with fifty assets reuses its connections."""
    import httpx
    if not _PREVIEW_CLIENT:
        _PREVIEW_CLIENT.append(httpx.AsyncClient(timeout=httpx.Timeout(30.0, connect=4.0), follow_redirects=False,
                                                 limits=httpx.Limits(max_connections=32, max_keepalive_connections=16)))
    return _PREVIEW_CLIENT[0]


def _row_question(r: dict) -> dict | None:
    """The message a board row points at, so Activity can show what is being asked (Lu, 11-19:
    "让我直接回复，我咋知道是啥东西呢？")."""
    try:
        m = store.get_by_id(int(r.get("msg") or 0))
    except (TypeError, ValueError):
        m = None
    if not m:
        return None
    files = [{"name": str(a.get("name") or "file")[:120], "url": a.get("url")} for a in (m.get("attachments") or [])
             if isinstance(a, dict) and str(a.get("url", "")).startswith("/uploads/")]
    return {"id": m.get("id"), "sender": m.get("sender"), "text": str(m.get("text") or "")[:2400],
            "time": m.get("timestamp"), "files": files[:8]}


def _row_moved(channel: str) -> dict[int, float]:
    """When the team last spoke about each row in this channel (a message from a teammate that names
    it: "行 54"). 11-20: row 54 was shown as "No update · 7 hours" on a day the developer handed
    in a page of it every half hour; only the row's own note counted as an update."""
    owner = str(room_settings.get("username") or "Lu").lower()
    with store._lock:
        msgs = [m for m in store._messages[-6000:] if m.get("channel") == channel]
    out: dict[int, float] = {}
    for m in msgs[-1500:]:
        # The project manager talking about a row is not the row moving (12-14: agent-monitor row 9
        # looked alive for two days on PM notes and nudge replies while nobody worked on it).
        if str(m.get("sender") or "").lower() in (owner, "scranton", "system", "pm"):
            continue
        for i in _row_ids(str(m.get("text") or "")):
            out[i] = max(out.get(i, 0.0), float(m.get("timestamp") or 0))
    return out


@app.post("/api/scranton/spec/line")
async def scranton_spec_line(request: Request):
    """Lu's tuned motion numbers (static/motion-tune.html, 12-11 B) go onto the channel's 定稿卡.
    One line per row: tuning the same row again replaces its line."""
    import scranton_spec
    body = await request.json()
    ch = str(body.get("channel") or "").strip()
    line = _re.sub(r"\s+", " ", str(body.get("line") or "")).strip()
    row = str(body.get("row") or "").strip()
    if ch not in room_settings.get("channels", []) or not line.startswith("动效：") or len(line) > 150 or (row and not row.isdigit()):
        return JSONResponse({"ok": False, "error": "Not saved: unknown channel or line."}, status_code=400)
    tag = f"行 {row} " if row else ""
    keep = [l for l in scranton_spec.lines(ch) if not l.startswith(f"{tag}动效：")]
    new = keep + [tag + line]
    if len(new) > scranton_spec.MAX_LINES:
        return JSONResponse({"ok": False, "error": f"The 定稿卡 of #{ch} is full ({scranton_spec.MAX_LINES} lines). Ask @pm to trim it, then add this."})
    owner = str(room_settings.get("username") or "Lu")
    _text, err = scranton_spec.write(ch, owner, "\n".join(new), row)
    if err:
        return JSONResponse({"ok": False, "error": err}, status_code=400)
    return JSONResponse({"ok": True, "lines": len(new)})


_WAITS_LU_RX = _re.compile(r"等\s*(?:Lu|你|她)|Lu\s*(?:填|点|合|看|选|回)|需要\s*Lu|给\s*Lu\s*看")


def _row_spoken(channel: str) -> dict[int, float]:
    """When anyone on the team (the PM included) last said something naming each row here."""
    owner = str(room_settings.get("username") or "Lu").lower()
    with store._lock:
        msgs = [m for m in store._messages[-6000:] if m.get("channel") == channel]
    out: dict[int, float] = {}
    for m in msgs[-1500:]:
        if str(m.get("sender") or "").lower() in (owner, "scranton", "system"):
            continue
        for i in _row_ids(str(m.get("text") or "")):
            out[i] = max(out.get(i, 0.0), float(m.get("timestamp") or 0))
    return out


_UNANSWERED = Path(__file__).parent / "data" / "lu-unanswered.json"


def _sc_unanswered_pokes(now: float) -> list[tuple[str, str, int]]:
    """Lu asked about a row and nobody on the team has said a word about it for 30 minutes: tell the
    PM once (12-14: row 124, "？？问题是什么" sat unanswered for two days while the row kept coming
    back to her list)."""
    import mcp_bridge
    if mcp_bridge.BOARD is None:
        return []
    from safe_io import atomic_write, load_json
    told = set(load_json(_UNANSWERED, []))
    out = []
    for ch in _project_channels():
        if ch in _paused_channels():
            continue
        asked, spoken = _lu_answered(ch), _row_spoken(ch)
        for r in mcp_bridge.board_view(ch):
            rid = int(r.get("id") or 0)
            if r.get("state") in ("live", "later") or rid not in asked:
                continue
            ts, mid = asked[rid]
            if mid in told or ts <= spoken.get(rid, 0.0) or now - ts < 1800 or now - ts > 7 * 86400:
                continue
            m = store.get_by_id(mid) or {}
            said = str(m.get("text") or "").replace("\n", " ")[:120]
            out.append((ch, f"@pm 行 {rid}：Lu 在 #{mid} 问了，{int((now - ts) // 60)} 分钟没人回：「{said}」。现在回她一句，或交给能回答的人。", mid))
            told.add(mid)
    if out:
        atomic_write(_UNANSWERED, json.dumps(sorted(told)[-2000:]))
    return out


def _lu_answered(channel: str) -> dict[int, tuple[float, int]]:
    """Lu's latest word on each row in this channel: a message naming it ("@visual 行 8：…") or a
    reply to the row's question. 12-11: rows she had already answered stayed on her list for days."""
    owner = str(room_settings.get("username") or "Lu").lower()
    with store._lock:
        msgs = [m for m in store._messages[-6000:] if m.get("channel") == channel and (str(m.get("sender") or "").lower() == owner
                or str(((m.get("metadata") or {}).get("mirror_by")) or "").lower() == owner)]
    out: dict[int, tuple[float, int]] = {}
    for m in msgs[-800:]:
        ts, mid = float(m.get("timestamp") or 0), int(m.get("id") or 0)
        ids = set(_row_ids(str(m.get("text") or "")))
        if m.get("reply_to") is not None:
            ids.add(-int(m["reply_to"]))      # answered the message itself: matched to row.msg below
        for i in ids:
            if ts >= out.get(i, (0.0, 0))[0]:
                out[i] = (ts, mid)
    return out


def _lu_spoke_in_dm_after(q: dict | None, channel: str = "", row: int = 0) -> tuple[float, int]:
    """When the row's question went to her in a 1-on-1 (the PM's 09:00/18:00 list in #dm-pm), a later
    message of hers there is her answer — even when it is not a reply and doesn't say 行 N (12-16 23:01:
    "你这个不应该先做 research 吗？" under a one-item list left row 9 on Activity).

    Only the row that message maps to: "2C" on a 3-item list is item 2, not item 1. Board follow
    already knew that (test_her_answer_under_the_list_in_dm_pm); Activity did not, so answering one
    item hid the rest of the list."""
    if not q or not str(q.get("channel") or "").startswith("dm-"):
        return (0.0, 0)
    owner = str(room_settings.get("username") or "Lu").lower()
    qt, dm = float(q.get("timestamp") or 0), q.get("channel")
    qtext = str(q.get("text") or "")
    with store._lock:
        mine = [m for m in store._messages[-3000:] if m.get("channel") == dm
                and str(m.get("sender") or "").lower() == owner and float(m.get("timestamp") or 0) > qt]
    for m in mine:
        target = _digest_target(str(m.get("text") or ""), qtext)
        if not target:
            continue
        if (not channel or target[0] == channel) and (not row or target[1] == row):
            return (float(m.get("timestamp") or 0), int(m.get("id") or 0))
    return (0.0, 0)


@app.get("/api/scranton/attention")
async def scranton_attention():
    """Board rows that wait for Lu or are stuck, from every project that is not paused (Activity)."""
    import mcp_bridge, scranton_board
    out = []
    stuck_team = 0
    if mcp_bridge.BOARD is not None:
        paused = _paused_channels()
        for ch in _project_channels():
            if ch in paused:
                continue
            moved = _row_moved(ch)
            answered = _lu_answered(ch)
            for r in mcp_bridge.board_view(ch):
                # no change for 4 hours while it says someone is on it: that is stuck too, said or not.
                # A note the PM rewrote is not a change when someone else holds the row.
                who = str(r.get("who") or "").lower()
                pm_edit = str(r.get("by") or "").lower() == "pm" and who not in ("", "pm")
                row_at = float(r.get("since") or 0) if pm_edit else float(r.get("at") or 0)
                last = max(row_at, moved.get(int(r.get("id") or 0), 0.0))
                quiet = time.time() - last > scranton_board.STALE_H * 3600
                if r.get("yours"):
                    r = dict(r, state="waiting_lu", note=f"你说这件自己做 · {r.get('note', '')}".strip(" ·"))
                elif r.get("state") in ("doing", "in_pr", "waiting_qa") and quiet:
                    r = dict(r, state="stalled", note=f"{scranton_board.STATE_ZH.get(r.get('state'), '')} · {r.get('note', '')}".strip(" ·"))
                # Whose move it is (12-11: "明明需要我 review，它却放在别的地方"; "我已经给了 feedback，它却一直在"):
                # a stuck row whose note says it waits for her is hers; a row she answered after its
                # latest question (or its latest "waits for Lu" note) is the team's again.
                state = r.get("state")
                waits_lu = state == "waiting_lu" or (state in ("blocked", "stalled") and bool(_WAITS_LU_RX.search(str(r.get("note") or ""))))
                if waits_lu:
                    q = store.get_by_id(int(r.get("msg") or 0)) if r.get("msg") else None
                    hers_since = max(float((q or {}).get("timestamp") or 0),
                                     float(r.get("updated") or r.get("at") or 0) if state != "waiting_lu" else 0.0)
                    ans = max(answered.get(int(r.get("id") or 0), (0.0, 0)), answered.get(-int(r.get("msg") or 0), (0.0, 0)),
                              _lu_spoke_in_dm_after(q, ch, int(r.get("id") or 0)))
                    if ans[0] and ans[0] >= hers_since:
                        continue          # she has answered; nothing new has been put to her since
                    r = dict(r, state="waiting_lu")
                if r.get("state") in ("stalled", "blocked"):
                    # Her list is only what waits for her (12-14: "很多东西之前已经发过好多遍了，但又不断出现在
                    # activity 里面"). A row stuck on the team is the PM's: Scranton tells the PM
                    # (board tick, _sc_unanswered_pokes); it is counted here, not listed.
                    stuck_team += 1
                    continue
                if r.get("state") in ("waiting_lu", "blocked", "stalled"):
                    q = _row_question(r)
                    # A stuck row's message is often an old PM list with other projects' pictures; show it
                    # only when it is the maker's own (the card showed Gratula screens on an agent-monitor row).
                    if q and r.get("state") == "stalled" and str(q.get("sender") or "").lower() != who:
                        q = None
                    out.append({"channel": ch, "id": r.get("id"), "state": r.get("state"),
                                "ask": r.get("ask", ""), "who": r.get("who", ""), "note": r.get("note", ""),
                                "msg": r.get("msg") or 0, "at": last if r.get("state") == "stalled" else (r.get("updated") or r.get("at") or 0),
                                "since": r.get("since") or r.get("at") or 0, "by": r.get("by", ""),
                                "link": r.get("link", ""), "due": r.get("due", ""), "q": q})
    out.sort(key=lambda r: -float(r["at"] or 0))
    L = _sc_lessons()
    def _sources(item: dict) -> list[dict]:
        out2 = []
        for i in (item.get("from") or [])[:6]:
            m = store.get_by_id(int(i))
            if m:
                out2.append({"id": m.get("id"), "text": str(m.get("text") or "")[:400], "time": m.get("timestamp"),
                             "files": [{"name": str(a.get("name") or "file")[:80], "url": a.get("url")} for a in (m.get("attachments") or [])
                                       if isinstance(a, dict) and str(a.get("url", "")).startswith("/uploads/")][:4]})
        return out2
    def _asked(ch: str, item: dict) -> dict:
        """Her question about this line and the answer, shown on the card (12-14: "打字进去好像没有
        反应": the answer went to the channel, the card looked untouched, so she asked again)."""
        owner = str(room_settings.get("username") or "Lu").lower()
        key = f"关于你提的这条偏好「{item.get('text', '')}」"
        with store._lock:
            msgs = [m for m in store._messages[-4000:] if m.get("channel") == ch]
        q = next((m for m in reversed(msgs) if str(m.get("sender") or "").lower() == owner and key in str(m.get("text") or "")), None)
        if not q:
            return {}
        qt = float(q.get("timestamp") or 0)
        who = str(item.get("by") or "harness").lower()
        a = next((m for m in msgs if float(m.get("timestamp") or 0) > qt and str(m.get("sender") or "").lower() == who), None)
        return {"asked": {"id": q.get("id"), "time": qt, "text": str(q.get("text") or "").split("」：", 1)[-1][:300]},
                "answer": {"id": a.get("id"), "time": a.get("timestamp"), "sender": a.get("sender"), "text": str(a.get("text") or "")[:1200]} if a else None}

    def _one_each(items: list) -> list:
        # the same line proposed twice (two learning runs) shows once
        seen, out3 = set(), []
        for it in items:
            k = str(it.get("text") or "").strip()
            if k in seen:
                continue
            seen.add(k)
            out3.append(it)
        return out3
    lessons = [{"channel": ch, "items": [{**it, "sources": _sources(it), **_asked(ch, it)} for it in _one_each(L.get(ch)["pending"])]}
               for ch in _project_channels() if L is not None and L.get(ch)["pending"]]
    return JSONResponse({"rows": out, "lessons": lessons, "checks": _sc_checks(), "fresh": dict(room_settings.get("fresh") or {}),
                         "stuck_team": stuck_team})


@app.get("/api/scranton/said")
async def scranton_said_get(channel: str = "general"):
    """What Lu said here that nobody has taken yet (for the channel overview)."""
    said = _sc_said()
    if said is None:
        return JSONResponse({"open": [], "counts": {}})
    return JSONResponse({"open": [_sc_said_mod.line(it) for it in said.open_items(channel)][-50:],
                         "counts": said.counts(channel)})


@app.get("/api/scranton/due")
async def scranton_due_list():
    return JSONResponse(_sc_due_book().public())
