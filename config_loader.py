"""Shared config loader — merges config.toml + config.local.toml.

Used by run.py, wrapper.py, and wrapper_api.py so the server and all
wrappers see the same agent definitions.

Per-invocation overrides: the following environment variables, if set,
override values from config.toml. This lets dotfiles/launcher layers run
isolated instances per project without editing the repo's config file.

  AGENTCHATTR_DATA_DIR        → server.data_dir
  AGENTCHATTR_PORT            → server.port           (int)
  AGENTCHATTR_MCP_HTTP_PORT   → mcp.http_port         (int)
  AGENTCHATTR_MCP_SSE_PORT    → mcp.sse_port          (int)
  AGENTCHATTR_UPLOAD_DIR      → images.upload_dir

Relative paths in env var overrides resolve against the current working
directory (where the user invoked the command from), not agentchattr's
install directory.
"""

import os
import sys
import tomllib
from pathlib import Path

ROOT = Path(__file__).parent


# Mapping: env var name → (config section, key, is_int)
_ENV_OVERRIDES = [
    ("AGENTCHATTR_DATA_DIR",      "server", "data_dir",   False),
    ("AGENTCHATTR_PORT",          "server", "port",       True),
    ("AGENTCHATTR_MCP_HTTP_PORT", "mcp",    "http_port",  True),
    ("AGENTCHATTR_MCP_SSE_PORT",  "mcp",    "sse_port",   True),
    ("AGENTCHATTR_UPLOAD_DIR",    "images", "upload_dir", False),
]

# Mapping: CLI flag → env var (for apply_cli_overrides)
CLI_OVERRIDE_FLAGS = [
    ("--data-dir",      "AGENTCHATTR_DATA_DIR"),
    ("--port",          "AGENTCHATTR_PORT"),
    ("--mcp-http-port", "AGENTCHATTR_MCP_HTTP_PORT"),
    ("--mcp-sse-port",  "AGENTCHATTR_MCP_SSE_PORT"),
    ("--upload-dir",    "AGENTCHATTR_UPLOAD_DIR"),
]


# Scranton runs on subscriptions only. These would switch a CLI to paid API billing
# (or another endpoint), so they are removed before anything starts. One list, used everywhere.
PAID_API_ENV = ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "ANTHROPIC_BASE_URL", "CLAUDE_CODE_USE_BEDROCK", "CLAUDE_CODE_USE_VERTEX", "OPENAI_API_KEY", "OPENAI_BASE_URL", "CODEX_API_KEY", "CURSOR_API_KEY")


def apply_cli_overrides(argv: list[str] | None = None) -> None:
    """Scan argv for --data-dir/--port/etc and set matching env vars in-place.

    Called by run.py, wrapper.py, and wrapper_api.py BEFORE load_config() so
    all entry points respect the same overrides when launched with the same
    flags. No effect if a flag isn't present. Supports both `--flag value`
    and `--flag=value` forms.

    Arguments after a literal `--` are treated as pass-through (e.g. for the
    agent CLI in wrapper.py) and are NOT scanned — `python wrapper.py claude
    -- --port 9999` sets `--port 9999` on the agent, not on agentchattr.
    """
    if argv is None:
        argv = sys.argv

    # Truncate at pass-through separator so agent CLI args don't leak in.
    try:
        end = argv.index("--")
        scan = argv[:end]
    except ValueError:
        scan = argv

    for flag, env in CLI_OVERRIDE_FLAGS:
        # Iterate in order; first match wins (ignore later duplicates).
        for i, arg in enumerate(scan):
            if arg == flag and i + 1 < len(scan):
                os.environ[env] = scan[i + 1]
                break
            if arg.startswith(flag + "="):
                os.environ[env] = arg.split("=", 1)[1]
                break


def _apply_env_overrides(config: dict) -> None:
    """Apply AGENTCHATTR_* env vars to the config dict in-place."""
    for env_var, section, key, is_int in _ENV_OVERRIDES:
        raw = os.environ.get(env_var)
        if raw is None or raw == "":
            continue
        if is_int:
            try:
                value = int(raw)
            except ValueError:
                print(f"  Warning: {env_var}={raw!r} is not a valid integer, ignoring")
                continue
        else:
            # Path values: resolve relative paths against current working dir,
            # not against agentchattr's install directory.
            p = Path(raw)
            if not p.is_absolute():
                p = (Path.cwd() / p).resolve()
            value = str(p)
        config.setdefault(section, {})[key] = value


def load_config(root: Path | None = None) -> dict:
    """Load config.toml and merge config.local.toml if it exists.

    config.local.toml is gitignored and intended for user-specific agents
    (e.g. local LLM endpoints) that shouldn't be committed.
    Only the [agents] section is merged — local entries are added alongside
    (not replacing) the agents defined in config.toml.

    AGENTCHATTR_* environment variables override values from config.toml
    (see module docstring for the list).
    """
    root = root or ROOT
    config_path = root / "config.toml"

    with open(config_path, "rb") as f:
        config = tomllib.load(f)

    local_path = root / "config.local.toml"
    if local_path.exists():
        with open(local_path, "rb") as f:
            local = tomllib.load(f)

        # Merge [agents] section — local agents are added ONLY if they don't already exist.
        # This protects the "holy trinity" (claude, codex, gemini) from being overridden.
        local_agents = local.get("agents", {})
        config_agents = config.setdefault("agents", {})
        for name, agent_cfg in local_agents.items():
            if name not in config_agents:
                config_agents[name] = agent_cfg
            elif isinstance(agent_cfg, dict):
                # Scranton: per-machine tweaks to a shared teammate (on/off, folder, permissions)
                # live here, so config.toml stays untouched and "Update now" keeps working.
                for key in ("autostart", "cwd", "permissions", "worktree"):
                    if key in agent_cfg:
                        config_agents[name][key] = agent_cfg[key]

        # Scranton: this Mac's phone address (Tailscale) and team settings.
        local_server = local.get("server", {})
        if "allowed_origins" in local_server:
            merged = list(config.setdefault("server", {}).get("allowed_origins", []))
            merged += [o for o in local_server["allowed_origins"] if o not in merged]
            config["server"]["allowed_origins"] = merged
        for key in ("owner", "permissions", "git_email", "harness_core"):
            if key in local.get("team", {}):
                config.setdefault("team", {})[key] = local["team"][key]

    # Scranton: choices made in the UI (model, permissions, autostart per teammate)
    ui_path = root / "data" / "teammates.json"
    if ui_path.exists():
        try:
            import json as _json
            ui = _json.loads(ui_path.read_text("utf-8"))
        except (OSError, ValueError):
            ui = {}
        # agents added in Settings, and config.toml agents deleted there
        for name, vals in ((ui or {}).get("_added") or {}).items():
            if isinstance(vals, dict) and name not in config.get("agents", {}):
                config.setdefault("agents", {})[name] = dict(vals)
        # Built-in roles you removed stay in the Library, so they can be added back.
        library = config.setdefault("_library", {})
        for name in ((ui or {}).get("_removed") or []):
            removed = config.get("agents", {}).pop(name, None)
            if isinstance(removed, dict):
                library[name] = removed
        for name, vals in (ui or {}).items():
            if name.startswith("_"):
                continue
            if name in config.get("agents", {}) and isinstance(vals, dict):
                # Moved to another app in Settings: how the chat tools are handed over (mcp_*) was
                # written in config.toml for the old app. 11-19: webdev went from Cursor to Claude,
                # kept Cursor's "write .cursor/mcp.json", so Claude started with no chat tools,
                # did the work and could not say so ("I stopped without replying", five times).
                if vals.get("command") and vals["command"] != config["agents"][name].get("command"):
                    for k in [k for k in config["agents"][name] if k.startswith("mcp_")]:
                        del config["agents"][name][k]
                    # ...and the model and thinking level in config.toml belong to the old app too.
                    # 11-29 02:00: four Gemini teammates were set to Claude with no model saved; the
                    # next start handed Claude "gemini-4-argon" and all four sat dead for 20 hours.
                    for k in ("model", "effort", "backup_model"):
                        if k not in vals:
                            config["agents"][name].pop(k, None)
                for key in ("model", "permissions", "autostart", "label", "role", "avatar", "command", "effort", "backup_model"):
                    if key in vals:
                        config["agents"][name][key] = vals[key]

        # Scranton: the team-wide permission level chosen on first launch (a teammate's own wins)
        tp = ((ui or {}).get("_team") or {}).get("permissions")
        if tp in ("full", "ask"):
            config.setdefault("team", {})["permissions"] = tp

        # an app's default model, for agents that didn't pick their own
        defaults = (ui or {}).get("_defaults") or {}
        if isinstance(defaults, dict):
            for agent_cfg in config.get("agents", {}).values():
                if not isinstance(agent_cfg, dict) or agent_cfg.get("model"):
                    continue
                cmd = os.path.basename(str(agent_cfg.get("command", "") or ""))
                pid = "cursor" if cmd in ("agent", "cursor-agent") else cmd
                if isinstance(defaults.get(pid), str) and defaults[pid]:
                    agent_cfg["model"] = defaults[pid]

    # Scranton: folders may start with ~ (e.g. ~/.buzz/REPOS/LuJin-Portfolio)
    for agent_cfg in config.get("agents", {}).values():
        if isinstance(agent_cfg, dict) and isinstance(agent_cfg.get("cwd"), str):
            agent_cfg["cwd"] = os.path.expanduser(agent_cfg["cwd"])

    _apply_env_overrides(config)

    return config
