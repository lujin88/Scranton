"""Agent trigger — writes to queue files picked up by visible worker terminals."""

import json
import logging
from pathlib import Path

log = logging.getLogger(__name__)


class AgentTrigger:
    def __init__(self, registry, data_dir: str = "./data"):
        self._registry = registry
        self._data_dir = Path(data_dir)

    def is_available(self, name: str) -> bool:
        return self._registry.is_registered(name)

    def get_status(self) -> dict:
        from mcp_bridge import is_online, is_active, get_role
        instances = self._registry.get_all()
        return {
            name: {
                "available": is_online(name),
                "busy": is_active(name),
                "label": info["label"],
                "color": info["color"],
                "role": get_role(name),
            }
            for name, info in instances.items()
        }

    # Scranton: while Lu has the whole team paused, a wake-up is kept here and handed over on resume
    # (app.py sets `gate`). Returns True when it kept the message.
    gate = None

    def _held(self, agent_name: str, message: str, channel: str, kwargs: dict) -> bool:
        try:
            return bool(self.gate and self.gate(agent_name, message, channel, kwargs))
        except Exception:
            log.exception("pause gate failed; delivering")
            return False

    async def trigger(self, agent_name: str, message: str = "", channel: str = "general",
                      job_id: int | None = None, **kwargs):
        """Write to the agent's queue file. The worker terminal picks it up."""
        if job_id is None and self._held(agent_name, message, channel, kwargs):
            return
        queue_file = self._data_dir / f"{agent_name}_queue.jsonl"
        self._data_dir.mkdir(parents=True, exist_ok=True)

        import time
        entry = {
            "sender": message.split(":")[0].strip() if ":" in message else "?",
            "text": message,
            "time": time.strftime("%H:%M:%S"),
            "channel": channel,
        }
        custom_prompt = kwargs.get("prompt", "")
        if isinstance(custom_prompt, str) and custom_prompt.strip():
            entry["prompt"] = custom_prompt.strip()
        if job_id is not None:
            entry["job_id"] = job_id
        if kwargs.get("thread") is not None:
            entry["thread"] = int(kwargs["thread"])  # Scranton: reply inside this thread

        with open(queue_file, "a", encoding="utf-8") as f:
            f.write(json.dumps(entry) + "\n")
        if job_id is None:
            # Scranton: where this teammate was last called. A reply sent without a channel goes
            # there, not to whatever channel it read last (Lu, 11-17: asked in one channel, the
            # answer turned up in another).
            if not hasattr(self, "woken"):
                self.woken = {}
            self.woken[agent_name] = (channel, time.time())

        log.info("Queued @%s trigger (ch=%s, job=%s): %s", agent_name, channel, job_id, message[:80])

    def trigger_sync(self, agent_name: str, message: str = "", channel: str = "general",
                     job_id: int | None = None, **kwargs):
        """Synchronous version of trigger — writes to queue file without async."""
        if job_id is None and self._held(agent_name, message, channel, kwargs):
            return
        queue_file = self._data_dir / f"{agent_name}_queue.jsonl"
        self._data_dir.mkdir(parents=True, exist_ok=True)

        import time
        entry = {
            "sender": message.split(":")[0].strip() if ":" in message else "?",
            "text": message,
            "time": time.strftime("%H:%M:%S"),
            "channel": channel,
        }
        custom_prompt = kwargs.get("prompt", "")
        if isinstance(custom_prompt, str) and custom_prompt.strip():
            entry["prompt"] = custom_prompt.strip()
        if job_id is not None:
            entry["job_id"] = job_id
        if kwargs.get("thread") is not None:
            entry["thread"] = int(kwargs["thread"])  # Scranton: reply inside this thread

        with open(queue_file, "a", encoding="utf-8") as f:
            f.write(json.dumps(entry) + "\n")
        if job_id is None:
            # Scranton: where this teammate was last called. A reply sent without a channel goes
            # there, not to whatever channel it read last (Lu, 11-17: asked in one channel, the
            # answer turned up in another).
            if not hasattr(self, "woken"):
                self.woken = {}
            self.woken[agent_name] = (channel, time.time())

        log.info("Queued @%s trigger (ch=%s, job=%s): %s", agent_name, channel, job_id, message[:80])
