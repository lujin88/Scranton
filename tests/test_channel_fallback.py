"""Tests for chat_send channel fallback behavior.

When an agent calls chat_read(channel="X") and then chat_send(...)
without passing a channel, the message should go to #X instead of
the default "general" channel. Closes #58.
"""

import sys
import time
import unittest
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import mcp_bridge


class ChannelFallbackStateTests(unittest.TestCase):
    """Tests the in-memory state tracking that powers the fallback.

    The full chat_send path requires a configured MessageStore, registry,
    etc. — testing the fallback logic via the state dicts directly
    exercises the contract without needing that scaffolding.
    """

    def setUp(self):
        # Snapshot and clear the channel/job maps before each test so
        # parallel tests don't leak into each other.
        self._saved_ch = dict(mcp_bridge._last_read_channel)
        self._saved_job = dict(mcp_bridge._last_read_job_id)
        self._saved_at = dict(mcp_bridge._last_read_at)
        self._saved_agents = mcp_bridge.agents
        mcp_bridge._last_read_channel.clear()
        mcp_bridge._last_read_job_id.clear()
        mcp_bridge._last_read_at.clear()
        mcp_bridge.agents = SimpleNamespace(woken={})

    def tearDown(self):
        mcp_bridge._last_read_channel.clear()
        mcp_bridge._last_read_channel.update(self._saved_ch)
        mcp_bridge._last_read_job_id.clear()
        mcp_bridge._last_read_job_id.update(self._saved_job)
        mcp_bridge._last_read_at.clear()
        mcp_bridge._last_read_at.update(self._saved_at)
        mcp_bridge.agents = self._saved_agents

    def test_last_read_channel_state_exists(self):
        # Contract: module exposes the state maps chat_send reads from
        self.assertIsInstance(mcp_bridge._last_read_channel, dict)
        self.assertIsInstance(mcp_bridge._last_read_job_id, dict)
        self.assertTrue(hasattr(mcp_bridge, "_last_read_lock"))

    def test_recording_channel_clears_job_mapping(self):
        # Simulate an agent reading a job first, then a channel
        mcp_bridge._last_read_job_id["agent"] = 42
        # Manually apply the same state transition chat_read does
        sender = "agent"
        ch = "bugfixing"
        with mcp_bridge._last_read_lock:
            mcp_bridge._last_read_channel[sender] = ch
            mcp_bridge._last_read_job_id.pop(sender, None)
        self.assertEqual(mcp_bridge._last_read_channel["agent"], "bugfixing")
        self.assertNotIn("agent", mcp_bridge._last_read_job_id)

    def test_recording_job_clears_channel_mapping(self):
        mcp_bridge._last_read_channel["agent"] = "bugfixing"
        sender = "agent"
        job_id = 42
        with mcp_bridge._last_read_lock:
            mcp_bridge._last_read_job_id[sender] = job_id
            mcp_bridge._last_read_channel.pop(sender, None)
        self.assertEqual(mcp_bridge._last_read_job_id["agent"], 42)
        self.assertNotIn("agent", mcp_bridge._last_read_channel)

    def test_different_agents_tracked_independently(self):
        mcp_bridge._last_read_channel["alice"] = "bugfixing"
        mcp_bridge._last_read_channel["bob"] = "portfolio"
        self.assertEqual(mcp_bridge._last_read_channel["alice"], "bugfixing")
        self.assertEqual(mcp_bridge._last_read_channel["bob"], "portfolio")

    def test_chat_send_fallback_prefers_job_over_channel(self):
        """If both job_id and channel are set (shouldn't happen in practice,
        but guard the precedence), fallback logic prefers job_id."""
        sender = "agent"
        # Simulate both being recorded, even though read_channel and
        # read_job_id paths mutually clear each other — this verifies the
        # chat_send resolution rule.
        mcp_bridge._last_read_job_id[sender] = 99
        mcp_bridge._last_read_channel[sender] = "bugfixing"

        channel, job_id = mcp_bridge._resolve_send_target(sender, "", 0)
        self.assertEqual(job_id, 99)
        self.assertEqual(channel, "")  # not set because job took precedence

    def test_chat_send_fallback_uses_channel_when_no_job(self):
        sender = "agent"
        mcp_bridge._last_read_channel[sender] = "bugfixing"
        channel, job_id = mcp_bridge._resolve_send_target(sender, "", 0)
        self.assertEqual(channel, "bugfixing")
        self.assertEqual(job_id, 0)

    def test_chat_send_fallback_falls_through_to_general(self):
        channel, job_id = mcp_bridge._resolve_send_target("new-agent", "", 0)
        self.assertEqual(channel, "general")
        self.assertEqual(job_id, 0)

    def test_fresh_channel_wake_beats_stale_job_read(self):
        """Lu 11-17: asked in a channel after a job read, the answer used to
        land in the old job because fallback_job was checked before woken."""
        sender = "visual"
        mcp_bridge._last_read_job_id[sender] = 5
        mcp_bridge._last_read_at[sender] = time.time() - 120
        mcp_bridge.agents.woken[sender] = ("lu-portfolio", time.time())
        channel, job_id = mcp_bridge._resolve_send_target(sender, "", 0)
        self.assertEqual(channel, "lu-portfolio")
        self.assertEqual(job_id, 0)

    def test_job_read_after_wake_still_goes_to_the_job(self):
        """A later chat_read(job_id=…) is the current work; keep it there."""
        sender = "visual"
        mcp_bridge.agents.woken[sender] = ("lu-portfolio", time.time() - 30)
        mcp_bridge._last_read_job_id[sender] = 5
        mcp_bridge._last_read_at[sender] = time.time()
        channel, job_id = mcp_bridge._resolve_send_target(sender, "", 0)
        self.assertEqual(job_id, 5)
        self.assertEqual(channel, "")

    def test_expired_wake_does_not_steal_the_job(self):
        sender = "visual"
        mcp_bridge._last_read_job_id[sender] = 5
        mcp_bridge._last_read_at[sender] = time.time() - 40 * 60
        mcp_bridge.agents.woken[sender] = ("lu-portfolio", time.time() - 31 * 60)
        channel, job_id = mcp_bridge._resolve_send_target(sender, "", 0)
        self.assertEqual(job_id, 5)
        self.assertEqual(channel, "")

    def test_explicit_channel_is_never_overridden(self):
        sender = "agent"
        mcp_bridge._last_read_channel[sender] = "bugfixing"
        mcp_bridge._last_read_job_id[sender] = 99
        mcp_bridge.agents.woken[sender] = ("other", time.time())
        channel, job_id = mcp_bridge._resolve_send_target(sender, "portfolio", 0)
        self.assertEqual(channel, "portfolio")
        self.assertEqual(job_id, 0)

    def test_explicit_job_id_is_never_overridden(self):
        sender = "agent"
        mcp_bridge.agents.woken[sender] = ("lu-portfolio", time.time())
        channel, job_id = mcp_bridge._resolve_send_target(sender, "", 9)
        self.assertEqual(job_id, 9)
        self.assertEqual(channel, "")


class ChannelFallbackMigrationTests(unittest.TestCase):
    """Tests that identity and channel lifecycle hooks keep the fallback
    maps in sync (rename/purge of agents, rename/delete of channels)."""

    def setUp(self):
        self._saved_ch = dict(mcp_bridge._last_read_channel)
        self._saved_job = dict(mcp_bridge._last_read_job_id)
        self._saved_at = dict(mcp_bridge._last_read_at)
        mcp_bridge._last_read_channel.clear()
        mcp_bridge._last_read_job_id.clear()
        mcp_bridge._last_read_at.clear()

    def tearDown(self):
        mcp_bridge._last_read_channel.clear()
        mcp_bridge._last_read_channel.update(self._saved_ch)
        mcp_bridge._last_read_job_id.clear()
        mcp_bridge._last_read_job_id.update(self._saved_job)
        mcp_bridge._last_read_at.clear()
        mcp_bridge._last_read_at.update(self._saved_at)

    def test_identity_rename_carries_fallback_state(self):
        mcp_bridge._last_read_channel["alice"] = "bugfixing"
        mcp_bridge._last_read_job_id["alice"] = 7
        mcp_bridge._last_read_at["alice"] = 123.0
        mcp_bridge.migrate_identity("alice", "alice-2")
        self.assertEqual(mcp_bridge._last_read_channel["alice-2"], "bugfixing")
        self.assertEqual(mcp_bridge._last_read_job_id["alice-2"], 7)
        self.assertEqual(mcp_bridge._last_read_at["alice-2"], 123.0)
        self.assertNotIn("alice", mcp_bridge._last_read_channel)
        self.assertNotIn("alice", mcp_bridge._last_read_job_id)
        self.assertNotIn("alice", mcp_bridge._last_read_at)

    def test_purge_identity_drops_fallback_state(self):
        mcp_bridge._last_read_channel["alice"] = "bugfixing"
        mcp_bridge._last_read_job_id["alice"] = 7
        mcp_bridge._last_read_at["alice"] = 123.0
        mcp_bridge.purge_identity("alice")
        self.assertNotIn("alice", mcp_bridge._last_read_channel)
        self.assertNotIn("alice", mcp_bridge._last_read_job_id)
        self.assertNotIn("alice", mcp_bridge._last_read_at)

    def test_channel_rename_rewrites_matching_fallbacks(self):
        mcp_bridge._last_read_channel["alice"] = "bugfixing"
        mcp_bridge._last_read_channel["bob"] = "portfolio"
        mcp_bridge.migrate_cursors_rename("bugfixing", "hotfixes")
        self.assertEqual(mcp_bridge._last_read_channel["alice"], "hotfixes")
        # Other agents' fallbacks are untouched
        self.assertEqual(mcp_bridge._last_read_channel["bob"], "portfolio")

    def test_channel_delete_resets_fallbacks_to_general(self):
        mcp_bridge._last_read_channel["alice"] = "bugfixing"
        mcp_bridge._last_read_channel["bob"] = "portfolio"
        mcp_bridge.migrate_cursors_delete("bugfixing")
        self.assertEqual(mcp_bridge._last_read_channel["alice"], "general")
        # Other agents' fallbacks are untouched
        self.assertEqual(mcp_bridge._last_read_channel["bob"], "portfolio")


if __name__ == "__main__":
    unittest.main()
