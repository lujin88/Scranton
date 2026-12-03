"""Entry point — starts MCP server (port 8200) + web UI (port 8300)."""

import argparse
import asyncio
import os
import secrets
import sys
import threading
import time
import logging
from pathlib import Path

# Scranton: macOS starts processes with a limit of 256 open files. Twenty teammates' connections,
# their logs and the uploads the page loads went past it on the mini (server.log: "Too many open
# files" 21 times in one evening, every request failing until a restart). Raise it as far as the
# system allows.
try:
    import resource
    _soft, _hard = resource.getrlimit(resource.RLIMIT_NOFILE)
    _want = 8192 if _hard == resource.RLIM_INFINITY else min(8192, _hard)
    for _n in (_want, 4096, 2048):              # macOS caps it at kern.maxfilesperproc
        if _soft >= _n:
            break
        try:
            resource.setrlimit(resource.RLIMIT_NOFILE, (_n, _hard))
            break
        except (ValueError, OSError):
            continue
except ImportError:
    pass

# Ensure the project directory is on the import path
ROOT = Path(__file__).parent
sys.path.insert(0, str(ROOT))

# Antigravity CLI (agy) installs into ~/.local/bin, which the PATH saved when the Mac app
# was installed may not have (Lu, 11-10). Teammates started from here inherit this.
_local_bin = str(Path.home() / ".local" / "bin")
if Path(_local_bin).is_dir() and _local_bin not in os.environ.get("PATH", "").split(os.pathsep):
    os.environ["PATH"] = os.environ.get("PATH", "") + os.pathsep + _local_bin


def _parse_args():
    parser = argparse.ArgumentParser(
        description="Start agentchattr (web UI + MCP server).",
        epilog="Flags override config.toml for this invocation. The same flags "
               "are also accepted by wrapper.py and wrapper_api.py so a launcher "
               "can isolate per-project instances by passing matching values to "
               "each process.",
    )
    parser.add_argument("--data-dir",      default=None, help="Override server.data_dir (path)")
    parser.add_argument("--port",          default=None, help="Override server.port (int)")
    parser.add_argument("--mcp-http-port", default=None, help="Override mcp.http_port (int)")
    parser.add_argument("--mcp-sse-port",  default=None, help="Override mcp.sse_port (int)")
    parser.add_argument("--upload-dir",    default=None, help="Override images.upload_dir (path)")
    parser.add_argument("--allow-network", action="store_true",
                        help="Allow binding to non-localhost hosts (with confirmation).")
    return parser.parse_args()


def main():
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(name)s] %(levelname)s: %(message)s",
        datefmt="%H:%M:%S",
    )

    # Parse flags for --help support; the actual env propagation happens via
    # the shared config_loader.apply_cli_overrides helper so run.py and the
    # wrappers use identical extraction logic.
    _parse_args()

    from config_loader import apply_cli_overrides, load_config
    apply_cli_overrides()

    config_path = ROOT / "config.toml"
    if not config_path.exists():
        print(f"Error: {config_path} not found")
        sys.exit(1)

    config = load_config(ROOT)

    # --- Security: generate a random session token (in-memory only) ---
    session_token = secrets.token_hex(32)

    # Configure the FastAPI app (creates shared store)
    from app import app, configure, set_event_loop, store as _store_ref
    configure(config, session_token=session_token)

    # Share stores with the MCP bridge
    from app import store, rules, summaries, jobs, room_settings, registry, router as app_router, agents as app_agents, session_engine, session_store
    import mcp_bridge
    mcp_bridge.store = store
    mcp_bridge.rules = rules
    mcp_bridge.summaries = summaries
    mcp_bridge.jobs = jobs
    mcp_bridge.room_settings = room_settings
    mcp_bridge.registry = registry
    mcp_bridge.config = config
    mcp_bridge.router = app_router
    mcp_bridge.agents = app_agents

    # Enable cursor and role persistence across restarts
    data_dir = ROOT / config.get("server", {}).get("data_dir", "./data")
    mcp_bridge._CURSORS_FILE = data_dir / "mcp_cursors.json"
    mcp_bridge._load_cursors()
    mcp_bridge._ROLES_FILE = data_dir / "roles.json"
    mcp_bridge._HANDOFF_DIR = data_dir / "handoffs"
    import scranton_board
    mcp_bridge.BOARD = scranton_board.Board(data_dir / "board.json")
    import scranton_said
    mcp_bridge.SAID = scranton_said.Said(data_dir / "said.json")
    import app as _app_mod
    mcp_bridge.TEAM_MOVE = _app_mod.sc_lead_move
    import scranton_lessons
    mcp_bridge.LESSONS = scranton_lessons.Lessons(data_dir / "lessons.json")
    mcp_bridge.LESSONS.drop_unsourced()   # proposals from before her own words were required beside each rule
    mcp_bridge._load_roles()

    # Start MCP servers in background threads
    http_port = config.get("mcp", {}).get("http_port", 8200)
    sse_port = config.get("mcp", {}).get("sse_port", 8201)
    mcp_bridge.mcp_http.settings.port = http_port
    mcp_bridge.mcp_sse.settings.port = sse_port

    threading.Thread(target=mcp_bridge.run_http_server, daemon=True).start()
    threading.Thread(target=mcp_bridge.run_sse_server, daemon=True).start()
    time.sleep(0.5)
    logging.getLogger(__name__).info("MCP streamable-http on port %d, SSE on port %d", http_port, sse_port)

    # Mount static files
    from fastapi.staticfiles import StaticFiles
    from fastapi.responses import HTMLResponse, JSONResponse
    static_dir = ROOT / "static"

    def _build_id():
        # Changes whenever any page file or the server code changes: the open page compares
        # it on reconnect and reloads, so a tab left open across an update never runs old code.
        newest = 0
        for pat in ("*.js", "*.css", "*.html"):
            for f in static_dir.glob(pat):
                try:
                    newest = max(newest, int(f.stat().st_mtime))
                except OSError:
                    pass
        for f in ROOT.glob("*.py"):
            try:
                newest = max(newest, int(f.stat().st_mtime))
            except OSError:
                pass
        return str(newest)

    @app.get("/api/scranton/build")
    async def build_id():
        return JSONResponse({"build": _build_id()}, headers={"Cache-Control": "no-store"})

    @app.get("/")
    async def index():
        # Read index.html fresh each request so changes take effect without restart.
        # Inject the session token into the HTML so the browser client can use it.
        # This is safe: same-origin policy prevents cross-origin pages from reading
        # the response body, so only the user's own browser tab gets the token.
        html = (static_dir / "index.html").read_text("utf-8")
        # Scranton: cache-busting from each file's modification time, so a changed CSS/JS file
        # is never served stale and nobody has to bump ?v= by hand.
        def _stamp(m):
            f = static_dir / m.group(2)
            try:
                return f'{m.group(1)}{m.group(2)}?v={int(f.stat().st_mtime)}{m.group(3)}'
            except OSError:
                return m.group(0)
        import re as _re2
        html = _re2.sub(r'((?:src|href)="/static/)([^"?]+\.(?:js|css))(?:\?v=[^"]*)?(")', _stamp, html)
        injected = html.replace(
            "</head>",
            f'<script>window.__SESSION_TOKEN__="{session_token}";window.__SC_BUILD__="{_build_id()}";</script>\n</head>',
        )
        return HTMLResponse(injected, headers={"Cache-Control": "no-store"})

    # 11-19, page-walk on a slow 3G line: first content after 19.7 s. The page pulls 1.4 MB of
    # CSS and JS as plain text, and asks again for all 39 files on every visit. Send them
    # compressed, and let the browser keep a file whose address carries its own change time (?v=).
    from starlette.middleware.gzip import GZipMiddleware

    class _Static(StaticFiles):
        async def get_response(self, path, scope):
            r = await super().get_response(path, scope)
            if r.status_code == 200 and b"v=" in scope.get("query_string", b""):
                r.headers["Cache-Control"] = "public, max-age=31536000, immutable"
            return r

    app.mount("/static", GZipMiddleware(_Static(directory=str(static_dir)), minimum_size=1024), name="static")

    # Capture the event loop for the store→WebSocket bridge
    @app.on_event("startup")
    async def on_startup():
        set_event_loop(asyncio.get_running_loop())
        # Resume any sessions that were active before restart
        if session_engine:
            session_engine.resume_active_sessions()

    # Run web server
    import uvicorn
    host = config.get("server", {}).get("host", "127.0.0.1")
    port = config.get("server", {}).get("port", 8300)

    # --- Security: warn if binding to a non-localhost address ---
    if host not in ("127.0.0.1", "localhost", "::1"):
        print(f"\n  !! SECURITY WARNING — binding to {host} !!")
        print("  This exposes agentchattr to your local network.")
        print()
        print("  Risks:")
        print("  - No TLS: traffic (including session token) is plaintext")
        print("  - Anyone on your network can sniff the token and gain full access")
        print("  - With the token, anyone can @mention agents and trigger tool execution")
        print("  - If agents run with auto-approve, this means remote code execution")
        print()
        print("  Only use this on a trusted home network. Never on public/shared WiFi.")
        if "--allow-network" not in sys.argv:
            print("  Pass --allow-network to start anyway, or set host to 127.0.0.1.\n")
            sys.exit(1)
        else:
            print()
            try:
                confirm = input("  Type YES to accept these risks and start: ").strip()
            except (EOFError, KeyboardInterrupt):
                confirm = ""
            if confirm != "YES":
                print("  Aborted.\n")
                sys.exit(1)

    print(f"\n  Scranton")
    print(f"  Web UI:  http://{host}:{port}")
    print(f"  MCP HTTP: http://{host}:{http_port}/mcp  (Claude, Codex)")
    print(f"  MCP SSE:  http://{host}:{sse_port}/sse   (Gemini)")
    print(f"  Data:    {data_dir}")
    print(f"  Agents auto-trigger on @mention")
    # Scranton: the session token is never written to logs (the helper agent
    # reads logs to file issues). Access-log lines have ?token=... masked.
    print("\n  Session token: (hidden)\n")

    import logging as _logging

    class _RedactToken(_logging.Filter):
        _re = __import__("re").compile(r"(token=)[^&\s\"']+")

        def filter(self, record):
            try:
                if record.args:
                    record.args = tuple(self._re.sub(r"\1[redacted]", a) if isinstance(a, str) else a
                                        for a in record.args)
                record.msg = self._re.sub(r"\1[redacted]", str(record.msg))
            except Exception:
                pass
            return True

    for _name in ("uvicorn.access", "uvicorn.error", "uvicorn"):
        _logging.getLogger(_name).addFilter(_RedactToken())

    # Scranton: no access log. Heartbeats alone wrote a line every few seconds per agent,
    # forever, into a file nothing rotates. Errors still go to the log.
    # Scranton: say which signal stopped the server, so "it just stopped" can be traced
    # (11-08 13:25 and 11-09 08:37 both ended in a clean shutdown with no reason logged).
    import signal as _signal
    import time as _time

    class _Server(uvicorn.Server):
        def handle_exit(self, sig, frame):
            try:
                name = _signal.Signals(sig).name
            except Exception:
                name = str(sig)
            print(f"{_time.strftime('%H:%M:%S')} [run] Stop signal {name} received "
                  f"(pid {os.getpid()}, parent {os.getppid()}).", flush=True)
            super().handle_exit(sig, frame)

    _Server(uvicorn.Config(app, host=host, port=port, log_level="info", access_log=False)).run()


if __name__ == "__main__":
    main()

